"""Optional pixel-level regression with local, Chrome-playable MP4 clips.

Build studio/frontend first. Use a Python environment with playwright, av,
httpx and numpy. Supply two 16:9 59.94 fps clips with >= 535 frames, a VFR
clip and a negative-PTS edit list clip with >= 49 displayed frames each, plus
a short clip with sound. Adjacent pixel-test frames must be distinguishable.
Example from the repository root (clips stay local)::

    python studio/tests/verify_playback.py --cam0 media/left.mp4 --cam1 media/right.mp4 \
        --vfr media/vfr.mp4 --edits media/edit.mp4 --audio media/sound.mp4

Use --backend-python for a separate Studio environment. The test seeds
and removes an isolated temporary store under --scratch (default current
directory). Frame choices exercise seeking and do not imply real event sync.
"""

import argparse
import base64
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import av
import httpx
import numpy as np
from playwright.sync_api import expect, sync_playwright
from verify_browser import ROOT, server


def create_samples(base, args):
    with httpx.Client(base_url=base + "/api/", trust_env=False, timeout=120) as client:
        dataset = client.get("workspace").raise_for_status().json()["datasets"][0]["id"]
        clips = {}
        for name in ("cam0", "cam1", "vfr", "edits", "audio"):
            path = getattr(args, name)
            with path.open("rb") as stream:
                asset = (
                    client.post("assets", files={"file": (path.name, stream)})
                    .raise_for_status()
                    .json()
                )
            clips[name] = (
                client.post(
                    "clips",
                    json={
                        "name": name,
                        "asset_id": asset["id"],
                        "start_frame": 0,
                        "end_frame": asset["frame_count"] - 1,
                    },
                )
                .raise_for_status()
                .json()["id"]
            )

        def sample(name, *keys):
            return (
                client.post(
                    "samples",
                    json={
                        "name": name,
                        "dataset_id": dataset,
                        "channels": [
                            {"slot": f"cam{i}", "clip_id": clips[k]}
                            for i, k in enumerate(keys)
                        ],
                    },
                )
                .raise_for_status()
                .json()
            )

        return (
            sample("court", "cam0", "cam1"),
            sample("vfr", "vfr"),
            sample("edits", "edits"),
            sample("audio", "audio"),
            sample("quad", "cam0", "cam1", "cam0", "cam1"),
        )


