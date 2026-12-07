"""Run the two seeded cases through a real local browser in an isolated store.

Run after building studio/frontend. The Python used to run this script needs
Playwright; --backend-python may point to a separate Studio environment.
"""

import argparse
import csv
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]


def read_json(url):
    with urlopen(url, timeout=4) as response:
        return json.load(response)


def wait_ready(base, process):
    for _ in range(100):
        if process.poll() is not None:
            raise RuntimeError("Server exited; see server.log")
        try:
            if (
                read_json(base + "/api/studio-info")["application"]
                == "tdp-local-studio"
            ):
                return
        except OSError:
            time.sleep(0.15)
    raise TimeoutError("Studio startup timed out")


@contextmanager
def server(workdir, executable, env):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with (workdir / "server.log").open("wb") as log:
        proc = subprocess.Popen(
            [
                executable,
                "-m",
                "uvicorn",
                "studio.serve:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
        )
        try:
            wait_ready(base, proc)
            yield base
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def media_probe(page, slot, expected_time):
    video = page.get_by_test_id("video-" + slot)
    video.wait_for()
    page.wait_for_function(
        """([slot, t]) => {
          const v=document.querySelector('[data-testid="video-'+slot+'"]');
          return v && !v.seeking && v.readyState>=2 && Math.abs(v.currentTime-t)<0.003;
        }""",
        arg=[slot, expected_time],
    )
    return painted_frame(video)


def painted_frame(video):
    return video.evaluate("""v=>{
      const c=document.createElement('canvas');
      c.width=v.videoWidth;c.height=v.videoHeight;
      const ctx=c.getContext('2d', {willReadFrequently:true});ctx.drawImage(v,0,0);
      const segments=[[3,0],[6,3],[6,10],[3,14],[0,10],[0,3],[3,7]];
      const codes=["abcdef","bc","abdeg","abcdg","bcfg","acdfg","acdefg","abc","abcdefg","abcdfg"];
      let original=0;
      for(let i=0;i<4;i++){
        const pattern=segments.map(([x,y],j)=>
          ctx.getImageData(556+15*i+x,25+y,1,1).data[0]>135?'abcdefg'[j]:'').join('');
        const digit=codes.indexOf(pattern);
        if(digit<0) throw Error('Unrecognized encoded frame digit '+pattern);
        original=original*10+digit;
      }
      return {media_s:v.currentTime, painted_raw_frame:original,
              light_rgb:Array.from(ctx.getImageData(30,28,1,1).data).slice(0,3)};
    }""")


def steps(page, n):
    for _ in range(n):
        page.get_by_test_id("step-next").click()


def seek_slider(page, t):
    page.get_by_test_id("sample-time").evaluate(
        """(el, value)=>{
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, value);
      el.dispatchEvent(new Event('input', {bubbles:true}));
      el.dispatchEvent(new Event('change', {bubbles:true}));
    }""",
        str(t),
    )


def check_exports(page, directory, dataset, definition_id, expected):
    page.get_by_test_id("nav-export").click()
    page.get_by_test_id("dataset-select").select_option(dataset["id"])
    page.get_by_label("标注定义").select_option(definition_id)
    saved = {}
    for role, result in expected.items():
        author = result["annotator_id"]
        with page.expect_response(
            lambda r, author=author: (
                "/api/export?" in r.url and author in r.url and r.ok
            )
        ):
            page.get_by_label("标注员").select_option(author)
        with page.expect_download() as trigger:
            page.get_by_test_id("export-json").click()
        path = directory / (role + "-manifest.json")
        trigger.value.save_as(path)
        manifest = json.loads(path.read_text(encoding="utf-8"))
        assert manifest["filters"]["annotator_id"] == author
        assert manifest["filters"]["definition_id"] == definition_id
        assert manifest["results"] == [result]
        assert [s["id"] for s in manifest["samples"]] == [result["sample_id"]]
        assert len(manifest["clips"]) == len(manifest["assets"]) == 2
        assert all("frame_times_s" not in a for a in manifest["assets"])
        saved[role] = path.name
    page.get_by_test_id("export-author").select_option("human")
    page.get_by_label("包含逐帧 PTS 时钟表").check()
    for fmt in ["json", "jsonl", "csv"]:
        page.get_by_test_id("export-format").select_option(fmt)
        with page.expect_download() as done:
            page.get_by_test_id("export-json").click()
        path = directory / ("human-with-clock." + fmt)
        done.value.save_as(path)
        content = path.read_text(encoding="utf-8-sig")
        assert expected["human"]["sample_id"] in content
        if fmt == "json":
            assert all(
                len(a["frame_times_s"]) == a["frame_count"]
                for a in json.loads(content)["assets"]
            )
        elif fmt == "jsonl":
            assert len([json.loads(line) for line in content.splitlines()]) == 1
        else:
            assert list(csv.DictReader(content.splitlines()))
        saved[fmt] = path.name
    return saved


def check_event_alignment(page, base, directory, dataset, original):
    page.get_by_test_id("nav-workbench").click()
    page.get_by_test_id("dataset-select").select_option(dataset["id"])
    page.get_by_test_id("sample-select").select_option(original["id"])
    page.get_by_test_id("alignment-mode").click()
    page.get_by_label("新样本名称").fill("按首次亮灯重新对齐")
    offsets = page.get_by_label("起点偏移")
    strip = page.get_by_test_id("track-view_side").bounding_box()
    x, y = strip["x"] + strip["width"] / 2, strip["y"] + strip["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 25, y, steps=6)
    page.mouse.up()
    assert float(offsets.nth(1).input_value()) > 0.4
    offsets.nth(1).fill("0")
    apply = page.get_by_test_id("apply-event-alignment")
    expect(apply).to_be_disabled()
    selected = {}
    for slot, frame in [("view_front", 20), ("view_side", 35)]:
        page.get_by_test_id("event-frame-" + slot).fill(str(frame))
        choose = page.get_by_test_id("event-select-" + slot)
        expect(choose).to_be_enabled()
        painted = media_probe(page, slot, 1.0 if slot == "view_front" else 1.4)
        assert (
            painted["painted_raw_frame"] == frame and painted["light_rgb"][0] > 200
        ), painted
        selected[slot] = painted
        choose.click()
    apply.click()
    expect(offsets.nth(0)).to_have_value("0")
    expect(offsets.nth(1)).to_have_value("0.4")
    page.screenshot(path=directory / "event-selection.png", full_page=True)
    with page.expect_response(
        lambda r: r.url.endswith("/api/samples") and r.request.method == "POST"
    ) as created:
        page.get_by_test_id("save-alignment").click()
    assert created.value.ok, created.value.text()
    new_sample = created.value.json()
    expect(page.get_by_test_id("sample-select")).to_have_value(new_sample["id"])
    expect(page.get_by_test_id("status-note")).to_have_text("新样本已保存")
    state = read_json(base + "/api/workspace")
    assert original == next(s for s in state["samples"] if s["id"] == original["id"])
    assert new_sample == next(
        s for s in state["samples"] if s["id"] == new_sample["id"]
    )
    assert [c["anchor_frame"] for c in new_sample["channels"]] == [20, 35]
    assert [c["offset_s"] for c in new_sample["channels"]] == [0, 0.4]
    assert new_sample["source_sample_id"] == original["id"]
    manifest = read_json(base + "/api/export?dataset_id=" + dataset["id"])
    assert new_sample == next(
        s for s in manifest["samples"] if s["id"] == new_sample["id"]
    )
    page.reload()
    page.get_by_test_id("dataset-select").select_option(dataset["id"])
    page.get_by_test_id("sample-select").select_option(new_sample["id"])
    observations = {}
    for label, t, expected_frames, flash in [
        ("aligned", 1.0, [20, 35], [True, True]),
        ("heldout_front_onset", 2.50, [50, 72], [True, False]),
        ("heldout_both_bright", 2.52, [50, 73], [True, True]),
    ]:
        seek_slider(page, t)
        pair = [
            media_probe(page, slot, t + offset)
            for slot, offset in [("view_front", 0), ("view_side", 0.4)]
        ]
        assert [obs["painted_raw_frame"] for obs in pair] == expected_frames, pair
        assert [obs["light_rgb"][0] > 200 for obs in pair] == flash, pair
        observations[label] = pair
    # First bright frame of the second pulse on each camera, independent of the aligned event.
    frame_tables = {
        a["id"]: read_json(base + "/api/assets/" + a["id"] + "/clock")["frame_times_s"]
        for a in state["assets"]
    }
    clips = {c["id"]: c for c in state["clips"]}
    onset = []
    for channel, frame in zip(new_sample["channels"], [50, 73]):
        clip = clips[channel["clip_id"]]
        times = frame_tables[clip["asset_id"]]
        onset.append(times[frame] - times[clip["start_frame"]] - channel["offset_s"])
    residual = round((onset[1] - onset[0]) * 1000, 6)
    assert residual == 20.0
    return {
        "sample": new_sample,
        "event_picker_frames": selected,
        "aligned_playback": observations,
        "heldout_first_bright_frame_times_s": onset,
        "heldout_first_bright_difference_ms": residual,
    }


def run_cases(page, base, directory):
    w = read_json(base + "/api/workspace")
    stats = {
        k: len(w[k])
        for k in (
            "assets",
            "clips",
            "datasets",
            "samples",
            "definitions",
            "annotators",
            "results",
        )
    }
    assert stats == {
        "assets": 3,
        "clips": 6,
        "datasets": 2,
        "samples": 4,
        "definitions": 2,
        "annotators": 2,
        "results": 0,
    }, stats
    ds_a, ds_b = sorted(w["datasets"], key=lambda d: d["name"])
    samp_a = next(s for s in w["samples"] if s["name"] == "同步视角 01")
    samp_b = next(s for s in w["samples"] if s["name"] == "亮灯片段 02")
    human = next(a for a in w["annotators"] if a["type"] == "human")
    ai = next(a for a in w["annotators"] if a["type"] == "ai")
    page.goto(base)
    expect(page.locator("body")).to_have_css("background-color", "rgb(27, 29, 36)")
    page.get_by_test_id("dataset-select").select_option(ds_a["id"])
    page.get_by_test_id("sample-select").select_option(samp_a["id"])
    before = [
        media_probe(page, slot, start)
        for slot, start in (("view_front", 0), ("view_side", 0.4))
    ]
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("?")
    expect(page.locator(".key-help")).to_be_visible()
    page.keyboard.press("?")
    expect(page.locator(".key-help")).not_to_be_visible()
    page.keyboard.press("Shift+ArrowRight")
    steps(page, 9)
    dark = [
        media_probe(page, slot, start + 0.95)
        for slot, start in (("view_front", 0), ("view_side", 0.4))
    ]
    steps(page, 1)
    light = [
        media_probe(page, slot, start + 1)
        for slot, start in (("view_front", 0), ("view_side", 0.4))
    ]
    assert all(p["light_rgb"][0] < 100 for p in dark) and all(
        p["light_rgb"][0] > 200 for p in light
    ), (
        dark,
        light,
    )
    assert [p["painted_raw_frame"] for p in light] == [20, 35], light
    page.keyboard.press("2")
    with page.expect_response(
        lambda r: r.url.endswith("/api/results") and r.request.method == "POST" and r.ok
    ):
        page.keyboard.press("Control+Enter")
    with page.expect_response(
        lambda r: r.url.endswith("/api/run") and r.request.method == "POST" and r.ok
    ):
        page.get_by_test_id("mock-run").click()
    expect(page.get_by_test_id("status-note")).to_have_text("算法结果已保存")
    page.get_by_test_id("history-tab").click()
    expect(page.get_by_text("存在分歧", exact=True)).to_be_visible()
    expect(page.locator(".history article")).to_have_count(2)
    expect(page.get_by_test_id("status-note")).to_have_count(0)
    page.screenshot(path=directory / "dual-view.png", full_page=True)
    page.get_by_test_id("copy-position").click()
    page.wait_for_url(lambda url: "view=compare" in url)
    page.reload()
    expect(page.get_by_test_id("history-tab")).to_have_attribute("aria-pressed", "true")
    expect(page.locator(".history article")).to_have_count(2)
    page.get_by_test_id("dataset-select").select_option(ds_b["id"])
    page.get_by_test_id("sample-select").select_option(samp_b["id"])
    media_probe(page, "view_main", 5)
    page.get_by_test_id("step-prev").click()
    media_probe(page, "view_main", 5)
    seek_slider(page, 1)
    first = media_probe(page, "view_main", 6)
    assert first["light_rgb"][0] > 200 and first["painted_raw_frame"] == 120, first
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("m")
    expect(page.get_by_test_id("marker-draft-first")).to_be_visible()
    seek_slider(page, 2.5)
    second = media_probe(page, "view_main", 7.5)
    assert second["light_rgb"][0] > 200 and second["painted_raw_frame"] == 150, second
    page.get_by_test_id("capture-second").click()
    with page.expect_response(
        lambda r: r.url.endswith("/api/results") and r.request.method == "POST" and r.ok
    ):
        page.get_by_test_id("human-submit").click()
    seek_slider(page, 3.8)
    media_probe(page, "view_main", 8.8)
    page.get_by_test_id("play-toggle").click()
    page.wait_for_function("""()=>{
      const v=document.querySelector('[data-testid="video-view_main"]');
      return v && v.paused && !v.seeking && v.currentTime>=8.98 && v.currentTime<=9;
    }""")
    end = media_probe(page, "view_main", 9)
    assert end["painted_raw_frame"] == 179, end
    page.screenshot(path=directory / "keyframes.png", full_page=True)
    page.reload()
    state = read_json(base + "/api/workspace")
    results = state["results"]
    manual = next(
        a
        for a in results
        if a["sample_id"] == samp_a["id"] and a["annotator_id"] == human["id"]
    )
    mock = next(
        a
        for a in results
        if a["sample_id"] == samp_a["id"] and a["annotator_id"] == ai["id"]
    )
    markers = next(a for a in results if a["sample_id"] == samp_b["id"])
    assert manual["answer"] == {"cycle": "B"} and mock["id"] != manual["id"]
    assert markers["answer"] == {
        "first": {"slot": "view_main", "frame": 120},
        "second": {"slot": "view_main", "frame": 150},
    }, markers
    assert len(results) == 3 and len(state["assets"]) == 3
    page.get_by_test_id("nav-stats").click()
    page.get_by_role("heading", name="任务覆盖率与人机对比").wait_for()
    page.screenshot(path=directory / "stats.png", full_page=True)
    snapshot = read_json(base + "/api/stats")
    by_definition = {d["definition_id"]: d for d in snapshot["definitions"]}
    assert by_definition[manual["definition_id"]]["human_samples"] == 1
    assert by_definition[manual["definition_id"]]["ai_samples"] == 1
    assert by_definition[markers["definition_id"]]["ai_samples"] == 0
    assert snapshot["agreement_rate"] == 0
    pending = by_definition[manual["definition_id"]]["first_pending_sample_id"]
    page.get_by_test_id("pending-" + manual["definition_id"]).click()
    expect(page.get_by_test_id("sample-select")).to_have_value(pending)
    expect(page.get_by_test_id("definition-select")).to_have_value(
        manual["definition_id"]
    )
    exports = check_exports(
        page, directory, ds_a, manual["definition_id"], {"human": manual, "mock": mock}
    )
    event_evidence = check_event_alignment(page, base, directory, ds_a, samp_a)
    return {
        "seed_counts": stats,
        "initial_media": before,
        "before_flash": dark,
        "aligned_flash": light,
        "second_clip_frames": markers["answer"],
        "second_clip_media": [first, second, end],
        "manually_submitted": manual,
        "mock_result": mock,
        "stats": snapshot,
        "exports": exports,
        "manual_event_alignment": event_evidence,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--backend-python", default=sys.executable)
    parser.add_argument(
        "--chrome",
        default=None,
        help="Chrome executable; defaults to installed Chrome channel",
    )
    args = parser.parse_args()
    directory = args.output.resolve()
    directory.mkdir(parents=True, exist_ok=False)
    env = dict(
        os.environ, TDP_STUDIO_STORE=str(directory / "data_store"), PYTHONUTF8="1"
    )
    command = [args.backend_python, "-m", "studio.backend.seed_mock_data"]
    with (directory / "seed.log").open("wb") as logs:
        subprocess.run(
            command,
            cwd=ROOT,
            env=env,
            stdout=logs,
            stderr=subprocess.STDOUT,
            check=True,
        )
        with server(directory, args.backend_python, env) as base:
            original = read_json(base + "/api/workspace")
            subprocess.run(
                command,
                cwd=ROOT,
                env=env,
                stdout=logs,
                stderr=subprocess.STDOUT,
                check=True,
            )
            assert original == read_json(base + "/api/workspace"), (
                "Second seed altered the workspace"
            )
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    channel=None if args.chrome else "chrome",
                    executable_path=args.chrome,
                    headless=True,
                )
                try:
                    page = browser.new_page(
                        viewport={"width": 1440, "height": 900}, accept_downloads=True
                    )
                    page.set_default_timeout(8000)
                    errors = []
                    page.on("pageerror", lambda exc: errors.append(str(exc)))
                    page.on(
                        "console",
                        lambda msg: (
                            errors.append(msg.text) if msg.type == "error" else None
                        ),
                    )
                    try:
                        report = run_cases(page, base, directory)
                        from verify_management import check_management

                        report["management"] = check_management(page, base, directory)
                        from verify_spatial import check_spatial

                        report["spatial_annotation"] = check_spatial(page, base)
                        assert not errors, errors
                        report["browser_errors"] = errors
                        (directory / "report.json").write_text(
                            json.dumps(report, indent=2, ensure_ascii=False),
                            encoding="utf-8",
                        )
                    except Exception:
                        page.screenshot(path=directory / "failure.png")
                        raise
                finally:
                    browser.close()
    print(directory / "report.json")


if __name__ == "__main__":
    main()
