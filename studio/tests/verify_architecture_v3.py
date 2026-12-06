"""End-to-end real-browser verification & high-DPI screenshot capture for TDP Studio v3 architecture.

Exercises:
- Default full-asset view (no mandatory clipping) + real 1080p60 dual-cam footage
- 4-part AnnotationDefinition (input_contract, guidelines, answer_contract, constraints) + event_group + global scope
- Static frozen dataset derivation (source_dataset_id, M:N shared global samples)
- Pre-annotation Draft (POST /api/run/draft) + Reference Annotations input (reference_result_ids)
- Skip & Append-only Void dispositions (immutable audit trail)
- Export selection policy, source-asset leak-free split groups, Delivery Manifest freeze & post-void replay warning
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright
from verify_browser import ROOT, read_json, server


def wait_videos_ready(page):
    page.wait_for_function(
        """() => {
          const vs = Array.from(document.querySelectorAll('video'));
          return vs.length > 0 && vs.every(v => !v.seeking && v.readyState >= 2);
        }"""
    )


def run_showcase(page, base: str, out: Path, cam0: Path, cam1: Path):
    shots = out / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)

    # 1. Seed synthetic precision demo + upload real 1080p60 dual-camera tennis footage via public API.
    with httpx.Client(base_url=base + "/api/", trust_env=False, timeout=120) as client:
        with cam0.open("rb") as f0:
            a0 = (
                client.post("assets", files={"file": (cam0.name, f0)})
                .raise_for_status()
                .json()
            )
        with cam1.open("rb") as f1:
            a1 = (
                client.post("assets", files={"file": (cam1.name, f1)})
                .raise_for_status()
                .json()
            )

        # Default full-video views (no manual clipping needed) + one clip view for contrast.
        v0 = client.post(f"assets/{a0['id']}/default-view").raise_for_status().json()
        v1 = client.post(f"assets/{a1['id']}/default-view").raise_for_status().json()
        assert v0["view_kind"] == "full" and v1["view_kind"] == "full"
        c0 = (
            client.post(
                "clips",
                json={
                    "name": "cam0 · 回合切片 01",
                    "asset_id": a0["id"],
                    "start_frame": 0,
                    "end_frame": 599,
                    "view_kind": "clip",
                },
            )
            .raise_for_status()
            .json()
        )
        c1 = (
            client.post(
                "clips",
                json={
                    "name": "cam1 · 回合切片 01",
                    "asset_id": a1["id"],
                    "start_frame": 24,
                    "end_frame": 623,
                    "view_kind": "clip",
                },
            )
            .raise_for_status()
            .json()
        )

        # Create real-video primary dataset and two real samples (one full-video, one aligned clip-pair).
        ds_real = (
            client.post(
                "datasets",
                json={
                    "name": "实拍双机位研发集",
                    "description": "1080p 59.94fps 双机位实拍，覆盖整段默认视图与事件对齐切片。",
                },
            )
            .raise_for_status()
            .json()
        )
        # cam1 slice starts at frame 24; cam0 offset +0.4004 s aligns frame 100 across both cameras.
        clock0 = (
            client.get(f"assets/{a0['id']}/clock")
            .raise_for_status()
            .json()["frame_times_s"]
        )
        clock1 = (
            client.get(f"assets/{a1['id']}/clock")
            .raise_for_status()
            .json()["frame_times_s"]
        )
        d0 = clock0[100] - clock0[0]
        d1 = clock1[100] - clock1[24]
        offset0 = round(d0 - min(d0, d1), 12)
        offset1 = round(d1 - min(d0, d1), 12)

        sample_real = (
            client.post(
                "samples",
                json={
                    "name": "实拍双机位 · 第 01 组",
                    "dataset_id": ds_real["id"],
                    "channels": [
                        {
                            "slot": "cam_front",
                            "clip_id": c0["id"],
                            "offset_s": offset0,
                            "anchor_frame": 100,
                        },
                        {
                            "slot": "cam_side",
                            "clip_id": c1["id"],
                            "offset_s": offset1,
                            "anchor_frame": 100,
                        },
                    ],
                },
            )
            .raise_for_status()
            .json()
        )
        sample_full = (
            client.post(
                "samples",
                json={
                    "name": "实拍整段默认视图 · 02",
                    "dataset_id": ds_real["id"],
                    "channels": [
                        {"slot": "cam_front", "clip_id": v0["id"], "offset_s": 0},
                        {"slot": "cam_side", "clip_id": v1["id"], "offset_s": 0},
                    ],
                },
            )
            .raise_for_status()
            .json()
        )

        # Annotators (two humans + one AI for skip isolation & human-AI diff).
        ws0 = client.get("workspace").raise_for_status().json()
        human1 = next(a for a in ws0["annotators"] if a["type"] == "human")
        ai1 = next(a for a in ws0["annotators"] if a["type"] == "ai")
        human2 = (
            client.post("annotators", json={"name": "演示复核员", "type": "human"})
            .raise_for_status()
            .json()
        )

        # Create a global cross-dataset 4-part definition with constraints + temporal_segment.
        def kf(title):
            return {
                "title": title,
                "type": "object",
                "x-widget": "keyframe_timestamp",
                "required": ["slot", "frame"],
                "additionalProperties": False,
                "properties": {
                    "slot": {"type": "string", "enum": ["cam_front", "cam_side"]},
                    "frame": {"type": "integer", "minimum": 0},
                },
            }

        def_global = (
            client.post(
                "definitions",
                json={
                    "dataset_id": None,
                    "name": "动作阶段与质量判定",
                    "version": "1",
                    "input_contract": "输入 #1 (cam_front) 为正面主视角，输入 #2 (cam_side) 为侧面参考视角。",
                    "guidelines": "结合双机位画面定位引拍、触球、随挥三个关键帧，划定有效动作区间，并给出动作类别与规范评分。",
                    "answer_contract": "帧号以原视频 0 基帧号为准；引拍 < 触球 < 随挥须严格递增且位于同一参考通道。",
                    "constraints": [
                        {
                            "kind": "strictly_increasing",
                            "fields": ["prep_frame", "impact_frame", "follow_frame"],
                        }
                    ],
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": [
                            "action_type",
                            "prep_frame",
                            "impact_frame",
                            "follow_frame",
                            "action_span",
                        ],
                        "properties": {
                            "action_type": {
                                "title": "动作类别",
                                "type": "string",
                                "enum": ["正手抽球", "反手抽球", "发球", "截击"],
                            },
                            "prep_frame": kf("引拍顶点"),
                            "impact_frame": kf("触球瞬间"),
                            "follow_frame": kf("随挥结束"),
                            "action_span": {
                                "title": "完整动作区间",
                                "type": "object",
                                "x-widget": "temporal_segment",
                                "required": ["slot", "start_frame", "end_frame"],
                                "additionalProperties": False,
                                "properties": {
                                    "slot": {
                                        "type": "string",
                                        "enum": ["cam_front", "cam_side"],
                                    },
                                    "start_frame": {"type": "integer", "minimum": 0},
                                    "end_frame": {"type": "integer", "minimum": 0},
                                },
                            },
                            "quality_score": {
                                "title": "规范评分",
                                "type": "number",
                                "minimum": 1,
                                "maximum": 10,
                            },
                        },
                    },
                },
            )
            .raise_for_status()
            .json()
        )

        # Create a full-video multi-action event_group definition.
        def_group = (
            client.post(
                "definitions",
                json={
                    "dataset_id": None,
                    "name": "长视频多事件成组标注",
                    "version": "1",
                    "input_contract": "整段默认视图直接作为输入，无需预先剪辑切片。",
                    "guidelines": "在整段视频中逐次添加事件组，每组记录类别与起止关键帧，确保同一次动作的帧号成组绑定。",
                    "answer_contract": "每个事件组内起帧须严格小于止帧，导出时保持结构化成组关系。",
                    "constraints": [
                        {
                            "kind": "strictly_increasing",
                            "fields": ["start_kf", "end_kf"],
                            "scope": "events",
                        }
                    ],
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["events"],
                        "properties": {
                            "events": {
                                "title": "动作事件组",
                                "type": "array",
                                "x-widget": "event_group",
                                "minItems": 1,
                                "maxItems": 50,
                                "items": {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "required": ["category", "start_kf", "end_kf"],
                                    "properties": {
                                        "category": {
                                            "title": "事件类型",
                                            "type": "string",
                                            "enum": ["正手回合", "反手回合", "发球"],
                                        },
                                        "start_kf": kf("开始帧"),
                                        "end_kf": kf("结束帧"),
                                    },
                                },
                            }
                        },
                    },
                },
            )
            .raise_for_status()
            .json()
        )

        # Submit realistic human result, AI result, and a second sample result for rich stats & diff.
        r_human = (
            client.post(
                "results",
                json={
                    "sample_id": sample_real["id"],
                    "definition_id": def_global["id"],
                    "annotator_id": human1["id"],
                    "answer": {
                        "action_type": "正手抽球",
                        "prep_frame": {"slot": "cam_front", "frame": 160},
                        "impact_frame": {"slot": "cam_front", "frame": 221},
                        "follow_frame": {"slot": "cam_front", "frame": 285},
                        "action_span": {
                            "slot": "cam_front",
                            "start_frame": 145,
                            "end_frame": 300,
                        },
                        "quality_score": 8.5,
                    },
                },
            )
            .raise_for_status()
            .json()
        )
        # Formal AI result referencing human result or independent prediction.
        r_ai = (
            client.post(
                "run",
                json={
                    "sample_id": sample_real["id"],
                    "definition_id": def_global["id"],
                    "annotator_id": ai1["id"],
                    "runner": "mock",
                },
            )
            .raise_for_status()
            .json()
        )
        # Also submit a human result on sample_real under def_group so event_group shows real populated cards.
        client.post(
            "results",
            json={
                "sample_id": sample_full["id"],
                "definition_id": def_group["id"],
                "annotator_id": human1["id"],
                "answer": {
                    "events": [
                        {
                            "category": "正手回合",
                            "start_kf": {"slot": "cam_front", "frame": 120},
                            "end_kf": {"slot": "cam_front", "frame": 260},
                        },
                        {
                            "category": "反手回合",
                            "start_kf": {"slot": "cam_front", "frame": 410},
                            "end_kf": {"slot": "cam_front", "frame": 540},
                        },
                    ]
                },
            },
        ).raise_for_status()
        # Submit an older human result on sample_full to be voided later in UI + a skip record from human2.
        r_to_void = (
            client.post(
                "results",
                json={
                    "sample_id": sample_real["id"],
                    "definition_id": def_global["id"],
                    "annotator_id": human2["id"],
                    "answer": {
                        "action_type": "反手抽球",
                        "prep_frame": {"slot": "cam_front", "frame": 170},
                        "impact_frame": {"slot": "cam_front", "frame": 230},
                        "follow_frame": {"slot": "cam_front", "frame": 290},
                        "action_span": {
                            "slot": "cam_front",
                            "start_frame": 150,
                            "end_frame": 295,
                        },
                        "quality_score": 7.0,
                    },
                },
            )
            .raise_for_status()
            .json()
        )

    # 2. Browser walkthrough & high-DPI screenshots!
    t_impact = clock0[221] - (clock0[0] + offset0)
    page.goto(
        f"{base}/?sample={sample_real['id']}&definition={def_global['id']}&t={t_impact:.6f}"
    )
    wait_videos_ready(page)
    expect(page.get_by_text("题目契约")).to_be_visible()
    expect(page.get_by_text("答案契约")).to_be_visible()
    page.screenshot(path=shots / "01_workbench_real_dual_focus.png")

    # Test Pre-annotation Draft (POST /api/run/draft) + Reference Annotations picker!
    page.locator(".wb-ref-picker summary").click()
    page.locator(".wb-ref-list input[type='checkbox']").first.check()
    with page.expect_response(lambda r: r.url.endswith("/api/run/draft") and r.ok):
        page.get_by_test_id("run-draft").click()
    expect(page.locator(".wb-draft-banner")).to_be_visible()
    if page.locator(".studio-toast button").count():
        page.locator(".studio-toast button").click()
    page.screenshot(path=shots / "04_workbench_draft_and_refs.png")

    # Test Skip disposition modal & submission (does NOT erase human1's valid result).
    page.get_by_test_id("skip-sample").click()
    page.get_by_role("dialog").locator("textarea").fill(
        "演示跳过处置：局部强反光，供复核确认"
    )
    with page.expect_response(lambda r: r.url.endswith("/api/results") and r.ok):
        page.get_by_role("button", name="确认跳过").click()
    expect(page.get_by_test_id("status-note")).to_contain_text("已记录跳过处置")

    # Switch to Side-by-Side layout + History/Diff tab + Void one record via UI!
    page.get_by_label("画面布局").select_option("pair")
    wait_videos_ready(page)
    page.get_by_test_id("history-tab").click()
    expect(page.get_by_text("答案对比")).to_be_visible()
    # Void the human2 result (r_to_void) using append-only void dialog.
    human2_card = page.locator(".history article").filter(has_text="演示复核员").first
    human2_card.get_by_role("button", name="作废").click()
    page.get_by_role("dialog").locator("textarea").fill("口径更正：按正手标准重新判读")
    with page.expect_response(lambda r: "/void" in r.url and r.ok):
        page.get_by_role("button", name="确认作废").click()
    expect(page.locator(".wb-status.voided").first).to_be_visible()
    expect(page.locator(".wb-status.skipped").first).to_be_visible()
    # Close toast and scroll history top so 答案对比 (Diff) is clearly showcased!
    toast_close = page.locator(".studio-toast button")
    if toast_close.count():
        toast_close.click()
    page.locator(".wb-inspector .wb-scroll").evaluate("el => el.scrollTop = 0")
    page.screenshot(path=shots / "02_workbench_real_pair_compare.png")
    page.locator(".wb-inspector .wb-scroll").evaluate("el => el.scrollTop = 460")
    page.screenshot(path=shots / "02b_workbench_dispositions_audit.png")

    # Switch to Alignment Mode on real dual-cam footage.
    page.get_by_test_id("alignment-mode").click()
    wait_videos_ready(page)
    page.screenshot(path=shots / "03_workbench_event_alignment.png")
    page.get_by_text("标注模式").click()

    # Open Full-Video sample with Event Group (repeating multi-action widget).
    page.get_by_test_id("sample-select").select_option(sample_full["id"])
    page.get_by_test_id("definition-select").select_option(def_group["id"])
    wait_videos_ready(page)
    page.get_by_test_id("history-tab").click()
    page.locator(".history article").first.get_by_role(
        "button", name="载入草稿"
    ).click()
    expect(page.get_by_text("动作事件组 #1")).to_be_visible()
    expect(page.get_by_text("动作事件组 #2")).to_be_visible()
    # Collapse guidelines so the repeating Event Group cards (#1, #2) are prominently displayed!
    page.locator(".wb-guidelines summary").click()
    page.screenshot(path=shots / "05_workbench_event_group.png")

    # Media & Slicer page (showing real thumbnails, default full-video view & clip view).
    page.get_by_test_id("nav-media").click()
    page.locator(".manage-row").filter(has_text="cam0.mp4").click()
    wait_videos_ready(page)
    expect(page.get_by_text("整段直接组装样本")).to_be_visible()
    expect(page.get_by_text("默认整段视图").first).to_be_visible()
    page.screenshot(path=shots / "06_media_slicer_default_view.png")

    # Datasets page: derive a Frozen Static Dataset sharing global samples!
    page.get_by_test_id("nav-datasets").click()
    page.locator(".manage-row").filter(has_text="实拍双机位研发集").click()
    page.get_by_role("button", name="派生静态数据集").click()
    page.get_by_label("数据集名称").fill("实拍评估基准 · 静态 v1")
    with page.expect_response(lambda r: r.url.endswith("/api/datasets") and r.ok):
        page.get_by_role("button", name="创建数据集").click()
    expect(page.get_by_text("静态集合")).to_be_visible()
    expect(page.get_by_text("派生自 实拍双机位研发集")).to_be_visible()
    expect(page.get_by_text("共享于 2 个数据集").first).to_be_visible()
    # Verify frozen dataset disables adding new samples directly.
    expect(page.get_by_role("button", name="组装多机位样本")).to_be_disabled()
    page.screenshot(path=shots / "07_datasets_static_lineage.png")

    # Switch back to mutable dataset -> open Sample Assembly modal to screenshot ordered multi-view + default full view!
    page.locator(".manage-row").filter(has_text="实拍双机位研发集").click()
    page.get_by_role("button", name="组装多机位样本").click()
    page.get_by_role("button", name="添加输入视图").click()
    expect(page.get_by_text("输入 #1 通道槽位")).to_be_visible()
    expect(page.get_by_text("输入 #2 通道槽位")).to_be_visible()
    page.screenshot(path=shots / "08_assembly_ordered_views.png")
    page.keyboard.press("Escape")

    # Open 4-Part Definition Editor (copying def_global to show all fields, contracts & constraints!).
    page.get_by_test_id("definitions-tab").click()
    page.locator(".manage-card").filter(has_text="动作阶段与质量判定").get_by_role(
        "button", name="复制为新版本"
    ).click()
    expect(page.get_by_text("跨字段合法性规则（可选）")).to_be_visible()
    page.screenshot(path=shots / "09_definition_editor_4part.png")
    page.keyboard.press("Escape")

    # Analytics & Evaluation page.
    page.get_by_test_id("nav-stats").click()
    page.get_by_role("heading", name="任务覆盖率与人机对比").wait_for()
    page.get_by_test_id("stats-dataset-filter").select_option(ds_real["id"])
    page.wait_for_timeout(300)
    page.screenshot(path=shots / "10_analytics_report.png")

    # Export View: select policy, source-asset split group, CSV preview, AND record Delivery Manifest!
    page.get_by_test_id("nav-export").click()
    page.get_by_test_id("dataset-select").select_option(ds_real["id"])
    page.get_by_label("结果选取策略").select_option("latest_per_sample")
    page.get_by_label("防泄漏分组").select_option("source_asset")
    page.get_by_test_id("export-format").select_option("csv")
    page.wait_for_selector(".csv-preview table")
    page.screenshot(path=shots / "11_export_policy_csv.png")

    # Save Delivery Manifest via UI.
    page.get_by_test_id("save-delivery").click()
    page.get_by_label("交付清单名称").fill("双机位动作训练基线 · Delivery v1")
    page.get_by_label("交付用途说明（可选）").fill(
        "按源素材防泄漏分组，仅选取每样本最新有效人工与算法结果，供离线评测复现。"
    )
    with page.expect_response(lambda r: r.url.endswith("/api/deliveries") and r.ok):
        page.get_by_role("button", name="固化保存清单").click()

    # Now void r_ai via API so Delivery Manifest shows the real post-delivery audit warning!
    with httpx.Client(base_url=base + "/api/", trust_env=False, timeout=30) as client:
        client.post(
            f"results/{r_ai['id']}/void",
            json={
                "annotator_id": human1["id"],
                "reason": "模拟算法旧权重已下线，标记作废留痕",
            },
        ).raise_for_status()

    page.get_by_label("刷新工作区").click()
    page.wait_for_timeout(400)
    toast_close2 = page.locator(".studio-toast button")
    if toast_close2.count():
        toast_close2.click()
    page.get_by_test_id("deliveries-tab").click()
    expect(page.get_by_test_id("delivery-card")).to_have_count(1)
    expect(page.locator(".delivery-warn")).to_be_visible()
    page.screenshot(path=shots / "12_deliveries_audit_replay.png")

    # Annotators & Runners page.
    page.get_by_test_id("manage-runners").click()
    expect(page.get_by_text("HTTP 算法服务")).to_be_visible()
    page.screenshot(path=shots / "13_runners_annotators.png")

    final_ws = read_json(base + "/api/workspace")
    return {
        "screenshots": sorted(p.name for p in shots.glob("*.png")),
        "counts": {
            "assets": len(final_ws["assets"]),
            "clips": len(final_ws["clips"]),
            "datasets": len(final_ws["datasets"]),
            "samples": len(final_ws["samples"]),
            "definitions": len(final_ws["definitions"]),
            "results": len(final_ws["results"]),
            "deliveries": len(final_ws.get("deliveries", [])),
        },
        "verified_ids": {
            "real_dataset": ds_real["id"],
            "real_sample": sample_real["id"],
            "full_sample": sample_full["id"],
            "global_def": def_global["id"],
            "group_def": def_group["id"],
            "human_result": r_human["id"],
            "voided_before_delivery": r_to_void["id"],
            "voided_after_delivery": r_ai["id"],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--cam0", required=True, type=Path)
    parser.add_argument("--cam1", required=True, type=Path)
    parser.add_argument("--backend-python", default=sys.executable)
    args = parser.parse_args()

    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, TDP_STUDIO_STORE=str(out / "data_store"), PYTHONUTF8="1")
    subprocess.run(
        [args.backend_python, "-m", "studio.backend.seed_mock_data"],
        cwd=ROOT,
        env=env,
        check=True,
    )
    with server(out, args.backend_python, env) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        try:
            page = browser.new_page(
                viewport={"width": 1440, "height": 900},
                device_scale_factor=2,
                accept_downloads=True,
            )
            page.set_default_timeout(12000)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on(
                "console",
                lambda msg: errors.append(msg.text) if msg.type == "error" else None,
            )
            report = run_showcase(page, base, out, args.cam0, args.cam1)
            assert not errors, errors
            report["browser_errors"] = errors
            (out / "v3_report.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        finally:
            browser.close()
    print(out / "v3_report.json")


if __name__ == "__main__":
    main()
