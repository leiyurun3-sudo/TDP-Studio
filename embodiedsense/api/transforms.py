"""Explicit static coordinate trees; no pose estimation, SLAM, or world mapping."""

from collections import deque
from dataclasses import dataclass

import numpy as np

from embodiedsense.api.geometry import RoiPoints
from embodiedsense.processing.spatial import transform_points


def _frame(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{name} must be a nonempty frame name without surrounding whitespace")
    return value


def _readonly_snapshot(array: np.ndarray) -> np.ndarray:
    """Immutable bytes backing prevents both source edits and write-flag re-enabling."""
    contiguous = np.ascontiguousarray(array)
    if contiguous.dtype.hasobject:
        raise ValueError("coordinate arrays must not contain Python objects")
    return np.frombuffer(contiguous.tobytes(), dtype=contiguous.dtype).reshape(contiguous.shape)


@dataclass(frozen=True, eq=False)
class TransformSpec:
    """Proper rigid matrix mapping source points into target, translation in metres."""

    source_frame: str
    target_frame: str
    matrix4x4: np.ndarray
    basis: str

    def __post_init__(self):
        _frame(self.source_frame, "source_frame")
        _frame(self.target_frame, "target_frame")
        if not isinstance(self.basis, str) or not self.basis.strip():
            raise ValueError(
                "transform basis must explicitly describe calibration or external input"
            )
        try:
            matrix = np.asarray(self.matrix4x4, dtype=np.float64)
        except (ValueError, TypeError, OverflowError) as error:
            raise ValueError("transform matrix must contain numeric finite 4x4 values") from error
        transform_points(np.empty((0, 3), dtype=np.float64), matrix)
        if self.source_frame == self.target_frame and not np.allclose(matrix, np.eye(4)):
            raise ValueError("a same-frame transform must be identity")
        object.__setattr__(self, "matrix4x4", _readonly_snapshot(matrix))


class CoordinateGraph:
    """Bounded static child-to-parent forest; existing parents never get overwritten."""

    def __init__(self, max_frames: int = 64):
        if isinstance(max_frames, bool) or not isinstance(max_frames, int) or max_frames < 1:
            raise ValueError("max_frames must be a positive integer")
        self.max_frames = max_frames
        self._parents: dict[str, TransformSpec] = {}
        self._frames: set[str] = set()

    def set_transform(self, spec: TransformSpec) -> None:
        if not isinstance(spec, TransformSpec):
            raise ValueError("set_transform requires a validated TransformSpec")
        source, target = spec.source_frame, spec.target_frame
        if source == target:
            raise ValueError("self-edge would create a coordinate cycle")
        if source in self._parents:
            raise ValueError(f"frame {source!r} already has a parent; replacement is not implicit")
        if len(self._frames | {source, target}) > self.max_frames:
            raise ValueError("coordinate graph frame capacity exceeded")
        ancestor = target
        while True:
            if ancestor == source:
                raise ValueError("transform would create a coordinate cycle")
            parent = self._parents.get(ancestor)
            if parent is None:
                break
            ancestor = parent.target_frame
        self._parents[source] = spec
        self._frames.update((source, target))

    def resolve(self, source: str, target: str) -> TransformSpec:
        """BFS over forward/inverse edges; composition is next_matrix @ accumulated."""
        _frame(source, "source")
        _frame(target, "target")
        if source == target:
            # Mathematical identity needs no estimated pose or graph registration.
            return TransformSpec(source, target, np.eye(4), "identity")
        if source not in self._frames or target not in self._frames:
            raise ValueError(f"no coordinate path from {source!r} to {target!r}: unknown frame")
        neighbors: dict[str, list[tuple[str, np.ndarray, str]]] = {
            frame: [] for frame in self._frames
        }
        for spec in self._parents.values():
            matrix = spec.matrix4x4
            inverse = np.eye(4)
            inverse[:3, :3] = matrix[:3, :3].T
            inverse[:3, 3] = -matrix[:3, :3].T @ matrix[:3, 3]
            evidence = f"{spec.source_frame}->{spec.target_frame}: {spec.basis}"
            neighbors[spec.source_frame].append((spec.target_frame, matrix, evidence))
            neighbors[spec.target_frame].append(
                (spec.source_frame, inverse, f"inverse({evidence})")
            )
        queue = deque([(source, np.eye(4), ())])
        visited = {source}
        while queue:
            current, accumulated, evidence = queue.popleft()
            for next_frame, edge, basis in neighbors[current]:
                if next_frame in visited:
                    continue
                with np.errstate(over="ignore", invalid="ignore"):
                    combined = edge @ accumulated
                combined_basis = (*evidence, basis)
                if next_frame == target:
                    return TransformSpec(
                        source, target, combined, "composed: " + " | ".join(combined_basis)
                    )
                visited.add(next_frame)
                queue.append((next_frame, combined, combined_basis))
        raise ValueError(f"no coordinate path from {source!r} to {target!r}: disconnected frames")


@dataclass(frozen=True, eq=False)
class TransformedRoiPoints:
    pixel_bounds: tuple[int, int, int, int]
    pixels_uv: np.ndarray
    pixel_indices: np.ndarray
    points_m: np.ndarray
    source_frame: str
    target_frame: str
    unit: str
    status: str
    reason: str | None
    transform_basis: str
    matrix4x4: np.ndarray


def transform_roi(result: RoiPoints, spec: TransformSpec) -> TransformedRoiPoints:
    """Convert available metric points while preserving original pixel identity/status.

    Empty or unavailable geometry stays empty with its original status/reason.
    A named target called 'world' does not establish localization or build a map.
    """
    if not isinstance(result, RoiPoints) or not isinstance(spec, TransformSpec):
        raise ValueError("transform_roi requires RoiPoints and TransformSpec")
    if result.frame_id != spec.source_frame:
        raise ValueError(
            f"ROI frame {result.frame_id!r} does not match transform source {spec.source_frame!r}"
        )
    if result.unit != "metre":
        raise ValueError("ROI points must declare unit 'metre'; units are not guessed")
    with np.errstate(over="ignore", invalid="ignore"):
        points = transform_points(result.points_m, spec.matrix4x4)
    if not np.isfinite(points).all():
        raise ValueError("transformed points overflowed finite metric coordinates")
    pixels, indices = np.asarray(result.pixels_uv), np.asarray(result.pixel_indices)
    if pixels.shape != (len(points), 2) or indices.shape != (len(points),):
        raise ValueError("ROI pixel identities must have one row/index per 3D point")
    if pixels.dtype.kind not in "iu" or indices.dtype.kind not in "iu":
        raise ValueError("ROI pixel identities must be integer arrays")
    return TransformedRoiPoints(
        pixel_bounds=tuple(result.pixel_bounds),
        pixels_uv=_readonly_snapshot(pixels),
        pixel_indices=_readonly_snapshot(indices),
        points_m=_readonly_snapshot(points),
        source_frame=spec.source_frame,
        target_frame=spec.target_frame,
        unit=result.unit,
        status=result.status,
        reason=result.reason,
        transform_basis=spec.basis,
        matrix4x4=_readonly_snapshot(spec.matrix4x4),
    )
