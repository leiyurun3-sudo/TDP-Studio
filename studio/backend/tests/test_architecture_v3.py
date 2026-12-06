import csv
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from fastapi.testclient import TestClient

from studio.backend.main import create_app
from studio.backend.tests.test_studio_backend import post
from studio.backend.tests.test_studio_backend import setup_store as setup_store  # noqa: PLC0414
from studio.backend.tests.test_studio_backend import video_bytes as video_bytes  # noqa: PLC0414
from studio.backend.tests.test_upgrade import encoded


def test_default_full_asset_view_without_clipping(tmp_path, video_bytes):
    client = TestClient(create_app(tmp_path))
    asset = client.post("/api/assets", files={"file": ("raw.mp4", video_bytes)}).json()
    view1 = post(client, f"assets/{asset['id']}/default-view")
    view2 = post(client, f"assets/{asset['id']}/default-view")
    assert view1 == view2
    assert view1["view_kind"] == "full"
    assert view1["start_frame"] == 0
    assert view1["end_frame"] == asset["frame_count"] - 1

    ds = post(client, "datasets", name="WholeVideoSet")
    sample = post(
        client,
        "samples",
        name="FullRawSample",
        dataset_id=ds["id"],
        channels=[{"slot": "cam_full", "clip_id": view1["id"], "offset_s": 0}],
    )
    assert sample["channels"][0]["clip_id"] == view1["id"]


def test_static_dataset_mn_sample_and_global_definition_sharing(setup_store):
    client, _asset, ds_a, base, _ai = setup_store
    sample_id = base["sample_id"]
    human_id = base["annotator_id"]

    # Static frozen dataset B derived from A, enrolling existing global sample_id.
    ds_b = post(
        client,
        "datasets",
        name="Frozen Eval Set",
        description="Static evaluation subset",
        source_dataset_id=ds_a["id"],
        sample_ids=[sample_id],
        frozen=True,
    )
    assert ds_b["frozen"] is True
    assert ds_b["sample_ids"] == [sample_id]

    # Cannot add new samples directly into a frozen static dataset.
    clip_id = client.get("/api/workspace").json()["clips"][0]["id"]
    assert (
        client.post(
            "/api/samples",
            json={
                "name": "Illegal",
                "dataset_id": ds_b["id"],
                "channels": [{"slot": "v1", "clip_id": clip_id}],
            },
        ).status_code
        == 409
    )

    # Global cross-dataset definition (dataset_id=None) with 4-part contract.
    global_def = post(
        client,
        "definitions",
        dataset_id=None,
        name="GlobalAction",
        version="1",
        input_contract="位置 1 (west) 为主视角，位置 2 (near) 为辅助视角。",
        guidelines="按主视角判定动作类别。",
        answer_contract="类别描述整条样本，不绑定单一机位。",
        schema={
            "type": "object",
            "required": ["action"],
            "additionalProperties": False,
            "properties": {
                "action": {"title": "动作", "type": "string", "enum": ["正手", "反手"]}
            },
        },
    )
    assert global_def["dataset_id"] is None

    # Submit ONE result on (sample_id, global_def) — shared automatically by Dataset A and Dataset B.
    res = post(
        client,
        "results",
        sample_id=sample_id,
        definition_id=global_def["id"],
        annotator_id=human_id,
        answer={"action": "正手"},
    )
    exp_a = client.get(
        "/api/export",
        params={"dataset_id": ds_a["id"], "definition_id": global_def["id"]},
    ).json()
    exp_b = client.get(
        "/api/export",
        params={"dataset_id": ds_b["id"], "definition_id": global_def["id"]},
    ).json()
    assert exp_a["results"] == [res]
    assert exp_b["results"] == [res]
    assert exp_b["samples"][0]["id"] == sample_id

    # Deleting sample while referenced in static dataset B must return 409.
    assert client.delete(f"/api/samples/{sample_id}").status_code == 409


