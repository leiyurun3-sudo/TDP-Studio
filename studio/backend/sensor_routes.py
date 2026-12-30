"""Local sensor studio endpoints and the handoff to the native video annotation workspace."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, BackgroundTasks
from fastapi.responses import FileResponse
from filelock import FileLock

from .domain import (
    AnnotationDefinition,
    Annotator,
    Channel,
    Dataset,
    Sample,
    play_ranges,
)
from .sensor_catalog import Catalog, Recipe, SourceInput, input_root
from .sensor_delivery import build_run, sha256
from .spatial import spatial_field

DATASET = "tdp-multimodal-review"
DEFINITION = "tdp-multimodal-review-v1"
AUTHOR = "tdp-multimodal-human"


def checked_run(catalog, run_id):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise KeyError("无此处理批次")
    folder = catalog.work / "runs" / run_id
    if not (folder / "run.json").is_file():
        raise KeyError(run_id)
    return folder


def read_json(path):
    return json.loads(path.read_text(encoding="utf8"))


def create_review(platform, folder):
    report = read_json(folder / "run.json")
    if not report["review_frames"]:
        raise ValueError("此批次没有可送入视频标注的保留帧")
    repo = platform.repo
    stable_id = "sensor-" + report["id"]
    with FileLock(str(folder.parent / (report["id"] + ".lock")), timeout=30):
        with (folder / "review.mp4").open("rb") as f:
            asset = repo.import_video(report["source"]["title"] + ".mp4", f)
        view = platform.ensure_default_view(asset.id)

        def install(ws):
            if not any(d.id == DATASET for d in ws.datasets):
                ws.datasets.append(
                    Dataset(
                        id=DATASET,
                        name="多模态 · 保留样本",
                        description="原始时钟、测量和质量依据可在多模态数据台回查",
                    )
                )
            if not any(d.id == DEFINITION for d in ws.definitions):
                ws.definitions.append(
                    AnnotationDefinition(
                        id=DEFINITION,
                        name="观测复核",
                        version="1",
                        dataset_id=DATASET,
                        guidelines="在原画面标出目标或遮挡，记录选择依据。原始记录见此批次的帧映射。",
                        schema={
                            "type": "object",
                            "properties": {
                                "shapes": spatial_field("空间观测"),
                                "note": {
                                    "type": "string",
                                    "title": "复核记录",
                                    "x-widget": "text",
                                },
                            },
                            "required": ["note"],
                        },
                    )
                )
            if not any(a.id == AUTHOR for a in ws.annotators):
                ws.annotators.append(
                    Annotator(id=AUTHOR, name="数据复核员", type="human")
                )
            old = next((s for s in ws.samples if s.id == stable_id), None)
            if old:
                return old
            sample = Sample(
                id=stable_id,
                name=report["source"]["title"] + " · " + report["id"][:7],
                dataset_id=DATASET,
                channels=[Channel(kind="video", slot="sensor", clip_id=view.id)],
            )
            play_ranges(ws, sample.channels, repo.clock)
            ws.samples.append(sample)
            return sample

        sample = repo.update(install)
    return {
        "sample": sample.id,
        "definition": DEFINITION,
        "dataset": DATASET,
        "author": AUTHOR,
        "url": f"/?page=workbench&sample={sample.id}&definition={DEFINITION}",
    }


def verify_run(folder):
    files = read_json(folder / "checksums.json")
    for rel, expected in files.items():
        f = (folder / rel).resolve()
        if (
            not f.is_relative_to(folder.resolve())
            or not f.is_file()
            or sha256(f) != expected
        ):
            raise ValueError(f"交付校验失败：{rel}")
    return {"verified": True, "files": len(files)}


def aligned_imu(folder):
    """Flat per-retained-frame training table; missing native measurements stay empty."""
    table = folder / "selection.jsonl"
    if not table.is_file():
        return None
    rows = [json.loads(line) for line in table.read_text(encoding="utf8").splitlines()]
    sensors = [
        name for name in ("accel", "gyro") if any(name in r["motion"] for r in rows)
    ]
    if not sensors:
        return None
    fields = [
        "review_frame",
        "source_frame",
        "observation_id",
        "clock_domain",
        "time_ns",
    ]
    fields += [
        f"{name}_{field}"
        for name in sensors
        for field in (
            "file",
            "line",
            "source_time_ns",
            "aligned_delta_ns",
            "x",
            "y",
            "z",
            "unit",
        )
    ]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        if not row["kept"]:
            continue
        record = {
            key: row[key]
            for key in ("review_frame", "source_frame", "observation_id", "time_ns")
        }
        record["clock_domain"] = row["clock"]
        for name in sensors:
            sample = row["motion"].get(name)
            if sample:
                attrs = dict(
                    file=sample["file"],
                    line=sample["line"],
                    source_time_ns=sample["timestamp_ns"],
                    aligned_delta_ns=sample["delta_ns"],
                    unit=sample["unit"],
                    **dict(zip(("x", "y", "z"), sample["values"])),
                )
                record.update({f"{name}_{key}": value for key, value in attrs.items()})
        writer.writerow(record)
    return output.getvalue().encode("utf8")


def sensor_router(platform):
    router = APIRouter(prefix="/api/sensors", tags=["多模态数据台"])
    catalog = Catalog(input_root(), platform.repo.root / "multimodal")

    @router.get("/sources")
    def list_sources():
        return {"sources": catalog.list()}

    @router.post("/sources", status_code=201)
    def register_source(source: SourceInput):
        return catalog.add(source)

    @router.get("/runs")
    def list_runs():
        runs = catalog.work / "runs"
        items = [
            read_json(p)
            for p in runs.glob("*/run.json")
            if re.fullmatch("[0-9a-f]{32}", p.parent.name)
        ]
        return sorted(items, key=lambda item: item["created"], reverse=True)

    @router.post("/runs", status_code=201)
    def run(recipe: Recipe):
        try:
            return build_run(catalog, recipe)
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError) as exc:
            raise ValueError(
                f"数据源缺少可读的文件或目录：{exc.filename or exc}"
            ) from exc

    @router.get("/runs/{run_id}")
    def get_run(run_id: str):
        folder = checked_run(catalog, run_id)
        table = folder / "selection.jsonl"
        rows = (
            [json.loads(s) for s in table.read_text(encoding="utf8").splitlines()]
            if table.is_file()
            else []
        )
        return {"report": read_json(folder / "run.json"), "rows": rows}

    @router.get("/runs/{run_id}/preview/{name}")
    def preview(run_id: str, name: str):
        folder = checked_run(catalog, run_id)
        if not re.fullmatch(
            r"[0-9]{1,3}-(?:(?:rgb|depth)\.jpg|(?:cloud|filtered)\.json)", name
        ):
            raise KeyError(name)
        file = folder / "previews" / name
        if not file.is_file():
            raise KeyError(name)
        return FileResponse(
            file, headers={"Cache-Control": "private, max-age=86400, immutable"}
        )

    @router.post("/runs/{run_id}/review")
    def review(run_id: str):
        return create_review(platform, checked_run(catalog, run_id))

    @router.get("/runs/{run_id}/verify")
    def verify(run_id: str):
        return verify_run(checked_run(catalog, run_id))

    @router.get("/runs/{run_id}/download")
    def download(run_id: str, tasks: BackgroundTasks):
        folder = checked_run(catalog, run_id)
        verify_run(folder)
        snapshot = platform.repo.snapshot()
        sample_id = "sensor-" + run_id
        labels = (
            platform.handoff(sample_id, include_clock=True)
            if any(s.id == sample_id for s in snapshot.samples)
            else None
        )
        # Attachment is a snapshot of the current annotations alongside the immutable acquisition product.
        exports = catalog.work / "downloads"
        exports.mkdir(exist_ok=True)
        with NamedTemporaryFile(dir=exports, suffix=".zip", delete=False) as tmp:
            target = Path(tmp.name)
        try:
            with ZipFile(
                target, "w", compression=ZIP_DEFLATED, compresslevel=1
            ) as archive:
                sums = read_json(folder / "checksums.json")
                for rel in sorted(sums):
                    archive.write(folder / rel, rel)
                imu_table = aligned_imu(folder)
                if imu_table is not None:
                    archive.writestr("aligned-imu.csv", imu_table)
                    sums["aligned-imu.csv"] = hashlib.sha256(imu_table).hexdigest()
                label_bytes = json.dumps(labels, ensure_ascii=False, indent=2).encode(
                    "utf8"
                )
                archive.writestr("tdp-annotations.json", label_bytes)
                sums["tdp-annotations.json"] = hashlib.sha256(label_bytes).hexdigest()
                archive.writestr("delivery-sha256.json", json.dumps(sums, indent=2))
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        tasks.add_task(target.unlink, missing_ok=True)
        return FileResponse(
            target,
            media_type="application/zip",
            filename=f"tdp-{read_json(folder / 'run.json')['source']['id']}-{run_id[:8]}.zip",
            background=tasks,
        )

    return router
