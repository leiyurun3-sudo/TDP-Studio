"""Explicit metric cloud recipes; deterministic lineage, never in-place source repair."""

import hashlib
import io
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from embodiedsense import __version__
from embodiedsense.api.transforms import TransformSpec
from embodiedsense.processing.spatial import transform_points

SCHEMA = "embodiedsense.cloud-recipe.v1"


def _snapshot(array):
    array = np.ascontiguousarray(array)
    if array.dtype.hasobject:
        raise ValueError("Object arrays are not cloud payloads")
    return np.frombuffer(array.tobytes(), dtype=array.dtype).reshape(array.shape)


def _vector(value, name):
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 3
        or any(type(v) not in (int, float) or not math.isfinite(v) for v in value)
    ):
        raise ValueError(f"{name} requires three finite numbers")
    return np.array(value, dtype=np.float64)


def validate_recipe(value):
    if not isinstance(value, dict) or set(value) - {
        "schema",
        "voxel_size_m",
        "min_m",
        "max_m",
        "transform",
    }:
        raise ValueError("Unknown cloud recipe fields")
    recipe = json.loads(json.dumps(value, allow_nan=False))
    if recipe.get("schema", SCHEMA) != SCHEMA:
        raise ValueError("Unsupported cloud recipe schema")
    recipe["schema"] = SCHEMA
    size = recipe.get("voxel_size_m")
    if size is not None and (
        type(size) not in (int, float) or not math.isfinite(size) or size <= 0
    ):
        raise ValueError("voxel_size_m must be positive and finite")
    low, high = recipe.get("min_m"), recipe.get("max_m")
    if (low is None) != (high is None):
        raise ValueError("Crop requires both min_m and max_m")
    if low is not None and np.any(_vector(low, "min_m") > _vector(high, "max_m")):
        raise ValueError("Crop minimum exceeds maximum")
    transform = recipe.get("transform")
    if transform is not None:
        if not isinstance(transform, dict) or set(transform) != {
            "source_frame",
            "target_frame",
            "matrix4x4",
            "basis",
        }:
            raise ValueError("Transform needs explicit frames, matrix and basis")
        TransformSpec(**transform)
    return recipe


@dataclass(frozen=True)
class ProcessedCloud:
    points_m: np.ndarray
    source_indices: np.ndarray
    colors_rgb: np.ndarray | None
    intensity: np.ndarray | None
    normals: np.ndarray | None
    metadata: dict
    source_attributes: dict = field(default_factory=dict)


def process_cloud(asset, recipe, *, checkpoint=None):
    recipe = validate_recipe(recipe)
    if checkpoint:
        checkpoint()
    if asset.points_m is None:
        raise ValueError("Metric processing requires an explicit source unit and unit basis")
    source = np.asarray(asset.points_m)
    mask = np.asarray(asset.valid_mask)
    if source.ndim != 2 or source.shape[1] != 3 or mask.shape != (len(source),):
        raise ValueError("Invalid cloud point/mask shapes")
    if mask.dtype != np.bool_ or len(source) > 2_000_000:
        raise ValueError("Invalid mask type or cloud exceeds two-million-point budget")
    indexes = np.flatnonzero(mask)
    points = source[indexes].astype(np.float64)
    if not np.isfinite(points).all():
        raise ValueError("Valid cloud mask includes nonfinite coordinates")
    frame = asset.metadata.get("frame_id")
    if not isinstance(frame, str) or not frame:
        raise ValueError("Processing requires an explicit source coordinate-frame identifier")
    transform = recipe.get("transform")
    rotation = None
    if transform is not None:
        spec = TransformSpec(**transform)
        if spec.source_frame != frame:
            raise ValueError("Transform source frame differs from cloud source frame")
        points = transform_points(points, spec.matrix4x4)
        rotation = spec.matrix4x4[:3, :3]
        frame = spec.target_frame
    if checkpoint:
        checkpoint()
    before_crop = len(points)
    if recipe.get("min_m") is not None:
        keep = np.all(
            (points >= _vector(recipe["min_m"], "min_m"))
            & (points <= _vector(recipe["max_m"], "max_m")),
            axis=1,
        )
        points, indexes = points[keep], indexes[keep]
    before_voxel = len(points)
    size = recipe.get("voxel_size_m")
    if size is not None and len(points):
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            cells = np.floor(points / size)
        if not np.isfinite(cells).all() or np.any(np.abs(cells) >= 2**63):
            raise ValueError("Voxel coordinates exceed safe integer range")
        _, first = np.unique(cells.astype(np.int64), axis=0, return_index=True)
        first.sort()  # First original point, not a centroid; retain stable input order.
        points, indexes = points[first], indexes[first]
    if checkpoint:
        checkpoint()

    def selected(name):
        values = getattr(asset, name)
        if values is None:
            return None
        if len(values) != len(source):
            raise ValueError(f"Cloud {name} is not aligned with original rows")
        result = np.asarray(values)[indexes]
        if name == "normals" and rotation is not None:
            result = result @ rotation.T
        return _snapshot(result)

    canonical = json.dumps(recipe, sort_keys=True, separators=(",", ":"), allow_nan=False)
    metadata = {
        "schema": "embodiedsense.processed-cloud.v1",
        "software": __version__,
        "unit": "metre",
        "frame_id": frame,
        "capture_time": None,
        "source": dict(asset.metadata),
        "recipe": recipe,
        "recipe_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
        "stage_order": [
            "explicit_unit_conversion",
            "finite_xyz",
            "rigid_transform",
            "crop",
            "voxel",
        ],
        "input_points": len(source),
        "finite_points": int(mask.sum()),
        "removed_nonfinite": int((~mask).sum()),
        "removed_crop": before_crop - before_voxel,
        "removed_voxel": before_voxel - len(points),
        "output_points": len(points),
        "voxel_representative": "first_original_point_not_centroid",
        "lineage": "source_indices map each output row to its original input row",
        "scope": "geometric selection, not denoising proof, recognition or collision safety",
        "source_attributes_basis": (
            "selected original field values; not transformed or reinterpreted"
        ),
        "source_topology_not_copied": list(getattr(asset, "topology", {})),
    }
    extras = {}
    for key, value in getattr(asset, "attributes", {}).items():
        if not isinstance(key, str) or not key or len(value) != len(source):
            raise ValueError("Cloud extra attributes must be named and aligned to original rows")
        extras[key] = _snapshot(np.asarray(value)[indexes])
    return ProcessedCloud(
        _snapshot(points),
        _snapshot(indexes.astype(np.int64)),
        selected("colors_rgb"),
        selected("intensity"),
        selected("normals"),
        metadata,
        extras,
    )


