import csv
import io
import json
import threading
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, HTTPServer

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient

from studio.backend.main import create_app
from studio.backend.tests.test_studio_backend import post
from studio.backend.tests.test_studio_backend import setup_store as setup_store  # noqa: PLC0414
from studio.backend.tests.test_studio_backend import video_bytes as video_bytes  # noqa: PLC0414


def encoded(container_type, cover=False, start=0):
    buf = io.BytesIO()
    with av.open(buf, "w", format=container_type) as mux:
        stream = mux.add_stream(
            "libvpx" if container_type == "webm" else "libx264", rate=25
        )
        stream.width = stream.height = 32
        stream.pix_fmt = "yuv420p"
        if cover:
            pic = mux.add_stream("mjpeg", rate=1)
            pic.width = pic.height = 32
            pic.pix_fmt = "yuvj420p"
            pic.disposition = av.stream.Disposition.attached_pic
        for idx in range(start, 8):
            pixels = np.full((32, 32, 3), abs(20 * idx), dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            frame.time_base = Fraction(1, 25)
            frame.pts = idx
            for packet in stream.encode(frame):
                mux.mux(packet)
        for packet in stream.encode():
            mux.mux(packet)
        if cover:
            frame.pts = 0
            for packet in pic.encode(frame):
                mux.mux(packet)
            for packet in pic.encode():
                mux.mux(packet)
    return buf.getvalue()


@pytest.mark.parametrize(
    "ext,start,cover", [("mp4", -2, False), ("mp4", 0, True), ("webm", 0, False)]
)
def test_container_quirks_preserve_visible_frames(tmp_path, ext, start, cover):
    data = encoded(ext, cover, start)
    client = TestClient(create_app(tmp_path))
    with av.open(io.BytesIO(data)) as source:
        if cover:
            assert len(source.streams.video) == 2
            assert (
                source.streams.video[1].disposition & av.stream.Disposition.attached_pic
            )
        if ext == "webm":
            assert source.streams.video[0].duration is None
        expected = [float(f.pts * f.time_base) for f in source.decode(video=0)]
    asset = client.post("/api/assets", files={"file": ("clip." + ext, data)}).json()
    assert asset["clock"] == "packet_pts" and asset["frame_count"] == len(expected) == 8
    assert asset["discarded_packets"] == -start
    assert asset["pts_origin_s"] == start / 25
    clock = client.get("/api/assets/" + asset["id"] + "/clock")
    assert clock.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert clock.json()["frame_times_s"] == expected
    assert clock.json()["media_end_s"] > expected[-1]
    thumb = client.get(asset["thumbnail_url"])
    assert thumb.headers["cache-control"] == clock.headers["cache-control"]
    assert thumb.content[:2] == bytes.fromhex("ffd8")


def test_v1_migration_preserves_ids_and_exact_frame_table(tmp_path, setup_store):
    client, asset, *_ = setup_store
    state = client.get("/api/workspace").json()
    clock = client.get("/api/assets/" + asset["id"] + "/clock").json()
    state["assets"] = [
        {
            k: asset[k]
            for k in (
                "id",
                "name",
                "kind",
                "sha256",
                "size_bytes",
                "media_url",
                "media_type",
                "duration_s",
                "media_end_s",
            )
        }
    ]
    state["assets"][0].update(frame_times_s=clock["frame_times_s"], clock="decoded_pts")
    state["format_version"] = 1
    manifest = tmp_path / "workspace.json"
    manifest.write_text(json.dumps(state), encoding="utf-8")
    (tmp_path / "clocks" / (asset["sha256"] + ".json")).unlink()
    migrated = client.get("/api/workspace").json()
    assert migrated["format_version"] == 2 and migrated["samples"] == state["samples"]
    assert migrated["assets"][0]["id"] == asset["id"]
    assert migrated["assets"][0]["clock"] == "decoded_pts"
    assert "frame_times_s" not in manifest.read_text("utf-8")
    assert client.get("/api/assets/" + asset["id"] + "/clock").json() == clock
    assert client.get("/api/workspace").json() == migrated


def rich_definition(client, dataset_id):
    properties = {
        "choices": {
            "type": "array",
            "items": {"type": "string", "enum": ["first", "last"]},
            "minItems": 1,
        },
        "comment": {"type": "string", "maxLength": 16},
        "score": {"type": "number", "minimum": 2, "maximum": 5},
        "range": {
            "type": "object",
            "x-widget": "temporal_segment",
            "properties": {
                "slot": {"type": "string", "enum": ["west"]},
                "start_frame": {"type": "integer"},
                "end_frame": {"type": "integer"},
            },
            "required": ["slot", "start_frame", "end_frame"],
        },
    }
    schema = {
        "type": "object",
        "properties": properties,
        "required": ["choices", "score", "range"],
    }
    return post(
        client,
        "definitions",
        name="Flexible",
        version="1",
        guidelines="Document the interval",
        dataset_id=dataset_id,
        schema=schema,
    )


def test_rich_validation_and_all_export_formats(setup_store):
    client, asset, ds, base, ai = setup_store
    definition = rich_definition(client, ds["id"])
    ref = {**base, "definition_id": definition["id"]}
    interval = {"slot": "west", "start_frame": 1, "end_frame": 2}
    valid = {
        "choices": ["first"],
        "range": interval,
        "score": 2.5,
        "comment": "=malicious",
    }
    for patch in [
        {"choices": []},
        {"choices": ["bad"]},
        {"choices": ["first", "first"]},
        {"score": 1},
        {"score": True},
        {"comment": "-" * 17},
        {"range": {**interval, "start_frame": 0}},
        {"range": {**interval, "end_frame": 3}},
        {"range": {**interval, "start_frame": 2, "end_frame": 1}},
        {"range": {**interval, "slot": "near"}},
        {"range": {**interval, "start_frame": 1.0}},
    ]:
        assert (
            client.post(
                "/api/results", json={**ref, "answer": {**valid, **patch}}
            ).status_code
            == 422
        )
    manual = post(client, "results", **ref, answer=valid)
    predicted = post(client, "run", **{**ref, "annotator_id": ai["id"]})
    assert predicted["answer"]["range"] == interval
    assert client.get("/api/stats").json()["agreement_rate"] == 1
    args = {"dataset_id": ds["id"], "annotator_type": "human"}
    view = client.get("/api/export", params=args)
    assert view.headers["x-result-count"] == "1"
    assert "frame_times_s" not in view.json()["assets"][0]
    assert view.json()["results"] == [manual]
    lines = client.get(
        "/api/export", params={**args, "format": "jsonl", "include_clock": "true"}
    ).text.splitlines()
    (row,) = [json.loads(s) for s in lines]
    assert row["sample"]["id"] == base["sample_id"]
    assert row["assets"][0]["frame_times_s"][0] == 0.5
    response = client.get("/api/export", params={**args, "format": "csv"})
    (csv_row,) = csv.DictReader(io.StringIO(response.text))
    assert csv_row["answer.range.end_frame"] == "2"
    assert csv_row["answer.comment"] == "'=malicious"
    assert json.loads(csv_row["channels"])[0]["sha256"] == asset["sha256"]


def test_delete_references_patch_and_historical_provenance(setup_store):
    client, asset, ds, base, _ai = setup_store
    sample = client.get("/api/workspace").json()["samples"][0]
    url = "/api/samples/" + sample["id"]
    edited = {"channels": sample["channels"], "expected_revision": sample["revision"]}
    assert client.patch(url, json=edited).json()["revision"] == 2
    assert client.patch(url, json=edited).status_code == 409
    valid = {"event": {"slot": "west", "frame": 1}, "label": "P"}
    assert (
        client.post(
            "/api/results", json={**base, "answer": valid, "expected_revision": 1}
        ).status_code
        == 409
    )
    result = post(client, "results", **base, answer=valid, expected_revision=2)
    assert client.patch(url, json={"channels": sample["channels"]}).status_code == 409
    clone = post(
        client,
        "samples",
        channels=sample["channels"],
        source_sample_id=sample["id"],
        dataset_id=ds["id"],
        name="Derived",
    )
    definition = client.get("/api/workspace").json()["definitions"][0]
    revised = post(
        client,
        "definitions",
        **{
            k: v
            for k, v in definition.items()
            if k not in {"id", "version", "source_definition_id"}
        },
        source_definition_id=definition["id"],
        version="2",
    )
    for coll, id_ in [
        ("assets", asset["id"]),
        ("clips", sample["channels"][0]["clip_id"]),
        ("datasets", ds["id"]),
        ("samples", sample["id"]),
        ("definitions", definition["id"]),
        ("annotators", base["annotator_id"]),
    ]:
        path = f"/api/{coll}/{id_}"
        assert client.patch(path, json={"name": "New title"}).status_code == 200
        assert client.delete(path).status_code == 409
    assert client.delete("/api/results/" + result["id"]).status_code == 200
    assert clone["id"] in client.delete(url).json()["detail"]
    assert (
        revised["id"]
        in client.delete("/api/definitions/" + definition["id"]).json()["detail"]
    )
    for c in ["samples", "definitions", "datasets", "annotators", "clips", "assets"]:
        for record in reversed(client.get("/api/workspace").json()[c]):
            assert client.delete("/api/" + c + "/" + record["id"]).status_code == 200


def test_http_runner_validates_output_and_stale_inference(setup_store):
    client, asset, _ds, base, ai = setup_store
    target = "/api/runners/http_webhook"
    ref = {**base, "annotator_id": ai["id"], "runner": "http_webhook"}
    response = {"answer": {"event": {"slot": "west", "frame": 2}, "label": "P"}}
    messages = []
    reconfigure = True

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages.append(data)
            if reconfigure:
                sample = data["sample"]
                client.patch(
                    "/api/samples/" + sample["id"],
                    json={"channels": sample["channels"]},
                )
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(response).encode())

    for bad in (
        "file:///tmp/out",
        "http://127.0.0.1@bad.test/run",
        "http://169.254.169.254/",
    ):
        assert client.put(target, json={"url": bad}).status_code == 422
    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/infer"
        assert client.put(target, json={"url": url}).json()["configured"]
        assert client.get("/api/runners").json()[1]["url"] == url
        assert client.post("/api/run", json=ref).status_code == 409
        reconfigure = False
        assert post(client, "run", **ref)["answer"] == response["answer"]
        assert messages[-1]["media_refs"][0]["asset"]["sha256"] == asset["sha256"]
        assert messages[-1]["definition"]["schema"]["type"] == "object"
        response["answer"]["label"] = "invalid"
        assert client.post("/api/run", json=ref).status_code == 422
        assert len(client.get("/api/workspace").json()["results"]) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_raw_stream_same_asset_and_atomic_failure(tmp_path, video_bytes, monkeypatch):
    client = TestClient(create_app(tmp_path))
    path = "/api/assets/stream"
    params = {"name": "视频.mp4"}
    with monkeypatch.context() as ctx:
        ctx.setattr("studio.backend.repository.MAX_MEDIA_BYTES", len(video_bytes) - 1)
        assert client.post(path, params=params, content=video_bytes).status_code == 422
    assert client.get("/api/workspace").json()["assets"] == []
    assert list((tmp_path / "media").iterdir()) == []
    a = client.post(path, params=params, content=video_bytes)
    assert a.status_code == 201
    b = client.post("/api/assets", files={"file": ("same.mp4", video_bytes)})
    assert b.json() == a.json()
    assert a.json()["name"] == "视频.mp4"


