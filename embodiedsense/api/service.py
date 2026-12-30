"""Unified read-only data service: hand processed sensor data to consumers.

Why this module exists: the project must deliver data (images, depth, metric point
clouds, state, action), not only a quality report. This is the single entry point
for that, over the two sources the project has actually verified:

* TUM RGB-D — timestamp association, depth validation and metric point clouds.
* LeRobot v3 — video frames paired with per-frame state/action.

The two sources do **not** share physical semantics, and this module never
pretends they do. One delivery contract carries both, and every field a source
cannot provide is reported in ``absent`` with a reason instead of being filled
with a placeholder. In particular nothing here synthesises metric depth or 3D
points from monocular video.

Delivery status here is a read-layer fact (``PRESENT``/``PARTIAL``/``DELIVERED``/
``NOT_PRESENT``/``UNAVAILABLE``). It is a different dimension from the check-layer
``NOT_DELIVERED``/``NOT_RUN``/``NOT_DETECTED``/``DETECTED`` vocabulary, which
belongs to the future unified-findings work.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from embodiedsense import __version__
from embodiedsense.adapters import (
    DELIVERED,
    NOT_PRESENT,
    PARTIAL,
    UNAVAILABLE,
    EpisodeBatch,
    LeRobotV3Dataset,
)
from embodiedsense.api.geometry import GeometryHandle
from embodiedsense.core.config import PipelineConfig
from embodiedsense.core.pipeline import RGBDPipeline

SOURCE_TUM_RGBD = "tum_rgbd"
SOURCE_LEROBOT_V3 = "lerobot_v3"
SOURCE_OBSERVATION_BUNDLE = "observation_bundle"

ROLE_IMAGE = "image"
ROLE_DEPTH = "depth"
ROLE_POINTS = "points_m"
ROLE_COLORS = "colors_rgb"
ROLE_STATE = "state"
ROLE_ACTION = "action"
ROLE_AUX = "auxiliary"

# LeRobot names these by convention. The basis is recorded on every mapping so a
# rename is visible instead of being silently assumed.
LEROBOT_ROLE_BY_NAME = {"observation.state": ROLE_STATE, "action": ROLE_ACTION}

# Only meanings that are explicit in the source or the project configuration are
# stated. Anything else stays None rather than guessed.
UNIT_METRE = "metre"
UNIT_PIXEL_RGB8 = "pixel_rgb8"
UNIT_SOURCE_DATASET = "dataset_metadata"
UNIT_SOURCE_CONFIG = "project_config"
UNIT_SOURCE_ENCODING = "storage_encoding"
UNIT_SOURCE_UNKNOWN = "unknown"

QUALITY_OK = "OK"
QUALITY_WARN = "WARN"

SCOPE_TUM = "sync,pixel_format,depth_range,valid_depth_fraction"
SCOPE_LEROBOT = "read_contract,frame_pairing,row_counts"

# TUM's index files carry no device frame number, only the line's position, so the
# ordinal is stated as such instead of being presented as a sensor frame index.
TUM_IDENTITY_BASIS = "index row ordinal from rgb.txt (not a device frame number)"
LEROBOT_IDENTITY_BASIS = (
    "declared feature names; action/state roles follow the LeRobot naming convention "
    "and are recorded per stream in stream_identity"
)


@dataclass(frozen=True)
class StreamRef:
    """One stream as delivered, with its provenance and read-layer status.

    ``delivery`` describes this observation only, which is why ``delivery_scope`` is
    stated explicitly. Episode-wide progress lives in ``Coverage``, so a decoded frame
    can be delivered without pretending the whole episode was verified, and an
    unfinished episode does not turn every frame into a warning.
    """

    key: str
    role: str
    unit: str | None
    unit_source: str
    mapping_basis: str
    payload_ref: str | None
    delivery: str
    delivery_reason: str
    inspection_basis: str
    delivery_scope: str = "frame"
    episode_frames_expected: int = 0
    episode_frames_decoded: int = 0
    failed_at_frame: int | None = None


@dataclass(frozen=True)
class Absence:
    """A source capability this observation cannot provide, and why.

    ``Absence`` is the capability level and ``StreamRef.delivery`` is the observation
    level: absent means the source has no such stream, while a delivery failure means
    the stream exists but did not arrive for this observation.
    """

    role: str
    reason: str


@dataclass(frozen=True)
class StreamCoverage:
    """Episode-scoped progress for one declared stream.

    Two boundaries, deliberately kept apart:

    * ``decoded_frames`` is the adapter's batch-end snapshot: how much of the episode
      has been decoded for this stream. It stops growing once the stream fails.
    * ``yielded_frames`` counts the payloads actually handed to observation consumers
      for this stream in the current episode, including the current observation. It
      advances one per observation, so consuming a single frame of a four-frame batch
      reports one, not four.
    * ``complete`` therefore means decoded-complete, and ``delivered_complete`` is
      derived from ``yielded_frames``, so the two facts never diverge.
    """

    key: str
    expected_frames: int
    decoded_frames: int
    yielded_frames: int
    complete: bool
    delivered_complete: bool
    failed_at_frame: int | None
    failure_reason: str | None


@dataclass(frozen=True)
class Coverage:
    """Episode coverage over every declared stream.

    ``complete`` is None when the question does not apply (a source with no video
    modality), never True from an empty set.
    """

    scope: str
    streams: tuple[StreamCoverage, ...]
    complete: bool | None
    reason: str
    delivered_complete: bool | None = None


@dataclass(frozen=True)
class TimeBase:
    """Source time, kept separate from any derived or file-relative time.

    ``value`` keeps the source's own precision: epoch nanoseconds stay Python ints so
    a value like ``1300000000000000001`` survives a JSON round-trip unchanged. The
    ``unit`` field states what the number means; episode seconds and chunk-video file
    offsets are separate quantities and are never subtracted from each other.
    """

    clock_domain: str
    unit: str
    value: int | float
    original_text: str | None = None
    episode_time_s: float | None = None
    video_offset_s: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Quality:
    """Quality evidence that is parallel to the data, with its actual scope."""

    status: str
    flags: tuple[str, ...]
    metrics: dict[str, float]
    inspection_scope: str
    note: str = ""


@dataclass(frozen=True)
class ProcessingProvenance:
    software: str
    source_kind: str
    source_root: str
    source_files: tuple[str, ...]
    parameters: dict[str, Any]


@dataclass(frozen=True)
class SourceCapabilities:
    kind: str
    root: str
    has_episodes: bool
    has_depth: bool
    has_metric_points: bool
    has_state: bool
    has_action: bool
    has_calibration: bool
    image_streams: tuple[str, ...]
    notes: tuple[str, ...]
    declared_depth_streams: tuple[str, ...] = ()
    identity_basis: str = ""


@dataclass(frozen=True)
class Observation:
    """One aligned observation handed to a downstream program."""

    source_kind: str
    source_id: str
    observation_id: str
    episode_index: int | None
    frame_index: int | None
    sequence_id: int
    time: TimeBase
    quality: Quality
    streams: tuple[StreamRef, ...]
    absent: tuple[Absence, ...]
    provenance: ProcessingProvenance
    coverage: Coverage = field(
        default_factory=lambda: Coverage("not_applicable", (), None, "no coverage was computed")
    )
    identity_basis: str = ""
    images: dict[str, np.ndarray] = field(repr=False, default_factory=dict)
    state: dict[str, np.ndarray] = field(repr=False, default_factory=dict)
    action: dict[str, np.ndarray] = field(repr=False, default_factory=dict)
    depth: np.ndarray | None = field(repr=False, default=None)
    points_m: np.ndarray | None = field(repr=False, default=None)
    colors_rgb: np.ndarray | None = field(repr=False, default=None)
    calibration_id: str | None = None
    frame_id: str | None = None
    geometry_source: str | None = None
    stream_identity: dict[str, str] = field(default_factory=dict)
    geometry: GeometryHandle | None = field(repr=False, default=None)

    def stream(self, role: str) -> StreamRef | None:
        for item in self.streams:
            if item.role == role:
                return item
        return None

    def absence(self, role: str) -> Absence | None:
        for item in self.absent:
            if item.role == role:
                return item
        return None

    def summary(self) -> dict[str, Any]:
        """Machine-readable digest: no pixel arrays, safe to print or archive."""
        return {
            "source_kind": self.source_kind,
            "source_id": self.source_id,
            "observation_id": self.observation_id,
            "episode_index": self.episode_index,
            "frame_index": self.frame_index,
            "sequence_id": self.sequence_id,
            "time": {
                "clock_domain": self.time.clock_domain,
                "unit": self.time.unit,
                "value": self.time.value,
                "original_text": self.time.original_text,
                "episode_time_s": self.time.episode_time_s,
                "video_offset_s": dict(self.time.video_offset_s),
            },
            "quality": {
                "status": self.quality.status,
                "flags": list(self.quality.flags),
                "metrics": dict(self.quality.metrics),
                "inspection_scope": self.quality.inspection_scope,
                "note": self.quality.note,
            },
            "images": {key: list(value.shape) for key, value in self.images.items()},
            "state": {key: list(value.shape) for key, value in self.state.items()},
            "action": {key: list(value.shape) for key, value in self.action.items()},
            "depth": None if self.depth is None else list(self.depth.shape),
            "points_m": None if self.points_m is None else int(self.points_m.shape[0]),
            "calibration_id": self.calibration_id,
            "frame_id": self.frame_id,
            "geometry_source": self.geometry_source,
            "identity_basis": self.identity_basis,
            "stream_identity": dict(self.stream_identity),
            "streams": [
                {
                    "key": item.key,
                    "role": item.role,
                    "unit": item.unit,
                    "unit_source": item.unit_source,
                    "mapping_basis": item.mapping_basis,
                    "payload_ref": item.payload_ref,
                    "delivery": item.delivery,
                    "delivery_scope": item.delivery_scope,
                    "delivery_reason": item.delivery_reason,
                    "inspection_basis": item.inspection_basis,
                    "episode_frames_expected": item.episode_frames_expected,
                    "episode_frames_decoded": item.episode_frames_decoded,
                    "failed_at_frame": item.failed_at_frame,
                }
                for item in self.streams
            ],
            "coverage": {
                "scope": self.coverage.scope,
                "complete": self.coverage.complete,
                "reason": self.coverage.reason,
                "streams": [
                    {
                        "key": item.key,
                        "expected_frames": item.expected_frames,
                        "decoded_frames": item.decoded_frames,
                        "yielded_frames": item.yielded_frames,
                        "complete": item.complete,
                        "failed_at_frame": item.failed_at_frame,
                        "failure_reason": item.failure_reason,
                    }
                    for item in self.coverage.streams
                ],
            },
            "absent": [{"role": item.role, "reason": item.reason} for item in self.absent],
            "provenance": {
                "software": self.provenance.software,
                "source_kind": self.provenance.source_kind,
                "source_root": self.provenance.source_root,
                "source_files": list(self.provenance.source_files),
                "parameters": dict(self.provenance.parameters),
            },
        }


def _quality_from_streams(
    streams: tuple[StreamRef, ...],
    scope: str,
) -> Quality:
    """Read-contract quality only; this is not a pixel or geometry check.

    Flags name the exact stream key, so several failing auxiliary streams cannot
    collapse into one anonymous flag.
    """
    flags: list[str] = []
    for item in streams:
        if item.delivery in (UNAVAILABLE, NOT_PRESENT):
            flags.append(f"{item.key}:{item.delivery}")
        elif item.delivery == PARTIAL:
            flags.append(f"{item.key}:PARTIAL")
    if not flags:
        return Quality(
            QUALITY_OK,
            (),
            {},
            scope,
            "all delivered streams passed the read contract",
        )
    return Quality(
        QUALITY_WARN,
        tuple(dict.fromkeys(flags)),
        {},
        scope,
        "flags name the read-layer failure per stream; no pixel or geometry rules were run",
    )


class TumRGBDService:
    """Read-only service over a TUM-format registered RGB-D directory."""

    kind = SOURCE_TUM_RGBD

    def __init__(self, root: str | Path, config: PipelineConfig):
        self.root = Path(root).resolve()
        self.config = config
        self._pipeline: RGBDPipeline | None = None

    @property
    def pipeline(self) -> RGBDPipeline:
        if self._pipeline is None:
            self._pipeline = RGBDPipeline(self.root, self.config)
        return self._pipeline

    def capabilities(self) -> SourceCapabilities:
        return SourceCapabilities(
            kind=self.kind,
            root=str(self.root),
            has_episodes=False,
            has_depth=True,
            has_metric_points=True,
            has_state=False,
            has_action=False,
            has_calibration=True,
            image_streams=("rgb",),
            notes=(
                "depth payload is raw uint16 counts; metres require depth_scale from calibration",
                "points are expressed in camera optical coordinates",
                "this source has no episode concept and no robot state/action stream",
            ),
            identity_basis=TUM_IDENTITY_BASIS,
        )

    def inspect(self) -> dict[str, Any]:
        camera = self.config.camera
        return {
            "source_kind": self.kind,
            "root": str(self.root),
            "rgb_index_records": len(self.pipeline.rgb_refs),
            "depth_index_records": len(self.pipeline.depth_refs),
            "calibration_id": camera.calibration_id,
            "frame_id": camera.frame_id,
            "depth_scale": camera.depth_scale,
            "max_delta_ms": self.config.max_delta_ms,
            "stride": self.config.stride,
            "capabilities": self.capabilities().__dict__,
        }

    def iter_observations(
        self,
        *,
        limit: int | None = None,
        episode: int | None = None,
        chunk_size: int | None = None,
    ) -> Iterator[Observation]:
        if episode is not None:
            raise ValueError("TUM RGB-D has no episode concept; select frames with limit instead")
        camera = self.config.camera
        for index, obs in enumerate(self.pipeline.iter_observations(limit)):
            rgb_ref = obs.rgb.payload_ref
            depth_ref = None if obs.depth is None else obs.depth.payload_ref
            streams = [
                StreamRef(
                    key="rgb",
                    role=ROLE_IMAGE,
                    unit=UNIT_PIXEL_RGB8,
                    unit_source=UNIT_SOURCE_ENCODING,
                    mapping_basis="source_name",
                    payload_ref=rgb_ref,
                    delivery=DELIVERED if obs.rgb.payload is not None else UNAVAILABLE,
                    delivery_reason=(
                        "decoded from source image"
                        if obs.rgb.payload is not None
                        else "rgb payload could not be decoded"
                    ),
                    inspection_basis="pixel_decode",
                )
            ]
            absent: list[Absence] = []
            if obs.depth is None:
                streams.append(
                    StreamRef(
                        key="depth",
                        role=ROLE_DEPTH,
                        unit=None,
                        unit_source=UNIT_SOURCE_UNKNOWN,
                        mapping_basis="source_name",
                        payload_ref=None,
                        delivery=NOT_PRESENT,
                        delivery_reason="no depth frame matched within the sync tolerance",
                        inspection_basis="sync_window",
                    )
                )
                absent.append(
                    Absence(ROLE_DEPTH, "no depth frame matched within the sync tolerance")
                )
            else:
                streams.append(
                    StreamRef(
                        key="depth",
                        role=ROLE_DEPTH,
                        unit=None,
                        unit_source=f"raw_uint16_counts; metre = value / {camera.depth_scale}",
                        mapping_basis="source_name",
                        payload_ref=depth_ref,
                        delivery=(DELIVERED if obs.depth.payload is not None else UNAVAILABLE),
                        delivery_reason=(
                            "decoded from source depth image"
                            if obs.depth.payload is not None
                            else "depth payload could not be decoded"
                        ),
                        inspection_basis="depth_range_and_finiteness",
                    )
                )
                if obs.depth.payload is None:
                    absent.append(Absence(ROLE_DEPTH, "depth payload could not be decoded"))
            # The core states whether projection ran; an empty array alone cannot tell
            # "projected but no valid pixel" from "never attempted".
            projected = bool(obs.projected)
            streams.append(
                StreamRef(
                    key="points_m",
                    role=ROLE_POINTS,
                    unit=UNIT_METRE,
                    unit_source=UNIT_SOURCE_CONFIG,
                    mapping_basis="derived_from_depth_and_calibration",
                    payload_ref=rgb_ref,
                    # PRESENT is "exists but not verified" and must not stand in for a
                    # derived result. A completed-but-empty projection is a legitimate
                    # DELIVERED outcome carrying an empty array; a projection that never
                    # ran is UNAVAILABLE with the reason and an absence entry.
                    delivery=DELIVERED if projected else UNAVAILABLE,
                    delivery_reason=(
                        f"{len(obs.points_m)} metric points projected from valid depth pixels"
                        if projected
                        else (
                            "projection not attempted: "
                            f"quality status {obs.quality.status} blocked the depth pipeline"
                        )
                    ),
                    inspection_basis="calibrated_reprojection",
                )
            )
            if not projected:
                absent.append(
                    Absence(
                        ROLE_POINTS,
                        "projection not attempted because the depth pipeline was blocked "
                        f"(quality status {obs.quality.status})",
                    )
                )
            absent.append(Absence(ROLE_STATE, "TUM RGB-D source provides no robot state stream"))
            absent.append(Absence(ROLE_ACTION, "TUM RGB-D source provides no action stream"))

            stream_tuple = tuple(streams)
            yield Observation(
                source_kind=self.kind,
                source_id=self.root.name,
                observation_id=f"tum:{self.root.name}:{index}",
                episode_index=None,
                frame_index=obs.rgb.sequence_id,
                sequence_id=obs.rgb.sequence_id,
                time=TimeBase(
                    clock_domain=obs.rgb.clock_domain,
                    unit="nanosecond",
                    # Kept as a Python int: float64 cannot represent 1.3e18 ns exactly
                    # (spacing is 256 ns there), which silently shifted real values.
                    value=int(obs.rgb.timestamp_ns),
                    original_text=obs.rgb.original_timestamp,
                ),
                quality=Quality(
                    status=obs.quality.status,
                    flags=obs.quality.flags,
                    metrics=dict(obs.quality.metrics),
                    inspection_scope=SCOPE_TUM,
                    note="core validation only; no semantic detection was run",
                ),
                streams=stream_tuple,
                absent=tuple(absent),
                coverage=Coverage(
                    "not_applicable",
                    (),
                    None,
                    "TUM RGB-D has no episode or video stream; coverage does not apply",
                ),
                identity_basis=TUM_IDENTITY_BASIS,
                provenance=ProcessingProvenance(
                    software=__version__,
                    source_kind=self.kind,
                    source_root=str(self.root),
                    source_files=tuple(ref for ref in (rgb_ref, depth_ref) if ref is not None),
                    parameters={
                        "max_delta_ms": self.config.max_delta_ms,
                        "min_depth_m": self.config.min_depth_m,
                        "max_depth_m": self.config.max_depth_m,
                        "stride": self.config.stride,
                        "depth_scale": camera.depth_scale,
                    },
                ),
                images=({"rgb": obs.rgb.payload} if obs.rgb.payload is not None else {}),
                depth=obs.depth.payload if obs.depth is not None else None,
                points_m=obs.points_m if projected else None,
                colors_rgb=obs.colors_rgb if projected else None,
                calibration_id=camera.calibration_id,
                frame_id=camera.frame_id,
                geometry_source="calibrated_rgbd_reprojection",
                geometry=(GeometryHandle(obs.depth.payload, self.config) if projected else None),
            )


class LeRobotV3Service:
    """Read-only service over a LeRobot v3 dataset, delivered frame by frame."""

    kind = SOURCE_LEROBOT_V3

    # Only explicit signals mark a feature as depth. A substring match on the name is
    # not evidence: a feature called ``depth_sensor_temperature`` is a temperature.
    DEPTH_FEATURE_NAMES = frozenset({"observation.depth", "depth"})

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.dataset = LeRobotV3Dataset(self.root)
        # Descriptors and units are resolved once per service instance: a consumer
        # iterating thousands of frames must not re-read every data file's schema or
        # re-derive feature metadata per frame.
        self._descriptors = self.dataset.streams()
        self._units = {item.key: self.dataset.stream_unit(item.key) for item in self._descriptors}
        self._roles: dict[str, str] = {}
        declared_depth: list[str] = []
        for descriptor in self._descriptors:
            if descriptor.is_video and self._is_depth_video(descriptor.key):
                self._roles[descriptor.key] = ROLE_DEPTH
                declared_depth.append(descriptor.key)
            elif descriptor.is_video:
                self._roles[descriptor.key] = ROLE_IMAGE
            elif descriptor.key in LEROBOT_ROLE_BY_NAME:
                self._roles[descriptor.key] = LEROBOT_ROLE_BY_NAME[descriptor.key]
            else:
                self._roles[descriptor.key] = ROLE_AUX
        self._depth_keys = tuple(declared_depth)
        self._image_keys = tuple(key for key, role in self._roles.items() if role == ROLE_IMAGE)
        self._video_keys = tuple(item.key for item in self._descriptors if item.is_video)

    def _is_depth_video(self, key: str) -> bool:
        """Explicit evidence only: a declared depth map, or a known depth feature name."""
        spec = self.dataset.features.get(key)
        info = spec.get("video_info") if isinstance(spec, dict) else None
        if isinstance(info, dict) and info.get("video.is_depth_map") is True:
            return True
        return key in self.DEPTH_FEATURE_NAMES

    def capabilities(self) -> SourceCapabilities:
        roles = set(self._roles.values())
        return SourceCapabilities(
            kind=self.kind,
            root=str(self.root),
            has_episodes=True,
            # has_depth answers "does this reader deliver depth payloads". It stays
            # False so that capabilities, the payload and `absent` agree: this reader
            # has no depth scale or calibration, so even an identified depth stream is
            # not decoded. `declared_depth_streams` records what the dataset claims.
            has_depth=False,
            has_metric_points=False,
            has_state=ROLE_STATE in roles,
            has_action=ROLE_ACTION in roles,
            has_calibration=False,
            image_streams=self._image_keys,
            notes=(
                "timestamps are episode-relative seconds, not an epoch clock",
                "the dataset declares no camera calibration, so no metric 3D is produced",
                "one video frame per numeric row on the verified CFR layout",
            ),
            declared_depth_streams=self._depth_keys,
            identity_basis=LEROBOT_IDENTITY_BASIS,
        )

    def inspect(self) -> dict[str, Any]:
        report = self.dataset.describe()
        report["capabilities"] = self.capabilities().__dict__
        report["stream_roles"] = dict(self._roles)
        return report

    def _stream_refs(self, batch: EpisodeBatch, image_index: int) -> tuple[StreamRef, ...]:
        """Per-observation delivery status, one ref per declared stream.

        Delivery describes this frame only (``delivery_scope``). Episode-wide progress
        is carried alongside from the adapter's per-stream counters, so a frame decoded
        before another camera failed is still reported as delivered rather than being
        punished for an unfinished episode.
        """
        progress = {item.key: item for item in batch.progress}
        refs: list[StreamRef] = []
        for descriptor in self._descriptors:
            key = descriptor.key
            role = self._roles.get(key, ROLE_AUX)
            info = progress.get(key)
            if descriptor.is_video:
                frames = batch.images.get(key)
                if frames is not None and image_index < frames.shape[0]:
                    delivery = DELIVERED
                    reason = "frame decoded from chunk video"
                elif info is not None and info.failure_reason:
                    delivery = UNAVAILABLE
                    reason = info.failure_reason
                else:
                    delivery = NOT_PRESENT
                    reason = "no decoded frame for this observation"
                refs.append(
                    StreamRef(
                        key=key,
                        role=role,
                        unit=None,
                        unit_source=UNIT_SOURCE_ENCODING,
                        mapping_basis="declared_video_feature",
                        payload_ref=batch.video_paths.get(key),
                        delivery=delivery,
                        delivery_reason=reason,
                        inspection_basis="cfr_sequential_decode",
                        delivery_scope="frame",
                        episode_frames_expected=(
                            info.expected_frames if info else batch.expected_frames
                        ),
                        episode_frames_decoded=(info.decoded_frames if info else 0),
                        failed_at_frame=(info.failed_at_frame if info else None),
                    )
                )
                continue
            if key == "timestamp":
                # The adapter carries timestamp on the batch itself, not in `numeric`.
                refs.append(
                    StreamRef(
                        key=key,
                        role=role,
                        unit=self.dataset.timestamp_unit,
                        unit_source=UNIT_SOURCE_DATASET,
                        mapping_basis="declared_feature_name",
                        payload_ref=batch.data_path,
                        delivery=DELIVERED,
                        delivery_reason="carried as the observation's episode-relative time",
                        inspection_basis="numeric_values",
                    )
                )
                continue
            value = batch.numeric.get(key)
            problem = batch.numeric_problems.get(key)
            if value is not None:
                refs.append(
                    StreamRef(
                        key=key,
                        role=role,
                        unit=self._units.get(key),
                        unit_source=(
                            UNIT_SOURCE_DATASET if self._units.get(key) else UNIT_SOURCE_UNKNOWN
                        ),
                        mapping_basis=(
                            "source_name_convention"
                            if key in LEROBOT_ROLE_BY_NAME
                            else "declared_feature_name"
                        ),
                        payload_ref=batch.data_path,
                        delivery=DELIVERED,
                        delivery_reason="value passed the declared numeric contract",
                        inspection_basis="numeric_values",
                    )
                )
            elif problem:
                refs.append(
                    StreamRef(
                        key=key,
                        role=role,
                        unit=None,
                        unit_source=UNIT_SOURCE_UNKNOWN,
                        mapping_basis="declared_feature_name",
                        payload_ref=batch.data_path,
                        delivery=UNAVAILABLE,
                        delivery_reason=problem,
                        inspection_basis="numeric_values",
                    )
                )
            else:
                refs.append(
                    StreamRef(
                        key=key,
                        role=role,
                        unit=None,
                        unit_source=UNIT_SOURCE_UNKNOWN,
                        mapping_basis="declared_feature_name",
                        payload_ref=None,
                        delivery=NOT_PRESENT,
                        delivery_reason="column absent from the data parquet",
                        inspection_basis="file_presence",
                    )
                )
        return tuple(refs)

    def _absences(self) -> tuple[Absence, ...]:
        absent = []
        if self._depth_keys:
            absent.append(
                Absence(
                    ROLE_DEPTH,
                    f"dataset declares depth stream(s) {list(self._depth_keys)} but this reader "
                    "does not decode them: no depth scale or calibration is available",
                )
            )
        else:
            absent.append(
                Absence(
                    ROLE_DEPTH,
                    "source declares no depth stream; depth is not inferred from video",
                )
            )
        absent.append(
            Absence(
                ROLE_POINTS,
                "no depth stream and no camera calibration in source; "
                "metric 3D is not synthesised from monocular video",
            )
        )
        absent.append(
            Absence(
                "calibration",
                "dataset metadata declares no camera intrinsics or extrinsics",
            )
        )
        return tuple(absent)

    def _coverage(self, batch: EpisodeBatch, delivered: dict[str, int]) -> Coverage:
        """Episode coverage over every declared video stream, for this observation.

        ``delivered`` is the service's own per-stream count of payloads handed to the
        consumer, including the observation being built. It is the single source for
        ``yielded_frames``/``delivered_complete``; the adapter's counters only supply
        the decoded snapshot and the failure record.

        No video modality yields ``complete=None`` with scope ``not_applicable``: an
        empty set must not be reported as "all video verified".
        """
        if not batch.progress:
            return Coverage(
                "not_applicable",
                (),
                None,
                "source declares no video modality; episode video coverage does not apply",
            )
        streams = tuple(
            StreamCoverage(
                key=item.key,
                expected_frames=item.expected_frames,
                decoded_frames=item.decoded_frames,
                yielded_frames=delivered.get(item.key, 0),
                complete=item.complete,
                delivered_complete=delivered.get(item.key, 0) >= item.expected_frames,
                failed_at_frame=item.failed_at_frame,
                failure_reason=item.failure_reason,
            )
            for item in batch.progress
        )
        complete = all(item.complete for item in streams)
        delivered_complete = all(item.delivered_complete for item in streams)
        if complete:
            reason = "every declared video stream reached the end of the episode"
        elif delivered_complete:
            reason = "decoding was bounded by the request; every requested frame was delivered"
        else:
            reason = "at least one declared video stream is incomplete or failed"
        return Coverage("episode", streams, complete, reason, delivered_complete)

    def iter_observations(
        self,
        *,
        limit: int | None = None,
        episode: int | None = None,
        chunk_size: int | None = None,
    ) -> Iterator[Observation]:
        size = 16 if chunk_size is None else chunk_size
        if size <= 0:
            raise ValueError("chunk_size must be positive")
        if limit is not None and limit <= 0:
            raise ValueError("limit must be positive")
        records = (
            (self.dataset.episode(episode),) if episode is not None else self.dataset.episodes()
        )
        delivered = 0
        absences = self._absences()
        info_path = str(self.root / "meta" / "info.json")
        for record in records:
            # The remaining budget is handed to the adapter before it decodes, so a
            # request for N observations cannot trigger a whole extra batch.
            remaining = None if limit is None else limit - delivered
            if remaining is not None and remaining <= 0:
                return
            # Delivered counts are per episode and per stream, so they restart here.
            delivered_per_stream = dict.fromkeys(self._video_keys, 0)
            for batch in self.dataset.iter_episode_batches(
                record.episode_index, chunk_size=size, max_frames=remaining
            ):
                sources = (batch.data_path, *sorted(batch.video_paths.values()), info_path)
                for image_index in range(batch.read_frames):
                    if limit is not None and delivered >= limit:
                        return
                    streams = self._stream_refs(batch, image_index)
                    images = {
                        key: value[image_index]
                        for key, value in batch.images.items()
                        if image_index < value.shape[0]
                    }
                    # Count what this observation actually carries before reporting it,
                    # so yielded_frames includes the current one.
                    for key in images:
                        delivered_per_stream[key] = delivered_per_stream.get(key, 0) + 1
                    coverage = self._coverage(batch, delivered_per_stream)
                    state = {
                        key: np.asarray(value[image_index])
                        for key, value in batch.numeric.items()
                        if self._roles.get(key) == ROLE_STATE
                    }
                    action = {
                        key: np.asarray(value[image_index])
                        for key, value in batch.numeric.items()
                        if self._roles.get(key) == ROLE_ACTION
                    }
                    yield Observation(
                        source_kind=self.kind,
                        source_id=self.root.name,
                        observation_id=(
                            f"lerobot:{self.root.name}:"
                            f"ep{record.episode_index}:f{int(batch.frame_index[image_index])}"
                        ),
                        episode_index=record.episode_index,
                        frame_index=int(batch.frame_index[image_index]),
                        sequence_id=int(batch.frame_index[image_index]),
                        time=TimeBase(
                            clock_domain=self.dataset.clock_domain,
                            unit=self.dataset.timestamp_unit,
                            value=float(batch.timestamp_s[image_index]),
                            original_text=None,
                            episode_time_s=float(batch.timestamp_s[image_index]),
                            video_offset_s={
                                key: float(values[image_index])
                                for key, values in batch.video_offsets_s.items()
                                if image_index < values.shape[0]
                            },
                        ),
                        quality=_quality_from_streams(streams, SCOPE_LEROBOT),
                        streams=streams,
                        absent=absences,
                        coverage=coverage,
                        identity_basis=LEROBOT_IDENTITY_BASIS,
                        provenance=ProcessingProvenance(
                            software=__version__,
                            source_kind=self.kind,
                            source_root=str(self.root),
                            source_files=sources,
                            parameters={
                                "episode_index": record.episode_index,
                                "chunk_size": size,
                                "batch_frame_offset": int(batch.start_frame),
                                "episode_frames_expected": batch.expected_frames,
                                "episode_budget_frames": batch.budget_frames,
                                "tasks": list(record.tasks),
                            },
                        ),
                        images=images,
                        state=state,
                        action=action,
                        depth=None,
                        points_m=None,
                        colors_rgb=None,
                        calibration_id=None,
                        frame_id=None,
                        geometry_source=None,
                        stream_identity=dict(self._roles),
                    )
                    delivered += 1
                # Stop before pulling the next batch: otherwise a satisfied limit
                # would still trigger another bounded decode.
                if limit is not None and delivered >= limit:
                    return


def open_source(
    kind: str,
    root: str | Path,
    *,
    config: PipelineConfig | str | Path | None = None,
) -> TumRGBDService | LeRobotV3Service:
    """Open a read-only observation source by explicit kind.

    ``config`` is required for TUM RGB-D (camera model and thresholds) and is
    rejected for LeRobot v3, which carries its own metadata.
    """
    if kind == SOURCE_TUM_RGBD:
        if config is None:
            raise ValueError("tum_rgbd requires a pipeline config (PipelineConfig or a YAML path)")
        resolved = config if isinstance(config, PipelineConfig) else _load_pipeline_config(config)
        return TumRGBDService(root, resolved)
    if kind == SOURCE_LEROBOT_V3:
        if config is not None:
            raise ValueError("lerobot_v3 does not take a pipeline config")
        return LeRobotV3Service(root)
    if kind == SOURCE_OBSERVATION_BUNDLE:
        if config is not None:
            raise ValueError("observation_bundle uses retained geometry metadata, not a new config")
        from embodiedsense.api.bundle_service import BundleService

        return BundleService(root)
    raise ValueError(
        f"unknown source kind {kind!r}; expected {SOURCE_TUM_RGBD!r}, "
        f"{SOURCE_LEROBOT_V3!r} or {SOURCE_OBSERVATION_BUNDLE!r}"
    )


def _load_pipeline_config(path: str | Path) -> PipelineConfig:
    from embodiedsense.core.config import load_config

    return load_config(path)


__all__ = [
    "ROLE_ACTION",
    "ROLE_AUX",
    "ROLE_COLORS",
    "ROLE_DEPTH",
    "ROLE_IMAGE",
    "ROLE_POINTS",
    "ROLE_STATE",
    "SOURCE_LEROBOT_V3",
    "SOURCE_TUM_RGBD",
    "SOURCE_OBSERVATION_BUNDLE",
    "Absence",
    "LeRobotV3Service",
    "Observation",
    "ProcessingProvenance",
    "Quality",
    "SourceCapabilities",
    "StreamRef",
    "TimeBase",
    "TumRGBDService",
    "open_source",
]