def write_processed_cloud(cloud, output, *, checkpoint=None):
    requested = Path(output).absolute()
    root = requested.resolve()
    source = Path(cloud.metadata["source"]["source_path"]).resolve()
    if root != requested or root.is_relative_to(source.parent):
        raise ValueError("Processed output must not alias a directory or enter the original source")
    if checkpoint:
        checkpoint()
    root.mkdir(parents=True, exist_ok=False)
    manifest = dict(cloud.metadata, complete=False)
    manifest_path = root / "manifest.json"
    try:
        payload = {"points_m": cloud.points_m, "source_indices": cloud.source_indices}
        for name in ("colors_rgb", "intensity", "normals"):
            value = getattr(cloud, name)
            if value is not None:
                payload[name] = value
        attribute_map = {}
        for index, (name, value) in enumerate(sorted(cloud.source_attributes.items())):
            key = f"source_attribute_{index:06d}"
            payload[key] = value
            attribute_map[key] = {"source_field": name, "unit": None}
        manifest["source_attribute_map"] = attribute_map
        from embodiedsense.api.export import _encoded_array_bytes

        if (
            len(payload) > 1024
            or sum(_encoded_array_bytes(a) for a in payload.values()) > 256 * 1024 * 1024
        ):
            raise ValueError("Processed NPZ exceeds the shared 256 MiB encoded allocation budget")
        np.savez_compressed(root / "cloud.npz", **payload)
        fields = [(name, "<f8") for name in ("x", "y", "z")]
        properties = ["property double " + name for name in ("x", "y", "z")]
        if cloud.colors_rgb is not None:
            fields += [(name, "u1") for name in ("red", "green", "blue")]
            properties += ["property uchar " + name for name in ("red", "green", "blue")]
        rows = np.empty(len(cloud.points_m), dtype=fields)
        for column, name in enumerate(("x", "y", "z")):
            rows[name] = cloud.points_m[:, column]
        if cloud.colors_rgb is not None:
            for column, name in enumerate(("red", "green", "blue")):
                rows[name] = cloud.colors_rgb[:, column]
        with (root / "cloud.ply").open("xb") as stream:
            header = [
                "ply",
                "format binary_little_endian 1.0",
                "comment coordinates_in_metres",
                f"element vertex {len(rows)}",
                *properties,
                "end_header",
                "",
            ]
            stream.write("\n".join(header).encode("ascii"))
            stream.write(rows.tobytes())
        if checkpoint:
            checkpoint()
        manifest["files"] = {}
        for name in ("cloud.npz", "cloud.ply"):
            with (root / name).open("rb") as stream:
                manifest["files"][name] = hashlib.file_digest(stream, "sha256").hexdigest()
        manifest["ply_fields"] = "xyz plus rgb if present; full intensity/normals/lineage in NPZ"
        manifest["complete"] = True
    except BaseException as error:
        manifest["failure"] = {"type": type(error).__name__, "message": str(error)}
        raise
    finally:
        manifest_path.write_text(
            json.dumps(manifest, allow_nan=False, indent=2) + "\n", encoding="utf-8"
        )
    return manifest