def test_stats_temporal_iou_and_dataset_filter(setup_store):
    client, _asset, ds, base, ai = setup_store
    other = post(client, "datasets", name="EmptyDataset")
    definition = rich_definition(client, ds["id"])
    ref = {**base, "definition_id": definition["id"]}
    # On this VFR clip frame 1 lasts 80 ms and frame 2 lasts 40 ms.
    # Human [1, 1] and mock [1, 2] overlap for 80 of 120 ms.
    post(
        client,
        "results",
        **ref,
        answer={
            "choices": ["first"],
            "score": 3,
            "range": {"slot": "west", "start_frame": 1, "end_frame": 1},
        },
    )
    post(client, "run", **{**ref, "annotator_id": ai["id"]})
    all_stats = client.get("/api/stats").json()
    assert all_stats["segment_pairs"] == 1
    assert all_stats["mean_iou"] == pytest.approx(2 / 3)
    scoped = client.get("/api/stats", params={"dataset_id": ds["id"]}).json()
    assert scoped["datasets"] == 1 and scoped["samples"] == 1
    assert scoped["mean_iou"] == pytest.approx(2 / 3)
    empty = client.get("/api/stats", params={"dataset_id": other["id"]}).json()
    assert empty["datasets"] == 1 and empty["samples"] == 0 and empty["results"] == 0
    assert (
        client.get("/api/stats", params={"dataset_id": "nonexistent"}).status_code
        == 404
    )
    conflict = client.delete("/api/annotators/" + base["annotator_id"])
    assert conflict.status_code == 409
    assert "标注记录" in conflict.json()["detail"]
    assert "AnnotationResult" not in conflict.json()["detail"]