def verify(browser, base, args):
    existing, vfr, neg, aud, quad = create_samples(base, args)
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    page.on("pageerror", lambda x: errors.append(str(x)))
    page.on(
        "console",
        lambda x: errors.append((x.location, x.text)) if x.type == "error" else None,
    )
    page.goto(base + "/?sample=" + existing["id"] + "&t=2")
    page.get_by_test_id("dataset-select").wait_for()
    page.wait_for_function(
        'Array.from(document.querySelectorAll("video")).every(v=>!v.seeking && v.readyState>=2)'
    )
    tid = page.get_by_test_id
    area = page.evaluate("""()=>Array.from(document.querySelectorAll('video')).map(v=>{
       const {width,height}=v.getBoundingClientRect(),scale=Math.min(width/v.videoWidth,height/v.videoHeight)
       return {width,height,coverage:scale*scale*v.videoWidth*v.videoHeight/innerWidth/innerHeight}
    })""")
    print("focus area", sum(v["coverage"] for v in area))
    assert 0.55 <= sum(v["coverage"] for v in area) <= 1
    print("errors", errors)
    tid("play-toggle").click()
    drifts = page.evaluate("""async()=>{
       const [a,b]=Array.from(document.querySelectorAll('video'))
       const d=[]
       for(let i=0;i<80;i++){
         await new Promise(resolve=>setTimeout(resolve,20))
         d.push(Math.abs(a.currentTime-b.currentTime)*1000)
       }
       return [a.currentTime,b.currentTime,Math.max(...d),d.reduce((a,b)=>a+b,0)/d.length]
    }""")
    print("currentTime drifts", drifts)
    assert min(drifts[:2]) > 2.5, drifts
    tid("play-toggle").click()
    tid("alignment-mode").click()
    tid("event-frame-cam0").fill("42")
    tid("event-select-cam0").click()
    tid("event-frame-cam1").fill("64")
    tid("event-select-cam1").click()
    tid("apply-event-alignment").click()
    page.wait_for_function(
        'Array.from(document.querySelectorAll("video")).every(v=>!v.seeking && v.readyState>=2)'
    )
    selected = page.locator("video").evaluate_all(
        "videos=>videos.map(v=>v.currentTime)"
    )
    print("selected", selected)
    for media_time, path, index in zip(
        selected, [args.cam0, args.cam1], [42, 64], strict=True
    ):
        with av.open(str(path)) as source:
            frames = source.decode(video=0)
            first = next(frames).time
            for _ in range(index):
                target = next(frames).time
            assert abs(target - first - media_time) < 0.001, (index, target, media_time)

    def ready():
        page.wait_for_function(
            'document.querySelector("video") && Array.from(document.querySelectorAll("video")).every(v=>!v.seeking && v.readyState>=2)'
        )

    def choose(s):
        tid("sample-select").select_option(s["id"])
        ready()

    def jump(t):
        tid("time-readout").click()
        page.get_by_label("秒数或 #帧号").fill(str(t))
        page.get_by_label("秒数或 #帧号").press("Enter")
        ready()

    page.get_by_text("标注模式").click()
    layout = page.get_by_label("画面布局")
    for mode in ("pair", "grid", "single", "focus"):
        layout.select_option(mode)
        ready()
        shown = page.locator("video:visible").count()
        print(mode, shown)
        assert shown == (1 if mode == "single" else 2)
    page.locator(".wb-secondary video").click()
    ready()
    assert (
        page.locator(".wb-cameras video").get_attribute("data-testid") == "video-cam1"
    )
    page.get_by_label("步进参考通道").select_option("cam1")

    def verify_seek(slot, name, indices):
        source = av.open(str(name))
        expected = {}
        for n, frame in enumerate(source.decode(video=0)):
            if any(abs(i - n) <= 2 for i in indices):
                expected[n] = frame.to_ndarray(format="bgr24")
            if n > max(indices) + 3:
                break
        source.close()
        for idx in indices:
            jump("#" + str(idx))
            url = tid("video-" + slot).evaluate("""v=>{
               const c=document.createElement('canvas'); c.width=v.videoWidth; c.height=v.videoHeight
               c.getContext('2d').drawImage(v,0,0); return c.toDataURL()
            }""")
            with av.open(io.BytesIO(base64.b64decode(url.split(",")[1]))) as png:
                img = (
                    next(png.decode(video=0))
                    .to_ndarray(format="bgr24")
                    .astype(np.int16)
                )
            dist = {
                n: float(np.abs(img - ref).mean())
                for n, ref in expected.items()
                if abs(n - idx) <= 2
            }
            closest = min(dist, key=dist.get)
            print("pixel", name.name, idx, closest, dist)
            assert min(v for n, v in dist.items() if n != idx) > dist[idx], (
                name,
                idx,
                dist,
            )

    verify_seek("cam1", args.cam1, [119, 247, 531])
    jump(1)
    kb = page.keyboard.press

    def t():
        return float(tid("time-readout").inner_text().split("/")[0])

    kb("?")
    assert page.locator("dialog[open]").count() == 1
    kb("ArrowRight")
    kb("d")
    kb("k")
    assert t() == 1
    kb("?")
    tid("time-readout").click()
    kb("ArrowRight")
    kb("d")
    kb("2")
    kb("Escape")
    assert t() == 1
    kb("i")
    jump(1.5)
    kb("o")
    page.get_by_label("播放速度").select_option("0.1")
    kb("Space")
    page.wait_for_timeout(700)
    kb("k")
    print("slow", t())
    assert 1.02 <= t() <= 1.14
    jump(1.4)
    kb("l")
    page.wait_for_function(
        "parseFloat(document.querySelector('[data-testid=time-readout]').textContent)<1.20"
    )
    kb("k")
    print("loop", t())
    assert 1 <= t() < 1.28
    jump(1.38)
    kb("j")
    page.wait_for_function(
        "parseFloat(document.querySelector('[data-testid=time-readout]').textContent)<1.32"
    )
    kb("k")
    print("reverse", t())
    assert 1.05 < t() < 1.35
    choose(vfr)
    verify_seek("cam0", args.vfr, [5, 17, 31, 46])
    choose(neg)
    verify_seek("cam0", args.edits, [5, 17, 31, 46])
    choose(aud)
    tid("audio-cam0").click()
    assert not tid("video-cam0").evaluate("v=>v.muted")
    page.get_by_title("切换音轨波形参考").click()
    page.wait_for_function(
        'document.querySelector(".wb-wave path")?.getAttribute("d")?.length>100'
    )
    tid("play-toggle").click()
    page.wait_for_timeout(250)
    kb("k")
    muted, audio_time = tid("video-cam0").evaluate("v=>[v.muted,v.currentTime]")
    print("audio", muted, audio_time)
    assert not muted and audio_time > 0
    choose(quad)
    page.get_by_text("展开网格").click()
    used = page.locator("video").evaluate_all("""videos=>videos.map(v=>{
       const {width,height}=v.getBoundingClientRect(),scale=Math.min(width/v.videoWidth,height/v.videoHeight)
       return scale*scale*v.videoWidth*v.videoHeight/innerWidth/innerHeight
    })""")
    print("quad area", sum(used))
    assert 0.55 <= sum(used) <= 1
    choose(existing)
    tid("answer-cycle-1").click()
    tid("human-submit").click()
    tid("mock-run").click()
    tid("history-tab").click()
    expect(page.locator(".wb-verdict")).to_have_text("存在分歧")
    print("errors", errors)
    assert not errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cam0", "cam1", "vfr", "edits", "audio"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--scratch", type=Path, default=Path.cwd())
    parser.add_argument("--backend-python", default=sys.executable)
    parser.add_argument(
        "--chrome", help="Browser executable; defaults to installed Chrome"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(
        prefix="playback-", dir=args.scratch.resolve()
    ) as folder:
        env = dict(
            os.environ, TDP_STUDIO_STORE=str(Path(folder) / "store"), PYTHONUTF8="1"
        )
        subprocess.run(
            [args.backend_python, "-m", "studio.backend.seed_mock_data"],
            cwd=ROOT,
            env=env,
            check=True,
        )
        try:
            with (
                server(Path(folder), args.backend_python, env) as base,
                sync_playwright() as pw,
                pw.chromium.launch(
                    channel=None if args.chrome else "chrome",
                    executable_path=args.chrome,
                    headless=True,
                ) as browser,
            ):
                verify(browser, base, args)
        except Exception:
            print(
                (Path(folder) / "server.log").read_text(
                    encoding="utf-8", errors="replace"
                )[-3000:],
                file=sys.stderr,
            )
            raise


if __name__ == "__main__":
    main()