def test_dispositions_skip_and_append_only_void(setup_store):
    client, _asset, ds, base, _ai = setup_store
    human_b = post(client, "annotators", name="Reviewer B", type="human")

    # Reviewer A submits completed result.
    valid = post(
        client,
        "results",
        **base,
        answer={"event": {"slot": "west", "frame": 1}, "label": "P"},
    )
    # Skipping requires a non-empty reason and empty answer.
    assert (
        client.post(
            "/api/results",
            json={
                **base,
                "annotator_id": human_b["id"],
                "status": "skipped",
                "reason": "",
            },
        ).status_code
        == 422
    )
    skipped = post(
        client,
        "results",
        **{**base, "annotator_id": human_b["id"]},
        status="skipped",
        reason="画面遮挡，无法判读",
    )
    assert skipped["status"] == "skipped" and skipped["answer"] == {}

    # Reviewer B skipping does NOT erase Reviewer A's valid completed result.
    exp_default = client.get("/api/export", params={"dataset_id": ds["id"]}).json()
    assert [r["id"] for r in exp_default["results"]] == [valid["id"]]

    exp_with_skipped = client.get(
        "/api/export", params={"dataset_id": ds["id"], "include_skipped": "true"}
    ).json()
    assert {r["id"] for r in exp_with_skipped["results"]} == {
        valid["id"],
        skipped["id"],
    }

    # Append-only voiding of valid result leaves immutable audit trail.
    void_rec = post(
        client,
        f"results/{valid['id']}/void",
        annotator_id=base["annotator_id"],
        reason="帧号选错，已作废准备重标",
    )
    assert void_rec["status"] == "voided"
    assert void_rec["target_result_id"] == valid["id"]

    # Double-voiding returns 409; hard-deleting voided target returns 409.
    assert (
        client.post(
            f"/api/results/{valid['id']}/void",
            json={"annotator_id": base["annotator_id"], "reason": "重复作废"},
        ).status_code
        == 409
    )
    assert client.delete(f"/api/results/{valid['id']}").status_code == 409
    assert client.delete(f"/api/results/{void_rec['id']}").status_code == 409

    # Default export excludes both the voided target and the void record.
    exp_after_void = client.get("/api/export", params={"dataset_id": ds["id"]}).json()
    assert exp_after_void["results"] == []

    # Audit export with include_voided=true & include_skipped=true sees full trail.
    exp_audit = client.get(
        "/api/export",
        params={
            "dataset_id": ds["id"],
            "include_voided": "true",
            "include_skipped": "true",
        },
    ).json()
    assert len(exp_audit["results"]) == 3
    delivery = post(
        client, "deliveries", name="Audit", dataset_id=ds["id"], include_voided=True
    )
    replay = client.get(f"/api/deliveries/{delivery['id']}/export").json()
    assert replay["voided_since_delivery"] == {}

    # Stats exclude voided target from active completed counts.
    st = client.get("/api/stats", params={"dataset_id": ds["id"]}).json()
    assert st["results"] == 0
    assert st["disposition_counts"]["voided_targets"] == 1
    assert st["disposition_counts"]["skipped"] == 1


