"""Bounded queries in registered camera pixels, not object or safety inference."""

from dataclasses import dataclass

import numpy as np

from embodiedsense.core.config import PipelineConfig


@dataclass(frozen=True)
class GeometryMetadata:
    width: int
    height: int
    fx: float
    fy: float
    cx: float
    cy: float
    depth_scale: float
    frame_id: str
    calibration_id: str
    model: str
    valid_depth_range_m: tuple[float, float]
    source: str = "project_config"
    calibration_basis: str = "user_supplied_config; accuracy_not_verified"
    metric_unit: str = "metre"
    depth_unit: str = "uint16_counts"
    sampling_stride: int = 1


@dataclass(frozen=True)
class PixelResult:
    pixel: tuple[int, int]
    pixel_index: int | None
    point_m: tuple[float, float, float] | None
    frame_id: str
    unit: str
    status: str
    reason: str | None = None


@dataclass(frozen=True)
class RoiPoints:
    pixel_bounds: tuple[int, int, int, int]
    pixels_uv: np.ndarray
    pixel_indices: np.ndarray
    points_m: np.ndarray
    frame_id: str
    unit: str
    status: str
    reason: str | None = None


@dataclass(frozen=True)
class RoiExtent:
    pixel_bounds: tuple[int, int, int, int]
    points_total: int
    points_valid: int
    valid_fraction: float | None
    min_m: tuple[float, float, float] | None
    max_m: tuple[float, float, float] | None
    span_m: tuple[float, float, float] | None
    centroid_m: tuple[float, float, float] | None
    frame_id: str
    unit: str
    status: str
    reason: str | None = None


def _readonly(array):
    array.setflags(write=False)
    return array


class GeometryHandle:
    """Queries use full-resolution depth, independent of pipeline point-cloud stride.

    Coordinates are (u,v)=(column,row). Bounds are (x,y,width,height), half-open.
    Depth is copied once to keep queries stable when a consumer mutates its arrays.
    The mask only checks numerical depth validity; it does not detect registration
    residuals, surfaces, outliers or obstacles. No world-frame transform is implied.
    """

    def __init__(self, depth: np.ndarray, config: PipelineConfig):
        camera = config.camera
        if depth.shape != (camera.height, camera.width) or depth.dtype != np.uint16:
            raise ValueError("Geometry requires calibrated uint16 registered depth")
        basis = (
            "approximate_registered_ros_default"
            if camera.calibration_id == "tum_registered_ros_default"
            else "user_supplied_config; accuracy_not_verified"
        )
        self.metadata = GeometryMetadata(
            camera.width,
            camera.height,
            camera.fx,
            camera.fy,
            camera.cx,
            camera.cy,
            camera.depth_scale,
            camera.frame_id,
            camera.calibration_id,
            camera.model,
            (config.min_depth_m, config.max_depth_m),
            calibration_basis=basis,
        )
        self._depth = _readonly(depth.copy())

    def _valid(self, depth):
        low, high = self.metadata.valid_depth_range_m
        z = depth.astype(np.float64) / self.metadata.depth_scale
        return (depth != 0) & np.isfinite(z) & (z >= low) & (z <= high)

    @property
    def valid_mask(self) -> np.ndarray:
        """Numerical-depth mask in full original image resolution, not reliability."""
        return _readonly(self._valid(self._depth))

    def pixel_to_point(self, u: int, v: int) -> PixelResult:
        meta = self.metadata
        if not self._integers(u, v):
            raise ValueError("Pixel coordinates must be integers, not booleans")
        if not (0 <= u < meta.width and 0 <= v < meta.height):
            return PixelResult((u, v), None, None, meta.frame_id, "metre", "OUT_OF_BOUNDS")
        raw = int(self._depth[v, u])
        index = v * meta.width + u
        if raw == 0:
            return PixelResult((u, v), index, None, meta.frame_id, "metre", "NO_DEPTH")
        z = raw / meta.depth_scale
        if not meta.valid_depth_range_m[0] <= z <= meta.valid_depth_range_m[1]:
            return PixelResult((u, v), index, None, meta.frame_id, "metre", "FILTERED")
        point = ((u - meta.cx) * z / meta.fx, (v - meta.cy) * z / meta.fy, z)
        return PixelResult((u, v), index, point, meta.frame_id, "metre", "OK")

    @staticmethod
    def _integers(*values):
        return all(
            isinstance(v, (int, np.integer)) and not isinstance(v, (bool, np.bool_)) for v in values
        )

    def roi_points(self, x: int, y: int, w: int, h: int) -> RoiPoints:
        if not self._integers(x, y, w, h):
            raise ValueError("ROI bounds must be integers, not booleans")
        meta = self.metadata
        bounds = (x, y, w, h)
        empty_pixels = _readonly(np.empty((0, 2), dtype=np.int64))
        empty_indices = _readonly(np.empty(0, dtype=np.int64))
        empty_points = _readonly(np.empty((0, 3), dtype=np.float64))
        status, reason = "OK", None
        if w < 0 or h < 0:
            status, reason = "INVALID_ROI", "negative ROI dimensions"
        elif x < 0 or y < 0 or x + w > meta.width or y + h > meta.height:
            status, reason = "OUT_OF_BOUNDS", "ROI is outside original image; not clipped"
        elif w == 0 or h == 0:
            status, reason = "EMPTY_ROI", "zero-area ROI"
        if status != "OK":
            return RoiPoints(
                bounds,
                empty_pixels,
                empty_indices,
                empty_points,
                meta.frame_id,
                "metre",
                status,
                reason,
            )
        depth = self._depth[y : y + h, x : x + w]
        valid = self._valid(depth)
        local_v, local_u = np.nonzero(valid)
        u, v = local_u + x, local_v + y
        z = depth[valid].astype(np.float64) / meta.depth_scale
        points = np.column_stack(((u - meta.cx) * z / meta.fx, (v - meta.cy) * z / meta.fy, z))
        if not len(points):
            status, reason = "NO_VALID_POINTS", "ROI contains no depth in configured range"
        return RoiPoints(
            bounds,
            _readonly(np.column_stack((u, v))),
            _readonly(v * meta.width + u),
            _readonly(points),
            meta.frame_id,
            "metre",
            status,
            reason,
        )

    def roi_extent(self, x: int, y: int, w: int, h: int) -> RoiExtent:
        result = self.roi_points(x, y, w, h)
        evaluated = result.status in ("OK", "NO_VALID_POINTS")
        total = w * h if evaluated else 0
        count = len(result.points_m)
        low = high = span = centroid = None
        if count:
            low_array, high_array = result.points_m.min(axis=0), result.points_m.max(axis=0)
            low, high = tuple(low_array), tuple(high_array)
            span, centroid = tuple(high_array - low_array), tuple(result.points_m.mean(axis=0))
        return RoiExtent(
            result.pixel_bounds,
            total,
            count,
            count / total if total else None,
            low,
            high,
            span,
            centroid,
            result.frame_id,
            result.unit,
            result.status,
            result.reason,
        )
