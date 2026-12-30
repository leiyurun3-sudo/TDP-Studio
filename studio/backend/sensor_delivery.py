"""Create independently readable, verified per-run outputs. Input is always read-only."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections import Counter
from contextlib import ExitStack
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import av
import cv2
import numpy as np

from embodiedsense.api import export_observations, verify_bundle
from embodiedsense.point_processing import (
    process_cloud,
    verify_processed_cloud,
    write_processed_cloud,
)
from embodiedsense.pointcloud import load_cloud, write_cloud

from .repository import decode_clock
from .sensor_catalog import contained, write_json
from .sensor_frames import Frames, reject_reasons


def sha256(file: Path):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def point_view(points, colors=None, size=2200, unit="m", frame=None):
    idx = np.linspace(0, len(points) - 1, min(size, len(points)), dtype=int)
    return {
        "total": len(points),
        "unit": unit,
        "frame": frame,
        "xyz": np.round(points[idx], 5).tolist(),
        "colors": colors[idx].tolist() if colors is not None else None,
    }


def image_preview(path, image):
    height, width = image.shape[:2]
    scale = min(1, 640 / width, 420 / height)
    image = (
        cv2.resize(
            image,
            (max(1, round(width * scale)), max(1, round(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
        if scale < 1
        else image
    )
    ok, raw = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 86])
    if not ok:
        raise ValueError("无法编码预览")
    path.write_bytes(raw.tobytes())


def write_visuals(out, i, obs, row, recipe):
    row["visuals"] = []
    image = obs.images.get(row["primary"])
    if (
        image is not None
        and image.ndim == 3
        and image.shape[-1] == 3
        and image.dtype == np.uint8
    ):
        image_preview(out / f"{i}-rgb.jpg", cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
        row["visuals"].append("rgb")
    if obs.depth is not None and obs.depth.ndim == 2 and obs.depth.dtype == np.uint16:
        metres = obs.depth.astype("float32") / obs.provenance.parameters["depth_scale"]
        normalized = np.clip(
            (metres - recipe.near_m) / (recipe.far_m - recipe.near_m), 0, 1
        )
        depth = cv2.applyColorMap(
            (normalized * 255).astype("uint8"), cv2.COLORMAP_VIRIDIS
        )
        depth[(metres < recipe.near_m) | (metres > recipe.far_m)] = 0
        image_preview(out / f"{i}-depth.jpg", depth)
        row["visuals"].append("depth")
    if obs.points_m is not None:
        write_json(
            out / f"{i}-cloud.json",
            point_view(obs.points_m, obs.colors_rgb, frame=obs.frame_id),
        )
        row["visuals"].append("cloud")


class ReviewVideo:
    """Browser-readable picture with acquisition-time differences and an explicit row map."""

    def __init__(self, stack, file):
        self.stack, self.file = stack, file
        self.output = self.stream = self.first = None
        self.expected_us = []

    def append(self, image, source_ns):
        h, w = image.shape[:2]
        if self.stream is None:
            self.first = source_ns
            self.output = self.stack.enter_context(
                av.open(str(self.file), "w", format="mp4")
            )
            self.stream = self.output.add_stream("libx264", rate=30)
            # The review copy preserves image geometry for annotation.
            if h % 2 or w % 2:
                raise ValueError(
                    "复核视频目前需要偶数像素宽高，请提供可无裁剪复核的相机流"
                )
            self.stream.width, self.stream.height, self.stream.pix_fmt = w, h, "yuv420p"
            self.stream.options = {"preset": "veryfast", "crf": "19", "bf": "0"}
            self.stream.codec_context.thread_count = 1
            self.stream.time_base = self.stream.codec_context.time_base = Fraction(
                1, 1_000_000
            )
        if (h, w) != (self.stream.height, self.stream.width):
            raise ValueError("同一复核视频内原片分辨率发生变化，请缩短选择区间")
        us = (source_ns - self.first + 500) // 1000
        if self.expected_us and us <= self.expected_us[-1]:
            raise ValueError("两个保留帧落在相同呈现微秒内，无法生成可定位复核视频")
        frame = av.VideoFrame.from_ndarray(image, format="rgb24")
        frame.pts, frame.time_base = us, Fraction(1, 1_000_000)
        for packet in self.stream.encode(frame):
            self.output.mux(packet)
        self.expected_us.append(us)
        return len(self.expected_us) - 1, us / 1e6

    def finish(self):
        if self.stream:
            for packet in self.stream.encode(None):
                self.output.mux(packet)


def timing_summary(rows):
    """Residuals over candidate frames, before quality rejection or subsampling."""
    series = {}
    if any(
        r["depth_time_ns"] is not None or "missing_depth" in r["reasons"] for r in rows
    ):
        series["depth"] = [r["depth_delta_ms"] for r in rows]
    for name in sorted({key for r in rows for key in r["motion"]}):
        series[name] = [
            m["delta_ms"] if (m := r["motion"].get(name)) else None for r in rows
        ]
    out = {}
    for name, values in series.items():
        matched = np.asarray([v for v in values if v is not None])
        absolute = np.abs(matched)
        out[name] = {
            "total": len(values),
            "matched": len(matched),
            "mean_abs_ms": float(absolute.mean()) if len(matched) else None,
            "p95_abs_ms": float(np.percentile(absolute, 95)) if len(matched) else None,
            "max_abs_ms": float(absolute.max()) if len(matched) else None,
        }
    return out


def portable_references(value, input_root):
    """Make source lineage portable while keeping internal filesystem checks absolute."""
    if isinstance(value, dict):
        return {
            key: portable_references(item, input_root) for key, item in value.items()
        }
    if isinstance(value, list):
        return [portable_references(item, input_root) for item in value]
    if isinstance(value, str) and Path(value).is_absolute():
        path = Path(value)
        if path.is_relative_to(input_root):
            return path.relative_to(input_root).as_posix()
    return value


def relocate_manifest(path, input_root):
    manifest = json.loads(path.read_text(encoding="utf8"))
    write_json(path, portable_references(manifest, input_root))


def process_sequence(catalog, src, path, recipe, stage):
    session = Frames(catalog, src, path, recipe)
    rows, rejected, presentation = [], Counter(), []
    previews = stage / "previews"
    previews.mkdir()
    with ExitStack() as resources:
        video = ReviewVideo(resources, stage / "review.mp4")

        def selected():
            previous_ns = None
            observations = session.stream()
            try:
                for i, (obs, row) in enumerate(observations):
                    reasons = reject_reasons(obs, row, recipe, src.kind, i, previous_ns)
                    row.update(
                        ordinal=i,
                        reasons=reasons,
                        kept=not reasons,
                        review_frame=None,
                        review_s=None,
                    )
                    write_visuals(previews, i, obs, row, recipe)
                    rows.append(row)
                    if reasons:
                        rejected.update(reasons)
                        continue
                    previous_ns = int(row["time_ns"])
                    row["review_frame"], row["review_s"] = video.append(
                        obs.images[session.primary], previous_ns
                    )
                    yield obs
            finally:
                observations.close()

        desc = {
            "root": str(path),
            "source_id": src.id,
            "synthetic": src.synthetic,
            "primary": session.primary,
            "profile": src.kind,
            "recipe": recipe.model_dump(),
            "available_records": session.total,
        }
        exported = export_observations(
            selected(), stage / "bundle", source_description=desc
        )
        video.finish()
        presentation = video.expected_us
    if len(rows) != min(recipe.count, session.total - recipe.start):
        raise ValueError("数据源在请求范围内提前结束，请核对帧表与载荷")
    if presentation:
        clock = decode_clock(stage / "review.mp4").clock
        if [round(t * 1_000_000) for t in clock.frame_times_s] != presentation:
            raise ValueError("复核视频呈现时钟与原始帧映射不一致")
    relocate_manifest(stage / "bundle/manifest.json", catalog.inputs)
    table = stage / "bundle/observations.jsonl"
    replacement = table.with_suffix(".part")
    with (
        table.open(encoding="utf8") as rows_in,
        replacement.open("x", encoding="utf8") as rows_out,
    ):
        for line in rows_in:
            row = portable_references(json.loads(line), catalog.inputs)
            rows_out.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    replacement.replace(table)
    verification = verify_bundle(stage / "bundle")
    evidence = {}
    root = path.resolve()
    for f in sorted(session.consumed):
        resolved = f.resolve()
        if not resolved.is_relative_to(root):
            raise ValueError("源文件引用越出数据集")
        relative = resolved.relative_to(root).as_posix()
        evidence[relative] = sha256(resolved) if resolved.is_file() else None
    if session.config_file:
        shutil.copyfile(session.config_file, stage / "camera-config.yaml")
        evidence["@calibration"] = sha256(session.config_file)
    if session.motion:
        motion_dir = stage / "source-tables"
        motion_dir.mkdir()
        for channel in session.motion.values():
            shutil.copyfile(channel.path, motion_dir / channel.path.name)
        if src.kind == "advio":
            shutil.copyfile(path / "frames.csv", motion_dir / "frames.csv")
    write_json(stage / "source-sha256.json", evidence)
    with (stage / "selection.jsonl").open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    return {
        "available": session.total,
        "scanned": len(rows),
        "kept": exported["count"],
        "dropped": len(rows) - exported["count"],
        "reasons": dict(rejected),
        "metric_points": sum((r["metric_points"] or 0) for r in rows if r["kept"]),
        "review_frames": len(presentation),
        "verification": verification,
        "reference_clock": rows[0]["clock"],
        "alignment": timing_summary(rows),
        "review_time_basis": "selected source times relative to first kept frame, rounded to microseconds",
        "source_time_basis": {
            "advio": "device acquisition timestamp in frames.csv, independent of video PTS",
            "tum": "original RGB index timestamp in seconds",
            "lerobot": "Parquet episode-relative seconds; chunk offsets use declared FPS and episode metadata",
        }[src.kind],
        "primary": session.primary,
        "camera": (
            {
                "calibration_id": session.service.config.camera.calibration_id,
                "frame": session.service.config.camera.frame_id,
                "depth_scale": session.service.config.camera.depth_scale,
            }
            if src.kind == "tum"
            else None
        ),
    }


def process_scan(src, path, recipe, stage, input_root):
    asset = load_cloud(path, unit=src.unit, unit_basis=src.basis, frame_id=src.frame)
    params = {
        key: value
        for key, value in {
            "voxel_size_m": recipe.voxel_m,
            "min_m": recipe.crop_min,
            "max_m": recipe.crop_max,
        }.items()
        if value is not None
    }
    known = asset.points_m is not None
    points = asset.points_m if known else asset.points_source
    pre = stage / "previews"
    pre.mkdir()
    valid = asset.valid_mask
    colors = asset.colors_rgb[valid] if asset.colors_rgb is not None else None
    write_json(
        pre / "0-cloud.json",
        point_view(
            points[valid], colors, unit="m" if known else "source", frame=src.frame
        ),
    )
    if known:
        processed = process_cloud(asset, params)
        write_processed_cloud(processed, stage / "cloud")
        relocate_manifest(stage / "cloud/manifest.json", input_root)
        verification = verify_processed_cloud(stage / "cloud")
        meta = processed.metadata
        cuts = {
            k: meta[k] for k in ("removed_nonfinite", "removed_crop", "removed_voxel")
        }
        kept = len(processed.points_m)
        write_json(
            pre / "0-filtered.json",
            point_view(processed.points_m, processed.colors_rgb, frame=src.frame),
        )
    else:
        if params:
            raise ValueError(
                "米制裁剪和体素采样需要声明源单位、坐标系和依据。请清空配方以保存原始点云"
            )
        write_cloud(asset, stage / "cloud")
        relocate_manifest(stage / "cloud/manifest.json", input_root)
        manifest = json.loads(
            (stage / "cloud/manifest.json").read_text(encoding="utf8")
        )
        for group in ("arrays", "extra_attributes", "topology"):
            for item in manifest[group].values():
                file = stage / "cloud" / item["file"]
                arr = np.load(file, allow_pickle=False)
                if (
                    sha256(file) != item["sha256"]
                    or list(arr.shape) != item["shape"]
                    or str(arr.dtype) != item["dtype"]
                ):
                    raise ValueError("原始点云独立校验失败")
        verification = {"verified": True, "mode": "native_preservation"}
        cuts, kept = {}, len(points)
        shutil.copyfile(pre / "0-cloud.json", pre / "0-filtered.json")
    write_json(stage / "source-sha256.json", {path.name: sha256(path)})
    return {
        "available": len(points),
        "scanned": len(points),
        "kept": kept,
        "dropped": len(points) - kept,
        "reasons": cuts,
        "review_frames": 0,
        "primary": "XYZ",
        "reference_clock": None,
        "alignment": {},
        "camera": None,
        "metric_points": kept if known else None,
        "verification": verification,
        "unit": src.unit,
        "coordinate_frame": src.frame,
        "unit_basis": src.basis,
    }


def build_run(catalog, recipe):
    src = catalog.get(recipe.source)
    path = contained(catalog.inputs, src.path)
    runs = catalog.work / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    run_id = uuid4().hex
    with TemporaryDirectory(prefix=".building-", dir=runs) as temporary:
        stage = Path(temporary) / "product"
        stage.mkdir()
        metrics = (
            process_scan(src, path, recipe, stage, catalog.inputs)
            if src.kind == "cloud"
            else process_sequence(catalog, src, path, recipe, stage)
        )
        report = {
            "schema": "tdp.multimodal.run.v1",
            "id": run_id,
            "created": datetime.now(UTC).isoformat(),
            "source": src.model_dump(),
            "recipe": recipe.model_dump(),
            **metrics,
        }
        write_json(stage / "run.json", report)
        sums = {
            p.relative_to(stage).as_posix(): sha256(p)
            for p in sorted(stage.rglob("*"))
            if p.is_file()
        }
        write_json(stage / "checksums.json", sums)
        stage.rename(runs / run_id)
    return report