def test_cross_field_constraints_and_event_group_widget(tmp_path, video_bytes):
    client = TestClient(create_app(tmp_path))
    asset = client.post("/api/assets", files={"file": ("seq.mp4", video_bytes)}).json()
    full_view = post(client, f"assets/{asset['id']}/default-view")
    ds = post(client, "datasets", name="LongSeq")
    sample = post(
        client,
        "samples",
        name="FullSeq",
        dataset_id=ds["id"],
        channels=[{"slot": "main", "clip_id": full_view["id"]}],
    )
    human = post(client, "annotators", name="Human", type="human")
    ai = post(client, "annotators", name="AI", type="ai")

    def kf(title):
        return {
            "title": title,
            "type": "object",
            "x-widget": "keyframe_timestamp",
            "required": ["slot", "frame"],
            "additionalProperties": False,
            "properties": {
                "slot": {"type": "string"},
                "frame": {"type": "integer", "minimum": 0},
            },
        }

    definition = post(
        client,
        "definitions",
        dataset_id=ds["id"],
        name="MultiAction",
        version="1",
        guidelines="标注单次关键帧序列与整段多动作分组。",
        constraints=[
            {"kind": "strictly_increasing", "fields": ["f1", "f2", "f3"]},
            {
                "kind": "strictly_increasing",
                "fields": ["start", "end"],
                "scope": "events",
            },
        ],
        schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["f1", "f2", "f3", "events"],
            "properties": {
                "f1": kf("阶段一"),
                "f2": kf("阶段二"),
                "f3": kf("阶段三"),
                "events": {
                    "title": "动作组列表",
                    "type": "array",
                    "x-widget": "event_group",
                    "minItems": 1,
                    "maxItems": 20,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["kind", "start", "end"],
                        "properties": {
                            "kind": {
                                "title": "类型",
                                "type": "string",
                                "enum": ["A", "B"],
                            },
                            "start": kf("起帧"),
                            "end": kf("止帧"),
                        },
                    },
                },
            },
        },
    )

    base = {
        "sample_id": sample["id"],
        "definition_id": definition["id"],
        "annotator_id": human["id"],
    }
    # Violating top-level strictly_increasing (f2 == f1) -> 422
    bad_top = {
        "f1": {"slot": "main", "frame": 1},
        "f2": {"slot": "main", "frame": 1},
        "f3": {"slot": "main", "frame": 3},
        "events": [
            {
                "kind": "A",
                "start": {"slot": "main", "frame": 0},
                "end": {"slot": "main", "frame": 2},
            }
        ],
    }
    resp_bad_top = client.post("/api/results", json={**base, "answer": bad_top})
    assert resp_bad_top.status_code == 422
    assert "严格小于" in resp_bad_top.json()["detail"]

    # Violating scoped event_group strictly_increasing -> 422
    bad_group = {
        "f1": {"slot": "main", "frame": 0},
        "f2": {"slot": "main", "frame": 2},
        "f3": {"slot": "main", "frame": 4},
        "events": [
            {
                "kind": "A",
                "start": {"slot": "main", "frame": 3},
                "end": {"slot": "main", "frame": 1},
            }
        ],
    }
    resp_bad_group = client.post("/api/results", json={**base, "answer": bad_group})
    assert resp_bad_group.status_code == 422
    assert "动作组列表" in resp_bad_group.json()["detail"]

    # Valid ordered answer with 2 grouped actions -> 201
    good = {
        "f1": {"slot": "main", "frame": 0},
        "f2": {"slot": "main", "frame": 2},
        "f3": {"slot": "main", "frame": 4},
        "events": [
            {
                "kind": "A",
                "start": {"slot": "main", "frame": 0},
                "end": {"slot": "main", "frame": 1},
            },
            {
                "kind": "B",
                "start": {"slot": "main", "frame": 2},
                "end": {"slot": "main", "frame": 4},
            },
        ],
    }
    saved = post(client, "results", **base, answer=good)
    assert len(saved["answer"]["events"]) == 2

    # Mock runner respects both top-level and scoped constraints automatically!
    ai_res = post(
        client,
        "run",
        sample_id=sample["id"],
        definition_id=definition["id"],
        annotator_id=ai["id"],
        runner="mock",
    )
    assert (
        ai_res["answer"]["f1"]["frame"]
        < ai_res["answer"]["f2"]["frame"]
        < ai_res["answer"]["f3"]["frame"]
    )
    assert (
        ai_res["answer"]["events"][0]["start"]["frame"]
        < ai_res["answer"]["events"][0]["end"]["frame"]
    )


