"""Stream bounded RGB-D, demonstration or visual-inertial observations."""

from __future__ import annotations

import csv
from dataclasses import replace
from itertools import islice
from pathlib import Path

import av
import numpy as np

from embodiedsense.api import open_source
from embodiedsense.api.service import (
    Observation,
    ProcessingProvenance,
    Quality,
    StreamRef,
    TimeBase,
)
from embodiedsense.core.config import load_config
from embodiedsense.processing.sync import associate

from .repository import decode_clock
from .sensor_motion import MotionStream, seconds_ns


class Frames:
    def __init__(self, catalog, src, path: Path, recipe):
        self.src, self.path, self.recipe = src, path, recipe
        self.motion = {}
        self.consumed = set()
        self.config_file = None
        self.depth_pairs = {}
        if src.kind == "tum":
            self.config_file = catalog.calibration(src)
            cfg = replace(
                load_config(self.config_file),
                max_delta_ms=recipe.depth_ms,
                min_depth_m=recipe.near_m,
                max_depth_m=recipe.far_m,
                stride=recipe.stride,
            )
            self.service = open_source("tum_rgbd", path, config=cfg)
            pipe = self.service.pipeline
            self.depth_pairs = {
                r.sequence_id: d
                for r, d in associate(
                    pipe.rgb_refs, pipe.depth_refs, round(recipe.depth_ms * 1e6)
                )
            }
            self.total = len(pipe.rgb_refs)
            self.primary = "rgb"
            self.consumed.update(path / n for n in ("rgb.txt", "depth.txt"))
            if (path / "accelerometer.txt").exists():
                self.motion["accel"] = MotionStream(
                    path / "accelerometer.txt", "m/s²", True
                )
        elif src.kind == "lerobot":
            self.service = open_source("lerobot_v3", path)
            episode = self.service.dataset.episode(recipe.episode)
            self.total = episode.length
            self.primary = next(iter(self.service.capabilities().image_streams), "")
            self.consumed.update(
                [
                    episode.data_file,
                    path / "meta/info.json",
                    *(v.path for v in episode.video_slices.values()),
                ]
            )
            self.consumed.update((path / "meta/episodes").rglob("*.parquet"))
        elif src.kind == "advio":
            self.primary = "camera"
            self.camera = []
            film = path / "frames.mov"
            self.video_clock = decode_clock(film).clock
            with (path / "frames.csv").open(encoding="utf-8-sig", newline="") as f:
                for row in csv.reader(f):
                    if len(row) != 2 or int(row[1]) != len(self.camera) + 1:
                        raise ValueError(
                            "frames.csv 帧 ID 必须从 1 开始且与源视频逐帧对应"
                        )
                    ns = seconds_ns(row[0])
                    if self.camera and ns <= self.camera[-1][0]:
                        raise ValueError("相机采集时刻必须严格递增")
                    self.camera.append((ns, row[0]))
            self.total = len(self.camera)
            if self.total != len(self.video_clock.frame_times_s):
                raise ValueError("相机帧表和视频的呈现帧计数不同，无法建立逐帧映射")
            self.motion = {
                "accel": MotionStream(path / "accelerometer.csv", "m/s²"),
                "gyro": MotionStream(path / "gyro.csv", "rad/s"),
            }
            self.consumed.update((film, path / "frames.csv"))
        else:
            raise ValueError("未知的观测序列格式")
        self.consumed.update(s.path for s in self.motion.values())
        if recipe.start >= self.total:
            raise ValueError(f"起始记录超出此序列的 {self.total} 条观测")

    def _advio(self, stop):
        film = self.path / "frames.mov"
        with av.open(str(film)) as input_file:
            stream = input_file.streams.video[0]
            stream.thread_count = 1
            for i, frame in enumerate(islice(input_file.decode(stream), stop)):
                if i < self.recipe.start:
                    continue
                ns, original = self.camera[i]
                if frame.pts is None:
                    raise ValueError(f"源视频第 {i} 帧缺少 PTS")
                video_s = float(frame.pts * frame.time_base)
                if abs(video_s - self.video_clock.frame_times_s[i]) > 1e-6:
                    raise ValueError(f"源视频第 {i} 帧解码 PTS 与索引 PTS 不一致")
                ref = StreamRef(
                    "camera",
                    "image",
                    "pixel_rgb8",
                    "storage_encoding",
                    "ADVIO frames.csv frame number minus one",
                    film.name,
                    "DELIVERED",
                    "decoded original video",
                    "pixel_decode",
                )
                yield Observation(
                    source_kind="advio",
                    source_id=self.path.name,
                    observation_id=f"advio:{self.path.name}:{i}",
                    episode_index=None,
                    frame_index=i,
                    sequence_id=i,
                    time=TimeBase(
                        "advio_device_recording",
                        "nanosecond",
                        ns,
                        original,
                        video_offset_s={"camera": video_s},
                    ),
                    quality=Quality(
                        "OK", (), {}, "decoded video and camera source timestamp"
                    ),
                    streams=(ref,),
                    absent=(),
                    provenance=ProcessingProvenance(
                        "tdp-multimodal",
                        "advio",
                        str(self.path),
                        ("frames.mov", "frames.csv"),
                        {
                            "frames_csv_line": i + 1,
                            "video_pts": frame.pts,
                            "video_time_base": str(frame.time_base),
                        },
                    ),
                    images={"camera": frame.to_ndarray(format="rgb24")},
                )

    def stream(self):
        recipe = self.recipe
        stop = min(self.total, recipe.start + recipe.count)
        if self.src.kind == "advio":
            observations = self._advio(stop)
        else:
            options = {"episode": recipe.episode} if self.src.kind == "lerobot" else {}
            observations = self.service.iter_observations(limit=stop, **options)
        try:
            source = (
                observations
                if self.src.kind == "advio"
                else islice(observations, recipe.start, None)
            )
            previous_rows = {}
            for obs in source:
                # Physical association uses native integer time. LeRobot has its own per-episode clock.
                nanoseconds = (
                    int(obs.time.value)
                    if obs.time.unit == "nanosecond"
                    else round(obs.time.episode_time_s * 1e9)
                )
                motion = {}
                for key, channel in self.motion.items():
                    match = channel.match(
                        nanoseconds,
                        round(recipe.motion_ms * 1e6),
                        recipe.offset_us * 1000,
                    )
                    if match:
                        match["reused"] = previous_rows.get(key) == match["line"]
                        previous_rows[key] = match["line"]
                    motion[key] = match
                if self.src.kind == "tum":
                    self.consumed.update(
                        self.path / item for item in obs.provenance.source_files
                    )
                depth = self.depth_pairs.get(obs.frame_index)
                depth_delta = (
                    depth.timestamp_ns - nanoseconds if depth is not None else None
                )
                row = {
                    "observation_id": obs.observation_id,
                    "source_frame": obs.frame_index,
                    "episode": obs.episode_index,
                    "clock": obs.time.clock_domain,
                    "time_ns": str(nanoseconds),
                    "time_text": obs.time.original_text,
                    "episode_s": obs.time.episode_time_s,
                    "video_s": obs.time.video_offset_s,
                    "depth_time_ns": str(depth.timestamp_ns) if depth else None,
                    "depth_ref": depth.relative_path if depth else None,
                    "depth_delta_ms": depth_delta / 1e6
                    if depth_delta is not None
                    else None,
                    "depth_valid": obs.quality.metrics.get("valid_depth_fraction"),
                    "metric_points": len(obs.points_m)
                    if obs.points_m is not None
                    else None,
                    "status": obs.quality.status,
                    "flags": list(obs.quality.flags),
                    "motion": motion,
                    "state": _vector_view(obs.state),
                    "action": _vector_view(obs.action),
                    "primary": self.primary,
                    "cameras": list(obs.images),
                    "files": [
                        str(Path(x).relative_to(self.path))
                        if Path(x).is_absolute() and Path(x).is_relative_to(self.path)
                        else str(x)
                        for x in obs.provenance.source_files
                    ],
                }
                if self.src.kind == "advio":
                    row["camera_csv_line"] = obs.frame_index + 1
                    row["video_pts"] = obs.provenance.parameters["video_pts"]
                    row["video_time_base"] = obs.provenance.parameters[
                        "video_time_base"
                    ]
                yield obs, row
        finally:
            observations.close()