def verify_processed_cloud(path):
    """Verify a portable processed delivery without consulting or modifying its source."""
    from embodiedsense.api.export import _check_payload_budget, _contained_file, _json_value
    from embodiedsense.pointcloud import _ply

    root = Path(path).resolve()
    with _contained_file(root, "manifest.json").open("rb") as stream:
        text = stream.read(8 * 1024 * 1024 + 1)
    if len(text) > 8 * 1024 * 1024:
        raise ValueError("Processed manifest exceeds metadata budget")
    manifest = _json_value(text.decode("utf-8"))
    if (
        manifest.get("schema") != "embodiedsense.processed-cloud.v1"
        or manifest.get("complete") is not True
        or manifest.get("unit") != "metre"
        or type(manifest.get("output_points")) is not int
        or not 0 <= manifest["output_points"] <= 2_000_000
        or type(manifest.get("input_points")) is not int
        or not 0 <= manifest["input_points"] <= 2_000_000
        or not isinstance(manifest.get("frame_id"), str)
        or not manifest["frame_id"]
        or set(manifest.get("files", {})) != {"cloud.npz", "cloud.ply"}
    ):
        raise ValueError("Unsupported or incomplete processed cloud")
    recipe = validate_recipe(manifest["recipe"])
    canonical = json.dumps(recipe, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if hashlib.sha256(canonical.encode()).hexdigest() != manifest["recipe_sha256"]:
        raise ValueError("Recipe digest mismatch")
    snapshots = {}
    for name, expected in manifest["files"].items():
        with _contained_file(root, name).open("rb") as stream:
            data = stream.read(256 * 1024 * 1024 + 1)
        if len(data) > 256 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("Processed payload budget or checksum mismatch")
        snapshots[name] = data
    _check_payload_budget(snapshots["cloud.npz"])
    count = manifest["output_points"]
    attribute_map = manifest.get("source_attribute_map", {})
    if not isinstance(attribute_map, dict) or len(attribute_map) > 1024:
        raise ValueError("Invalid extra-attribute map")
    for key, descriptor in attribute_map.items():
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"source_attribute_[0-9]{6}", key)
            or not isinstance(descriptor, dict)
            or not isinstance(descriptor.get("source_field"), str)
            or not descriptor["source_field"]
            or descriptor.get("unit") is not None
        ):
            raise ValueError("Invalid original-attribute descriptor")
    with np.load(io.BytesIO(snapshots["cloud.npz"]), allow_pickle=False) as arrays:
        if len(arrays.files) != len(set(arrays.files)):
            raise ValueError("Duplicate NPZ array keys")
        allowed = {"points_m", "source_indices", "colors_rgb", "intensity", "normals"}
        if set(arrays.files) - allowed != set(attribute_map):
            raise ValueError("Extra attributes differ from manifest mapping")
        points, indexes = arrays["points_m"], arrays["source_indices"]
        if points.shape != (count, 3) or points.dtype.kind != "f" or not np.isfinite(points).all():
            raise ValueError("Invalid metric point array")
        if (
            indexes.shape != (count,)
            or indexes.dtype.kind not in "iu"
            or np.any(indexes < 0)
            or np.any(indexes >= manifest["input_points"])
            or len(np.unique(indexes)) != count
        ):
            raise ValueError("Invalid original-row lineage")
        for key in arrays.files:
            array = arrays[key]
            if array.dtype.hasobject or array.ndim < 1 or array.shape[0] != count:
                raise ValueError("Array is not aligned to processed points")
            if key in {"colors_rgb", "normals"} and array.shape != (count, 3):
                raise ValueError("Invalid color or normal shape")
            if key == "colors_rgb" and array.dtype != np.uint8:
                raise ValueError("RGB colors must be uint8")
        (ply_points, ply_colors, _, _), _ = _ply(snapshots["cloud.ply"], 2_000_000)
        if not np.array_equal(ply_points, points):
            raise ValueError("PLY and NPZ point arrays disagree")
        expected_colors = arrays["colors_rgb"] if "colors_rgb" in arrays.files else None
        if (ply_colors is None) != (expected_colors is None) or (
            ply_colors is not None and not np.array_equal(ply_colors, expected_colors)
        ):
            raise ValueError("PLY and NPZ colors disagree")
    return {
        "schema": manifest["schema"],
        "verified": True,
        "count": count,
        "scope": "payload integrity and row lineage, not authenticity or safety",
    }