def test_execution_handoff_reference_annotations_and_preannotation_draft(setup_store):
    client, _asset, ds, base, ai = setup_store
    # Human creates a stage annotation under Def 1.
    stage_res = post(
        client,
        "results",
        **base,
        answer={"event": {"slot": "west", "frame": 2}, "label": "Q"},
    )
    # Create a second definition (e.g., quality judgment consuming stage annotations).
    judge_def = post(
        client,
        "definitions",
        dataset_id=ds["id"],
        name="QualityJudge",
        version="1",
        guidelines="结合已有关键帧判断质量等级。",
        schema={
            "type": "object",
            "required": ["grade"],
            "additionalProperties": False,
            "properties": {
                "grade": {"title": "质量", "type": "string", "enum": ["优", "良", "差"]}
            },
        },
    )

    # Read-only handoff bundle exposes views, assets with clock, and selected reference results.
    handoff = client.get(
        f"/api/samples/{base['sample_id']}/handoff",
        params={"reference_result_ids": stage_res["id"], "include_clock": "true"},
    ).json()
    assert len(handoff["reference_results"]) == 1
    assert handoff["reference_results"][0]["result"]["id"] == stage_res["id"]
    assert "frame_times_s" in handoff["assets"][0]

    # Local webhook receives reference_results and returns answer.
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append(payload)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"answer": {"grade": "优"}}).encode())

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/judge"
        assert (
            client.put("/api/runners/http_webhook", json={"url": url}).status_code
            == 200
        )

        # 1) Pre-annotation Draft: returns draft without persisting any result!
        draft_resp = client.post(
            "/api/run/draft",
            json={
                "sample_id": base["sample_id"],
                "definition_id": judge_def["id"],
                "runner": "http_webhook",
                "reference_result_ids": [stage_res["id"]],
            },
        )
        assert draft_resp.status_code == 200, draft_resp.text
        assert draft_resp.json()["draft"] == {"grade": "优"}
        assert received[-1]["reference_results"][0]["result"]["id"] == stage_res["id"]
        assert len(client.get("/api/workspace").json()["results"]) == 1  # untouched!

        # 2) Formal AI Run with reference_result_ids records provenance.
        ai_res = post(
            client,
            "run",
            sample_id=base["sample_id"],
            definition_id=judge_def["id"],
            annotator_id=ai["id"],
            runner="http_webhook",
            reference_result_ids=[stage_res["id"]],
        )
        assert ai_res["reference_result_ids"] == [stage_res["id"]]

        # 3) Voiding stage_res prevents passing it as reference_result_ids.
        post(
            client,
            f"results/{stage_res['id']}/void",
            annotator_id=base["annotator_id"],
            reason="参考标注作废",
        )
        assert (
            client.post(
                "/api/run/draft",
                json={
                    "sample_id": base["sample_id"],
                    "definition_id": judge_def["id"],
                    "runner": "mock",
                    "reference_result_ids": [stage_res["id"]],
                },
            ).status_code
            == 422
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_delivery_manifest_selection_policy_and_leak_free_split_groups(setup_store):
    client, asset1, ds, base, _ai = setup_store
    # Create a second sample from the SAME asset1, plus a third sample from a DISTINCT asset2.
    clips = client.get("/api/workspace").json()["clips"]
    sample2 = post(
        client,
        "samples",
        name="SameSourceClip",
        dataset_id=ds["id"],
        channels=[{"slot": "west", "clip_id": clips[0]["id"]}],
    )
    video2 = encoded("mp4", cover=False, start=0)
    asset2 = client.post("/api/assets", files={"file": ("other.mp4", video2)}).json()
    view2 = post(client, f"assets/{asset2['id']}/default-view")
    sample3 = post(
        client,
        "samples",
        name="DistinctSource",
        dataset_id=ds["id"],
        channels=[{"slot": "west", "clip_id": view2["id"]}],
    )

    # Submit two results on sample 1 -> latest_per_sample must pick only the second one.
    post(
        client,
        "results",
        **base,
        answer={"event": {"slot": "west", "frame": 1}, "label": "P"},
    )
    r2 = post(
        client,
        "results",
        **base,
        answer={"event": {"slot": "west", "frame": 2}, "label": "Q"},
    )
    r3 = post(
        client,
        "results",
        sample_id=sample2["id"],
        definition_id=base["definition_id"],
        annotator_id=base["annotator_id"],
        answer={"event": {"slot": "west", "frame": 2}, "label": "P"},
    )
    r4 = post(
        client,
        "results",
        sample_id=sample3["id"],
        definition_id=base["definition_id"],
        annotator_id=base["annotator_id"],
        answer={"event": {"slot": "west", "frame": 3}, "label": "Q"},
    )

    exp = client.get(
        "/api/export",
        params={
            "dataset_id": ds["id"],
            "selection": "latest_per_sample",
            "split_group_by": "source_asset",
        },
    ).json()
    assert [r["id"] for r in exp["results"]] == [r2["id"], r3["id"], r4["id"]]
    # Sample 1 & Sample 2 share asset1 -> same leak-free split group; Sample 3 -> different group!
    groups = exp["split_groups"]
    assert groups[base["sample_id"]] == groups[sample2["id"]]
    assert groups[base["sample_id"]] != groups[sample3["id"]]

    # Verify CSV includes source_asset_group and result_status.
    csv_text = client.get(
        "/api/export",
        params={
            "dataset_id": ds["id"],
            "format": "csv",
            "selection": "latest_per_sample",
            "split_group_by": "source_asset",
        },
    ).text
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 3
    assert rows[0]["source_asset_group"] == rows[1]["source_asset_group"]
    assert rows[0]["source_asset_group"] != rows[2]["source_asset_group"]
    assert rows[0]["result_status"] == "completed"

    # Record frozen Delivery Manifest.
    delivery = post(
        client,
        "deliveries",
        name="Train Baseline v1",
        note="第一次训练基线交付",
        dataset_id=ds["id"],
        selection="latest_per_sample",
        split_group_by="source_asset",
    )
    assert delivery["result_ids"] == [r2["id"], r3["id"], r4["id"]]
    assert asset1["sha256"] in delivery["asset_sha256s"]
    assert asset2["sha256"] in delivery["asset_sha256s"]

    # Later add a newer result AND void r2!
    post(
        client,
        "results",
        **base,
        answer={"event": {"slot": "west", "frame": 1}, "label": "P"},
    )
    void_r2 = post(
        client,
        f"results/{r2['id']}/void",
        annotator_id=base["annotator_id"],
        reason="交付后发现帧漂移",
    )

    # Replaying the Delivery Manifest still yields the EXACT original frozen result_ids
    # AND reports voided_since_delivery warning!
    replayed = client.get(f"/api/deliveries/{delivery['id']}/export").json()
    assert [r["id"] for r in replayed["results"]] == [r2["id"], r3["id"], r4["id"]]
    assert r2["id"] in replayed["voided_since_delivery"]
    assert (
        replayed["voided_since_delivery"][r2["id"]][0]["void_result_id"]
        == void_r2["id"]
    )
    # Delivered results cannot be hard-deleted while referenced by delivery manifest.
    assert client.delete(f"/api/results/{r3['id']}").status_code == 409
    url = f"/api/deliveries/{delivery['id']}/export"
    first = json.loads(client.get(url, params={"format": "jsonl"}).text.splitlines()[0])
    assert first["voided_since_delivery"] == replayed["voided_since_delivery"]
    rows = csv.DictReader(io.StringIO(client.get(url, params={"format": "csv"}).text))
    warning = json.loads(next(rows)["voided_since_delivery"])[0]
    assert warning["void_result_id"] == void_r2["id"]


def test_delivery_preserves_unanswered_channels_and_names(setup_store):
    client, _, ds, base, _ = setup_store
    delivery = post(client, "deliveries", name="Unanswered", dataset_id=ds["id"])
    url = f"/api/deliveries/{delivery['id']}/export"
    before = client.get(url).json()
    channels = [{**before["samples"][0]["channels"][0], "slot": "renamed"}]
    path = f"/api/samples/{base['sample_id']}"
    assert client.patch(path, json={"channels": channels}).status_code == 409
    for collection in ("samples", "clips", "assets", "definitions", "datasets"):
        records = [ds] if collection == "datasets" else before[collection]
        for record in records:
            path = f"/api/{collection}/{record['id']}"
            assert client.patch(path, json={"name": "renamed"}).status_code == 200
    assert client.get(url).json() == before


def test_empty_delivery_keeps_filter_reference(setup_store):
    client, _, ds, base, _ = setup_store
    post(
        client,
        "deliveries",
        name="Filtered",
        dataset_id=ds["id"],
        annotator_id=base["annotator_id"],
    )
    assert client.delete(f"/api/annotators/{base['annotator_id']}").status_code == 409


def test_event_group_default_limits(setup_store):
    client, _, _, base, _ = setup_store
    group = {
        "type": "array",
        "x-widget": "event_group",
        "items": {"type": "object", "properties": {"label": {"type": "string"}}},
    }
    definition = post(
        client,
        "definitions",
        name="Group",
        version="1",
        guidelines="List",
        schema={"type": "object", "properties": {"events": group}},
    )
    for events in ([{"unknown": True}], [{}] * 201):
        body = {**base, "definition_id": definition["id"], "answer": {"events": events}}
        assert client.post("/api/results", json=body).status_code == 422