def _vector_view(group):
    # Full vectors remain in NPZ; finite first components drive the display.
    return {
        k: [
            float(x) if np.isfinite(x) else None for x in np.asarray(v).reshape(-1)[:12]
        ]
        for k, v in group.items()
    }


def reject_reasons(obs, row, recipe, kind, offset, previous_ns):
    reasons = []
    image = obs.images.get(row["primary"])
    if (
        image is None
        or image.ndim != 3
        or image.shape[2] != 3
        or image.dtype != np.uint8
    ):
        reasons.append("missing_image")
    if previous_ns is not None and int(row["time_ns"]) <= previous_ns:
        reasons.append("non_increasing_time")
    if kind == "tum":
        if row["depth_time_ns"] is None or obs.depth is None:
            reasons.append("missing_depth")
        elif row["depth_valid"] is None or row["depth_valid"] < recipe.min_valid:
            reasons.append("low_valid_depth")
        if not row["metric_points"]:
            reasons.append("no_valid_geometry")
    if (
        kind in {"tum", "advio"}
        and recipe.require_motion
        and (not row["motion"] or any(v is None for v in row["motion"].values()))
    ):
        reasons.append("unmatched_motion")
    if kind == "lerobot":
        if recipe.require_state_action and (not obs.state or not obs.action):
            reasons.append("missing_state_action")
        if any(
            not np.isfinite(v).all()
            for v in (*obs.state.values(), *obs.action.values())
        ):
            reasons.append("nonfinite_vector")
    if recipe.drop_warnings and (row["status"] != "OK" or row["flags"]):
        reasons.append("quality_gate")
    if row["source_frame"] in recipe.exclude_frames:
        reasons.append("manual_exclusion")
    if offset % recipe.every:
        reasons.append("subsample")
    return reasons
