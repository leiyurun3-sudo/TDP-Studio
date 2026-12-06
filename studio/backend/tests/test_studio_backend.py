from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from io import BytesIO

import av
import numpy as np
import pytest
from fastapi.testclient import TestClient

from studio.backend.main import create_app


@pytest.fixture(scope="module")
def video_bytes():
    """Use nonzero PTS and irregular spacing; encode a real MP4 once."""
    buffer = BytesIO()
    with av.open(buffer, "w", format="mp4") as container:
        stream = container.add_stream("libx264", rate=25)
        stream.width = stream.height = 32
        stream.pix_fmt = "yuv420p"
        stream.codec_context.time_base = Fraction(1, 1000)
        stream.options = {"bf": "0"}
        for i, pts in enumerate((500, 540, 620, 660, 700)):
            pixels = np.full((32, 32, 3), 20 * i, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            frame.time_base = Fraction(1, 1000)
            frame.pts = pts
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    return buffer.getvalue()


def post(client, endpoint, **payload):
    response = client.post("/api/" + endpoint, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture()
def setup_store(tmp_path, video_bytes):
    client = TestClient(create_app(tmp_path))
    response = client.post("/api/assets", files={"file": ("test.mp4", video_bytes)})
    assert response.status_code == 201, response.text
    asset = response.json()
    clip = post(
        client, "clips", name="Full", asset_id=asset["id"], start_frame=0, end_frame=4
    )
    short = post(
        client, "clips", name="Short", asset_id=asset["id"], start_frame=0, end_frame=1
    )
    dataset = post(client, "datasets", name="Main")
    sample = post(
        client,
        "samples",
        name="Overlap",
        dataset_id=dataset["id"],
        channels=[
            {"clip_id": clip["id"], "slot": "west", "offset_s": 0.04},
            {"clip_id": short["id"], "slot": "near"},
        ],
    )
    schema = {
        "type": "object",
        "required": ["event", "label"],
        "properties": {
            "event": {
                "type": "object",
                "x-widget": "keyframe_timestamp",
                "required": ["slot", "frame"],
                "properties": {
                    "slot": {"type": "string", "enum": ["west"]},
                    "frame": {"type": "integer"},
                },
            },
            "label": {"type": "string", "enum": ["P", "Q"]},
        },
    }
    definition = post(
        client,
        "definitions",
        dataset_id=dataset["id"],
        name="Mark",
        guidelines="Use first turn.",
        version="1",
        schema=schema,
    )
    human = post(client, "annotators", name="Reviewer", type="human")
    ai = post(client, "annotators", name="Simulator", type="ai")
    base = {
        "sample_id": sample["id"],
        "definition_id": definition["id"],
        "annotator_id": human["id"],
    }
    return client, asset, dataset, base, ai


def test_decode_real_pts_dedupe_range_and_restart(setup_store, video_bytes, tmp_path):
    client, asset, _, _, _ = setup_store
    assert "frame_times_s" not in asset
    clock = client.get(f"/api/assets/{asset['id']}/clock").json()
    assert clock["frame_times_s"] == pytest.approx([0.5, 0.54, 0.62, 0.66, 0.7])
    assert asset["media_end_s"] > 0.7
    second = client.post("/api/assets", files={"file": ("renamed.mp4", video_bytes)})
    assert second.json()["id"] == asset["id"]
    restarted = TestClient(create_app(tmp_path))
    assert restarted.get("/api/workspace").json()["assets"] == [asset]
    served = restarted.get(asset["media_url"], headers={"Range": "bytes=3-10"})
    assert served.headers["cache-control"] == "private, max-age=3600, immutable"
    assert served.status_code == 206
    assert served.content == video_bytes[3:11]
    assert restarted.get(asset["media_url"]).content == video_bytes


def test_result_projection_and_statistics(setup_store):
    client, asset, dataset, base, ai = setup_store
    other = post(client, "datasets", name="Unrelated")
    for label in ("P", "Q"):
        post(
            client,
            "results",
            **base,
            answer={"event": {"slot": "west", "frame": 2}, "label": label},
        )
    model = post(client, "run", **{**base, "annotator_id": ai["id"]}, runner="mock")
    assert model["runner"] == "mock"
    assert model["answer"] == {"label": "P", "event": {"slot": "west", "frame": 1}}
    stats = client.get("/api/stats").json()
    assert stats["definitions"] == [
        {
            "definition_id": base["definition_id"],
            "samples": 1,
            "human_samples": 1,
            "ai_samples": 1,
            "human_results": 2,
            "ai_results": 1,
            "agreement_rate": 0,
            "class_pairs": 1,
            "keyframe_pairs": 1,
            "mae_frames": 1,
            "mae_ms": pytest.approx(80),
            "segment_pairs": 0,
            "mean_iou": None,
            "label_counts": {"label": {"P": 2, "Q": 1}},
            "first_pending_sample_id": None,
        }
    ]
    result = client.get(
        "/api/export", params={"dataset_id": dataset["id"], "annotator_id": ai["id"]}
    ).json()
    assert result["results"] == [model]
    assert result["dataset"] == dataset and result["assets"] == [asset]
    assert {c["clip_id"] for c in result["samples"][0]["channels"]} == {
        c["id"] for c in result["clips"]
    }
    assert result["annotators"] == [ai]
    assert (
        client.get(
            "/api/export",
            params={"dataset_id": other["id"], "definition_id": base["definition_id"]},
        ).status_code
        == 404
    )


@pytest.mark.parametrize(
    "answer",
    [
        {"label": "X", "event": {"slot": "west", "frame": 1}},
        {"label": "Q", "event": {"slot": "missing", "frame": 1}},
        {"label": "Q", "event": {"slot": "near", "frame": 1}},
        {"label": "Q", "event": {"slot": "west", "frame": 0}},
        {"label": "Q", "event": {"slot": "west", "frame": 3}},
        {"label": "Q", "event": {"slot": "west", "frame": 1, "extra": 0}},
        {"label": "Q", "event": {"slot": "west", "frame": True}},
        {"label": "Q"},
        {"label": "Q", "event": {"slot": "west", "frame": 1}, "extra": 1},
    ],
)
def test_schema_and_shared_play_range_are_enforced(setup_store, answer):
    client, _, _, base, _ = setup_store
    response = client.post("/api/results", json={**base, "answer": answer})
    assert response.status_code == 422
    assert client.get("/api/workspace").json()["results"] == []


def test_distinct_producers_and_cross_dataset_rejected(setup_store):
    client, _, _dataset, base, ai = setup_store
    answer = {"label": "Q", "event": {"slot": "west", "frame": 1}}
    assert (
        client.post(
            "/api/results", json={**base, "annotator_id": ai["id"], "answer": answer}
        ).status_code
        == 422
    )
    assert client.post("/api/run", json=base).status_code == 422
    other = post(client, "datasets", name="Other")
    other_def = post(
        client,
        "definitions",
        dataset_id=other["id"],
        name="Label",
        version="2",
        guidelines="Different rubric",
        schema={
            "type": "object",
            "properties": {"label": {"type": "string", "enum": ["P", "Q"]}},
            "required": ["label"],
        },
    )
    invalid = {**base, "definition_id": other_def["id"], "answer": {"label": "Q"}}
    assert client.post("/api/results", json=invalid).status_code == 422
    assert client.get("/api/workspace").json()["results"] == []


def test_invalid_views_and_reference_inputs_are_rejected(setup_store):
    client, asset, dataset, _, _ = setup_store
    for start, end in ((3, 2), (0, 5), (-1, 2)):
        response = client.post(
            "/api/clips",
            json={
                "asset_id": asset["id"],
                "name": "x",
                "start_frame": start,
                "end_frame": end,
            },
        )
        assert response.status_code == 422
    clip_id = client.get("/api/workspace").json()["clips"][0]["id"]
    channel = {"slot": "one", "clip_id": clip_id}
    for channels in ([channel, channel], [{**channel, "offset_s": 3}]):
        assert (
            client.post(
                "/api/samples",
                json={"name": "x", "dataset_id": dataset["id"], "channels": channels},
            ).status_code
            == 422
        )
    for prop in (
        {"type": "string", "$ref": "https://example.org"},
        {"type": "string", "enum": []},
    ):
        assert (
            client.post(
                "/api/definitions",
                json={
                    "name": "x",
                    "dataset_id": dataset["id"],
                    "version": "v",
                    "guidelines": "g",
                    "schema": {"type": "object", "properties": {"f": prop}},
                },
            ).status_code
            == 422
        )
    assert (
        client.post("/api/assets", files={"file": ("bad.mp4", b"invalid")}).status_code
        == 422
    )
    assert len(client.get("/api/workspace").json()["assets"]) == 1


def test_parallel_writes_from_independent_instances(tmp_path):
    clients = [TestClient(create_app(tmp_path)) for _ in range(2)]

    def create(i):
        return post(clients[i % 2], "datasets", name=f"set {i}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        created = list(pool.map(create, range(16)))
    stored = clients[0].get("/api/workspace").json()
    assert {d["id"] for d in stored["datasets"]} == {d["id"] for d in created}


def test_event_anchor_identity_and_consistency(setup_store):
    client, _, dataset, _, _ = setup_store
    clips = client.get("/api/workspace").json()["clips"]
    west = {
        "slot": "west",
        "clip_id": clips[0]["id"],
        "offset_s": 0.08,
        "anchor_frame": 2,
    }
    near = {"slot": "near", "clip_id": clips[1]["id"], "anchor_frame": 1}
    body = {"dataset_id": dataset["id"], "name": "Marked"}
    created = post(client, "samples", **body, channels=[west, near])
    view = client.get("/api/export", params={"dataset_id": dataset["id"]}).json()
    assert next(s for s in view["samples"] if s["id"] == created["id"])["channels"][
        0
    ] == {**west, "kind": "video"}
    for bad in (
        {**near, "anchor_frame": None},
        {**near, "anchor_frame": 3},
        {**near, "anchor_frame": 0},
        {**west, "anchor_frame": 0, "slot": "near"},
    ):
        assert (
            client.post(
                "/api/samples", json={**body, "channels": [west, bad]}
            ).status_code
            == 422
        )
