import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from studio.backend.main import create_app
from studio.backend.spatial import spatial_field
from studio.backend.tests.test_studio_backend import post
from studio.backend.tests.test_studio_backend import setup_store as setup_store  # noqa: PLC0414
from studio.backend.tests.test_studio_backend import video_bytes as video_bytes  # noqa: PLC0414


def definition(client, dataset, field):
    return post(
        client,
        "definitions",
        name="Image markup",
        version="1",
        dataset_id=dataset["id"],
        guidelines="Mark the ball in the displayed frame.",
        schema={
            "type": "object",
            "properties": {"shapes": field},
            "required": ["shapes"],
        },
    )


def observation(**changes):
    return {
        "slot": "west",
        "frame": 1,
        "track_id": "ball-1",
        "label": "ball",
        "kind": "point",
        "visibility": "visible",
        "points": [[0.25, 0.75]],
        **changes,
    }


def test_spatial_short_schema_restart_and_export(setup_store, tmp_path):
    client, _, dataset, base, _ = setup_store
    result_def = definition(
        client, dataset, {"type": "array", "x-widget": "spatial_observations"}
    )
    full = result_def["schema"]["properties"]["shapes"]
    assert full["items"] == spatial_field()["items"]
    assert full["maxItems"] == 512
    rows = [
        observation(),
        observation(slot="near", visibility="occluded"),
        observation(slot="near", frame=0),
        observation(
            kind="box", track_id="person-1", label="player", points=[[0, 0.25], [1, 1]]
        ),
        observation(
            kind="polyline", track_id="line", label="line", points=[[0, 0], [1, 1]]
        ),
        observation(
            kind="polygon",
            track_id="court",
            label="court",
            points=[[0, 0], [1, 0], [1, 1]],
        ),
    ]
    post(
        client,
        "results",
        **(base | {"definition_id": result_def["id"]}),
        answer={"shapes": rows},
    )
    restarted = TestClient(create_app(tmp_path))
    params = {"dataset_id": dataset["id"], "include_clock": "true"}
    manifest = restarted.get("/api/export", params=params).raise_for_status().json()
    assert manifest["assets"][0]["frame_times_s"][1] == pytest.approx(0.54)
    assert manifest["results"][0]["answer"]["shapes"] == rows
    jsonl = (
        restarted.get("/api/export", params=params | {"format": "jsonl"})
        .raise_for_status()
        .text
    )
    assert json.loads(jsonl)["results"][0]["answer"]["shapes"] == rows
    flat = (
        restarted.get("/api/export", params=params | {"format": "csv"})
        .raise_for_status()
        .text
    )
    assert json.loads(next(csv.DictReader(io.StringIO(flat)))["answer.shapes"]) == rows


def test_spatial_invalid_records_are_atomic(setup_store):
    client, _, dataset, base, _ = setup_store
    schema = definition(client, dataset, spatial_field(max_items=2))
    point = observation()
    invalid = [
        [point, point],
        [point] * 3,
        [observation(slot="missing")],
        [observation(frame=0)],
        [observation(frame=3)],
        [observation(frame=True)],
        [observation(frame=1.0)],
        [observation(label=" ")],
        [observation(track_id="")],
        [observation(visibility="auto")],
        [observation(points=[[-0.001, 0]])],
        [observation(points=[[1.01, 1]])],
        [observation(points=[[True, 1]])],
        [observation(points=[[1, 1, 1]])],
        [observation(kind="point", points=[[0, 0], [1, 1]])],
        [observation(kind="box", points=[[0, 0], [0, 1]])],
        [observation(kind="box", points=[[1, 1], [0, 0]])],
        [observation(kind="polyline", points=[[0, 0], [0, 0]])],
        [observation(kind="polyline", points=[[0, 0], [1, 1]] * 65)],
        [observation(kind="polygon", points=[[0, 0], [0.5, 0.5], [1, 1]])],
        [observation(kind="polygon", points=[[0, 0], [1, 1], [0, 0]])],
    ]
    for rows in invalid:
        response = client.post(
            "/api/results",
            json={**base, "definition_id": schema["id"], "answer": {"shapes": rows}},
        )
        assert response.status_code == 422, rows
    assert not client.get("/api/workspace").json()["results"]


def test_spatial_runner_requires_evidence(setup_store):
    client, _, dataset, base, ai = setup_store
    zero = definition(client, dataset, spatial_field(min_items=0))
    request = {**base, "annotator_id": ai["id"], "definition_id": zero["id"]}
    assert client.post("/api/run/draft", json=request).raise_for_status().json()[
        "draft"
    ] == {"shapes": []}
    positive = post(
        client,
        "definitions",
        name="One required",
        version="1",
        dataset_id=dataset["id"],
        guidelines="One or more observations.",
        schema={
            "type": "object",
            "properties": {"s": spatial_field(min_items=1)},
            "required": ["s"],
        },
    )
    blocked = client.post(
        "/api/run/draft", json=request | {"definition_id": positive["id"]}
    )
    assert blocked.status_code == 422


def test_spatial_schema_rejects_noncanonical_items_and_unbounded_counts(setup_store):
    client, _, dataset, *_ = setup_store
    for field in (
        spatial_field(max_items=513),
        spatial_field() | {"items": {"type": "array"}},
    ):
        res = client.post(
            "/api/definitions",
            json={
                "name": "bad",
                "version": "1",
                "guidelines": "bad",
                "dataset_id": dataset["id"],
                "schema": {"type": "object", "properties": {"s": field}},
            },
        )
        assert res.status_code == 422
