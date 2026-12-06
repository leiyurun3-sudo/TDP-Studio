"""Compare independent pixel decode with the indexed clock and actual localhost ingest.

Run at the repository root: python -m studio.tests.benchmark_media INPUT_DIR OUTPUT_DIR
Each repeat uses a fresh directory. Existing workspaces and source clips are read-only.
"""

import argparse
import hashlib
import json
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import av
import httpx
import uvicorn

from studio.backend.main import create_app
from studio.backend.repository import MEDIA_TYPES, decode_clock


@contextmanager
def local_api(store):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        config = uvicorn.Config(create_app(store), log_level="error")
        server = uvicorn.Server(config)
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.1)
            if not server.started:
                raise TimeoutError("Local service did not start")
            base = f"http://127.0.0.1:{sock.getsockname()[1]}"
            with httpx.Client(base_url=base, timeout=60, trust_env=False) as client:
                client.get("/api/workspace").raise_for_status()
                yield client
        finally:
            server.should_exit = True
            thread.join(timeout=20)


def run(folder, output, repeats):
    paths = [p for p in sorted(folder.iterdir()) if p.suffix.lower() in MEDIA_TYPES]
    if not paths or repeats < 1:
        raise ValueError("Provide videos and at least one repeat")
    output.mkdir(parents=True, exist_ok=False)
    results = {}
    for path in paths:
        with path.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        start = time.perf_counter()
        with av.open(str(path)) as c:
            stream = next(
                s
                for s in c.streams.video
                if not (s.disposition & av.stream.Disposition.attached_pic)
            )
            decoded = [float(f.pts * f.time_base) for f in c.decode(stream)]
        baseline = (time.perf_counter() - start) * 1000
        scans = []
        for _ in range(repeats):
            start = time.perf_counter()
            index = decode_clock(path)
            scans.append((time.perf_counter() - start) * 1000)
        assert [t + index.clock.pts_shift_s for t in decoded] == list(
            index.clock.frame_times_s
        ), path
        results[path.name] = {
            "sha256": digest,
            "bytes": path.stat().st_size,
            "frames": len(decoded),
            "discarded": index.discarded,
            "basis": index.basis,
            "decode_ms": baseline,
            "index_ms": median(scans),
            "http_ms": [],
            "clock_matches_decoded": True,
        }
    for _ in range(repeats):
        with TemporaryDirectory(dir=output) as tmp, local_api(Path(tmp)) as api:
            for path in paths:
                item = results[path.name]
                with path.open("rb") as source:
                    start = time.perf_counter()
                    r = api.post(
                        "/api/assets/stream", params={"name": path.name}, content=source
                    )
                    item["http_ms"].append((time.perf_counter() - start) * 1000)
                r.raise_for_status()
                asset = r.json()
                assert (
                    asset["sha256"] == item["sha256"]
                    and asset["frame_count"] == item["frames"]
                )
                assert api.get(asset["thumbnail_url"]).content.startswith(
                    bytes.fromhex("ffd8")
                )
            light = api.get("/api/workspace")
            manifest = light.json()
            for asset in manifest["assets"]:
                table = api.get("/api/assets/" + asset["id"] + "/clock")
                table.raise_for_status()
                asset["frame_times_s"] = table.json()["frame_times_s"]
            inline_bytes = len(
                json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode()
            )
            storage_bytes = (Path(tmp) / "workspace.json").stat().st_size
    for row in results.values():
        row["http_median_ms"] = median(row["http_ms"])
    return {
        "repeats": repeats,
        "av": av.__version__,
        "videos": results,
        "workspace_response_bytes": len(light.content),
        "workspace_file_bytes": storage_bytes,
        "same_projection_with_inline_times_bytes": inline_bytes,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    report = run(args.inputs, args.output, args.repeats)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    (args.output / "report.json").write_text(text, encoding="utf-8")
    print(text)
