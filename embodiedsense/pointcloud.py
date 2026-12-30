"""Bounded, CPU-only ingestion of point assets; no invented sensor time or calibration."""

from __future__ import annotations

import hashlib
import io
import json
from array import array as array_buffer
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

_TYPES = {
    "char": "i1",
    "int8": "i1",
    "uchar": "u1",
    "uint8": "u1",
    "short": "i2",
    "int16": "i2",
    "ushort": "u2",
    "uint16": "u2",
    "int": "i4",
    "int32": "i4",
    "uint": "u4",
    "uint32": "u4",
    "float": "f4",
    "float32": "f4",
    "double": "f8",
    "float64": "f8",
}
_MAX_LINE = 65536
_MAX_HEADER = 65536


@dataclass(frozen=True)
class CloudAsset:
    points_source: np.ndarray
    valid_mask: np.ndarray
    source_indices: np.ndarray
    points_m: np.ndarray | None
    colors_rgb: np.ndarray | None
    normals: np.ndarray | None
    intensity: np.ndarray | None
    metadata: dict
    attributes: dict[str, np.ndarray] = field(default_factory=dict)
    topology: dict[str, np.ndarray] = field(default_factory=dict)


def _readonly(array):
    array = np.ascontiguousarray(array)
    return np.frombuffer(array.tobytes(), dtype=array.dtype).reshape(array.shape)


def _line(stream):
    value = stream.readline(_MAX_LINE + 1)
    if len(value) > _MAX_LINE:
        raise ValueError("line exceeds 65536 bytes")
    try:
        return value.decode("ascii").strip()
    except UnicodeDecodeError as exc:
        raise ValueError("non-ASCII header or text data") from exc


def _count(value, maximum, label):
    if not value.isascii() or not value.isdecimal():
        raise ValueError(f"invalid {label}")
    result = int(value)
    if result > maximum:
        raise ValueError(f"{label} exceeds limit {maximum}")
    return result


def _number(token, dtype):
    dtype = np.dtype(dtype)
    if dtype.kind in "iu":
        try:
            value = int(token, 10)
        except ValueError as exc:
            raise ValueError("integer field is not an integer") from exc
        bounds = np.iinfo(dtype)
        if not bounds.min <= value <= bounds.max:
            raise ValueError("integer field out of range")
        return value
    value = float(token)
    if np.isfinite(value) and abs(value) > np.finfo(dtype).max:
        raise ValueError("floating field out of range")
    return value


def _attributes(columns):
    if not all(name in columns for name in ("x", "y", "z")):
        raise ValueError("missing x/y/z coordinates")
    for name in ("x", "y", "z"):
        if columns[name].ndim != 1:
            raise ValueError("coordinate COUNT must be 1")
    xyz = np.column_stack([columns[name] for name in ("x", "y", "z")]).astype("f8")
    rgb = None
    if all(name in columns for name in ("red", "green", "blue")):
        if any(columns[n].ndim != 1 for n in ("red", "green", "blue")):
            raise ValueError("RGB COUNT must be 1")
        colors = np.column_stack([columns[n] for n in ("red", "green", "blue")])
        if (
            not np.isfinite(colors).all()
            or np.any(colors < 0)
            or np.any(colors > 255)
            or np.any(colors != np.floor(colors))
        ):
            raise ValueError("RGB must contain integer values 0..255")
        rgb = colors.astype("u1")
    elif "rgb" in columns or "rgba" in columns:
        values = columns.get("rgb", columns.get("rgba"))
        if values.ndim != 1 or values.dtype.itemsize != 4:
            raise ValueError("packed RGB requires scalar 32-bit field")
        if values.dtype.kind == "f":
            packed = values.astype("<f4").view("<u4")
        elif values.dtype.kind == "u":
            packed = values.astype("u4")
        else:
            raise ValueError("packed RGB must be float32 or uint32")
        rgb = np.column_stack([(packed >> shift) & 255 for shift in (16, 8, 0)]).astype("u1")
    normals = None
    for names in (("nx", "ny", "nz"), ("normal_x", "normal_y", "normal_z")):
        if all(n in columns for n in names):
            if any(columns[n].ndim != 1 for n in names):
                raise ValueError("normal COUNT must be 1")
            normals = np.column_stack([columns[n] for n in names]).astype("f8")
            break
    intensity = columns.get("intensity")
    if intensity is not None:
        if intensity.ndim != 1:
            raise ValueError("intensity COUNT must be 1")
        intensity = intensity.astype("f8").reshape(-1, 1)
    return xyz, rgb, normals, intensity


def _ply(data, maximum):
    stream = io.BytesIO(data)
    if _line(stream) != "ply":
        raise ValueError("invalid PLY magic")
    encoding = None
    elements = []
    header_notes = []
    while True:
        text = _line(stream)
        if stream.tell() > _MAX_HEADER or not text:
            raise ValueError("invalid or oversized PLY header")
        words = text.split()
        if words[0] in ("comment", "obj_info"):
            header_notes.append(text)
            continue
        if words == ["end_header"]:
            break
        if words[0] == "format" and len(words) == 3 and words[2] == "1.0":
            if encoding is not None or words[1] not in (
                "ascii",
                "binary_little_endian",
                "binary_big_endian",
            ):
                raise ValueError("unsupported PLY format")
            encoding = words[1]
        elif words[0] == "element" and len(words) == 3:
            if any(e[0] == words[1] for e in elements) or len(elements) >= 16:
                raise ValueError("unsupported or duplicate PLY element")
            if words[1] not in ("vertex", "face", "range_grid") and int(words[2]) > 4096:
                raise ValueError("auxiliary PLY element count exceeds 4096")
            elements.append((words[1], _count(words[2], maximum, "element count"), []))
        elif words[0] == "property" and elements:
            props = elements[-1][2]
            if len(props) >= 64:
                raise ValueError("too many PLY properties")
            if len(words) == 3 and words[1] in _TYPES:
                prop = (words[2], _TYPES[words[1]], None)
            elif len(words) == 5 and words[1] == "list" and all(t in _TYPES for t in words[2:4]):
                prop = (words[4], _TYPES[words[3]], _TYPES[words[2]])
                if np.dtype(prop[2]).kind not in "iu":
                    raise ValueError("PLY list count must be integer")
            else:
                raise ValueError("unsupported PLY property")
            if any(p[0] == prop[0] for p in props):
                raise ValueError("duplicate PLY property")
            props.append(prop)
        else:
            raise ValueError("malformed PLY header")
    if encoding is None or not elements or elements[0][0] != "vertex":
        raise ValueError("PLY requires vertex first and format")
    vertex_count = elements[0][1]
    if vertex_count * len(elements[0][2]) * 8 > 256 * 1024 * 1024:
        raise ValueError("PLY decoded allocation exceeds 256 MiB")
    for element_name, _, element_props in elements:
        if element_name == "face" and not any(
            p[0] in ("vertex_indices", "vertex_index") and p[2] for p in element_props
        ):
            raise ValueError("face requires vertex index list")
    if encoding == "ascii" and len(data) - stream.tell() < (
        vertex_count * 2 * len(elements[0][2]) - 1
    ):
        raise ValueError("truncated PLY vertex body")
    columns = {}
    auxiliary = {}
    topology = {}
    grid_count = 0
    faces = 0
    endian = ">" if encoding == "binary_big_endian" else "<"
    for name, count, props in elements:
        if not props or (name not in ("face", "range_grid") and any(p[2] for p in props)):
            raise ValueError("vertex list properties and empty elements unsupported")
        grid_offsets = None
        grid_indices = None
        if name == "range_grid":
            if (
                len(props) != 1
                or props[0][0] not in ("vertex_indices", "vertex_index")
                or not props[0][2]
            ):
                raise ValueError("range_grid requires one vertex index list")
            if np.dtype(props[0][1]).kind not in "iu":
                raise ValueError("range_grid indices must be integer")
            minimum = count * (2 if encoding == "ascii" else np.dtype(props[0][2]).itemsize)
            if len(data) - stream.tell() < max(0, minimum - (1 if encoding == "ascii" else 0)):
                raise ValueError("truncated range_grid body")
            grid_count = count
            grid_offsets = np.zeros(count + 1, dtype="i8")
            grid_indices = array_buffer("q")
        if name == "face":
            if not any(p[0] in ("vertex_indices", "vertex_index") and p[2] for p in props):
                raise ValueError("face requires vertex index list")
            faces = count
        if encoding != "ascii" and name == "vertex":
            dtype = np.dtype([(p[0], endian + p[1]) for p in props])
            length = count * dtype.itemsize
            payload = stream.read(length)
            if len(payload) != length:
                raise ValueError("truncated PLY vertices")
            records = np.frombuffer(payload, dtype=dtype, count=count)
            columns = {p[0]: records[p[0]] for p in props}
            continue
        values = {p[0]: [] for p in props} if name not in ("face", "range_grid") else None
        for row_index in range(count):
            tokens = _line(stream).split() if encoding == "ascii" else None
            cursor = 0
            for prop_name, scalar, count_type in props:

                def read_scalar(kind):
                    nonlocal cursor
                    if tokens is not None:
                        if cursor >= len(tokens):
                            raise ValueError("truncated PLY row")
                        value = _number(tokens[cursor], kind)
                        cursor += 1
                        return value
                    dtype = np.dtype(endian + kind)
                    raw = stream.read(dtype.itemsize)
                    if len(raw) != dtype.itemsize:
                        raise ValueError("truncated PLY face")
                    return np.frombuffer(raw, dtype=dtype)[0].item()

                if count_type:
                    size = read_scalar(count_type)
                    if size < 0 or size > 4096:
                        raise ValueError("face list count exceeds 4096")
                    indices = [read_scalar(scalar) for _ in range(size)]
                    if prop_name in ("vertex_indices", "vertex_index"):
                        if np.dtype(scalar).kind not in "iu" or any(
                            index < 0 or index >= vertex_count for index in indices
                        ):
                            raise ValueError("face vertex index out of range")
                    if grid_indices is not None:
                        if len(grid_indices) + size > min(maximum * 4, len(data)):
                            raise ValueError("range_grid index budget exceeded")
                        grid_indices.extend(indices)
                        grid_offsets[row_index + 1] = len(grid_indices)
                else:
                    value = read_scalar(scalar)
                    if values is not None:
                        values[prop_name].append(value)
            if tokens is not None and cursor != len(tokens):
                raise ValueError("extra PLY row fields")
        if grid_offsets is not None:
            topology["range_grid_offsets"] = grid_offsets
            topology["range_grid_vertex_indices"] = np.asarray(grid_indices, dtype="i8")
        if values is not None:
            if name == "vertex":
                columns = {p[0]: np.array(values[p[0]], dtype=p[1]) for p in props}
            else:
                if any(not np.isfinite(v) for row in values.values() for v in row):
                    raise ValueError("nonfinite auxiliary PLY scalar metadata unsupported")
                auxiliary[name] = values
    if stream.read().strip():
        raise ValueError("trailing PLY data")
    return _attributes(columns), {
        "encoding": encoding,
        "face_count": faces,
        "mesh_connectivity_discarded": faces > 0,
        "auxiliary_elements": auxiliary,
        "auxiliary_elements_applied": False,
        "header_notes": header_notes,
        "_attributes_arrays": _extra_columns(columns),
        "_topology_arrays": topology,
        "range_grid_count": grid_count,
        "range_grid_topology_preserved": grid_count > 0,
        "range_grid_applied": False,
    }


def _extra_columns(columns):
    modeled = {"x", "y", "z", "intensity"}
    if all(n in columns for n in ("red", "green", "blue")):
        modeled.update(("red", "green", "blue"))
    elif "rgb" in columns:
        modeled.add("rgb")
    elif "rgba" in columns:
        modeled.add("rgba")
    for names in (("nx", "ny", "nz"), ("normal_x", "normal_y", "normal_z")):
        if all(n in columns for n in names):
            modeled.update(names)
            break
    return {name: array for name, array in columns.items() if name not in modeled}


def _pcd(data, maximum):
    stream = io.BytesIO(data)
    header = {}
    while True:
        text = _line(stream)
        if stream.tell() > _MAX_HEADER or not text and stream.tell() == len(data):
            raise ValueError("invalid or oversized PCD header")
        if not text or text.startswith("#"):
            continue
        words = text.split()
        key = words[0]
        if key in header or key not in (
            "VERSION",
            "FIELDS",
            "SIZE",
            "TYPE",
            "COUNT",
            "WIDTH",
            "HEIGHT",
            "VIEWPOINT",
            "POINTS",
            "DATA",
        ):
            raise ValueError("duplicate or unsupported PCD header field")
        header[key] = words[1:]
        if key == "DATA":
            break
    required = ("FIELDS", "SIZE", "TYPE", "WIDTH", "HEIGHT", "POINTS", "DATA")
    if any(k not in header for k in required):
        raise ValueError("missing PCD header field")
    if header.get("VERSION", [".7"]) not in ([".7"], ["0.7"]):
        raise ValueError("unsupported PCD version")
    fields = header["FIELDS"]
    if not fields or len(fields) > 64 or len(set(fields)) != len(fields):
        raise ValueError("invalid PCD fields")
    counts = header.get("COUNT", ["1"] * len(fields))
    if not all(len(header[k]) == len(fields) for k in ("SIZE", "TYPE")) or len(counts) != len(
        fields
    ):
        raise ValueError("PCD field descriptor lengths differ")
    descriptors = []
    for name, size, kind, count in zip(fields, header["SIZE"], header["TYPE"], counts):
        size = _count(size, 8, "PCD SIZE")
        count = _count(count, 1024, "PCD COUNT")
        if count == 0 or kind not in ("I", "U", "F") or size not in (1, 2, 4, 8):
            raise ValueError("unsupported PCD field descriptor")
        if kind == "F" and size not in (4, 8):
            raise ValueError("PCD float SIZE must be 4 or 8")
        descriptors.append((name, "<" + kind.lower() + str(size), count))
    dims = []
    for key in ("WIDTH", "HEIGHT", "POINTS"):
        if len(header[key]) != 1:
            raise ValueError("invalid PCD dimensions")
        dims.append(_count(header[key][0], maximum, key))
    width, height, count = dims
    if width * height != count or height == 0:
        raise ValueError("PCD WIDTH*HEIGHT disagrees with POINTS")
    if "VIEWPOINT" in header and (
        len(header["VIEWPOINT"]) != 7 or not all(np.isfinite(float(v)) for v in header["VIEWPOINT"])
    ):
        raise ValueError("invalid PCD VIEWPOINT")
    mode = header["DATA"]
    dtype = np.dtype([(n, t) if c == 1 else (n, t, (c,)) for n, t, c in descriptors])
    if dtype.itemsize > 65536:
        raise ValueError("PCD record too large")
    if count * dtype.itemsize > 256 * 1024 * 1024:
        raise ValueError("PCD decoded allocation exceeds 256 MiB")
    if mode == ["binary_compressed"]:
        raise ValueError("PCD binary_compressed unsupported; convert with PCL first")
    if mode == ["binary"]:
        payload = stream.read()
        if len(payload) != count * dtype.itemsize:
            raise ValueError("PCD binary body length mismatch")
        records = np.frombuffer(payload, dtype=dtype)
    elif mode == ["ascii"]:
        if len(data) - stream.tell() < count * 2 * sum(c for _, _, c in descriptors) - 1:
            raise ValueError("PCD ASCII row field count mismatch: body too short")
        records = np.empty(count, dtype=dtype)
        for row in range(count):
            tokens = _line(stream).split()
            if len(tokens) != sum(c for _, _, c in descriptors):
                raise ValueError("PCD ASCII row field count mismatch")
            cursor = 0
            for name, kind, size in descriptors:
                values = [_number(t, kind) for t in tokens[cursor : cursor + size]]
                records[name][row] = values[0] if size == 1 else values
                cursor += size
        if stream.read().strip():
            raise ValueError("trailing PCD data")
    else:
        raise ValueError("unsupported PCD DATA encoding")
    return _attributes({n: records[n] for n in fields}), {
        "encoding": mode[0],
        "width": width,
        "height": height,
        "viewpoint": header.get("VIEWPOINT"),
        "viewpoint_applied": False,
        "_attributes_arrays": _extra_columns({n: records[n] for n in fields}),
        "unmodeled_fields_preserved": list(_extra_columns({n: records[n] for n in fields})),
    }


def load_cloud(
    path,
    *,
    unit=None,
    frame_id=None,
    unit_basis=None,
    max_points=2_000_000,
    max_bytes=256 * 1024 * 1024,
):
    """Read a complete bounded file; reject oversized input rather than silently truncate."""
    if type(max_points) is not int or not 1 <= max_points <= 10_000_000:
        raise ValueError("max_points must be 1..10000000")
    if type(max_bytes) is not int or not 1 <= max_bytes <= 1024 * 1024 * 1024:
        raise ValueError("max_bytes must be 1..1073741824")
    if unit not in (None, "unknown", "m", "cm", "mm"):
        raise ValueError("unit must be unknown, m, cm or mm")
    if unit in ("m", "cm", "mm") and (not isinstance(unit_basis, str) or not unit_basis.strip()):
        raise ValueError("known unit requires explicit unit_basis")
    if frame_id is not None and (not isinstance(frame_id, str) or not frame_id.strip()):
        raise ValueError("frame_id must be explicit nonempty string or None")
    source = Path(path).resolve(strict=True)
    if not source.is_file() or source.stat().st_size > max_bytes:
        raise ValueError("source is not a file or exceeds max_bytes")
    with source.open("rb") as stream:
        data = stream.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("source exceeds max_bytes")
    fmt = source.suffix.lower().lstrip(".")
    extras = {}
    if fmt == "ply":
        attributes, extras = _ply(data, max_points)
    elif fmt == "pcd":
        attributes, extras = _pcd(data, max_points)
    elif fmt == "bin":
        if len(data) % 16 or len(data) // 16 > max_points:
            raise ValueError("KITTI XYZI length must be multiple of 16 and within limit")
        rows = np.frombuffer(data, dtype="<f4").reshape(-1, 4)
        attributes = (rows[:, :3].astype("f8"), None, None, rows[:, 3:4].astype("f8"))
        extras = {"encoding": "little_endian_float32_xyzi", "layout_basis": "explicit .bin XYZI"}
    elif fmt == "npy":
        stream = io.BytesIO(data)
        version = np.lib.format.read_magic(stream)
        if version not in ((1, 0), (2, 0)):
            raise ValueError("NPY supports header version 1.0/2.0 only")
        header_offset = stream.tell()
        length_bytes = 2 if version == (1, 0) else 4
        raw_length = stream.read(length_bytes)
        if len(raw_length) != length_bytes or int.from_bytes(raw_length, "little") > _MAX_HEADER:
            raise ValueError("NPY header is truncated or exceeds 65536 bytes")
        stream.seek(header_offset)
        reader = (
            np.lib.format.read_array_header_1_0
            if version == (1, 0)
            else np.lib.format.read_array_header_2_0
        )
        shape, fortran_order, dtype = reader(stream, max_header_size=_MAX_HEADER)
        if (
            len(shape) != 2
            or any(type(dimension) is not int for dimension in shape)
            or shape[1] != 3
            or not 0 <= shape[0] <= max_points
        ):
            raise ValueError("NPY XYZ requires bounded N by 3 shape; not image/labels")
        if dtype.hasobject or dtype.kind not in "fiu" or dtype.itemsize > 8:
            raise ValueError("NPY requires numeric nonobject coordinate dtype; no pickle")
        expected = shape[0] * 3 * dtype.itemsize
        payload = stream.read()
        if len(payload) != expected:
            raise ValueError("NPY declared byte count differs from body")
        rows = np.frombuffer(payload, dtype=dtype).reshape(
            shape, order="F" if fortran_order else "C"
        )
        if dtype.kind in "iu" and (
            np.any(rows > 2**53) or dtype.kind == "i" and np.any(rows < -(2**53))
        ):
            raise ValueError("NPY integer coordinates exceed exact float64 range")
        attributes = (rows.astype("f8"), None, None, None)
        extras = {
            "encoding": "npy_numeric",
            "layout_basis": "explicit N by 3 XYZ adapter; not automatic semantic classification",
            "input_dtype": str(dtype),
            "fortran_order": fortran_order,
        }
    elif fmt in ("xyz", "txt"):
        rows = []
        columns = None
        stream = io.BytesIO(data)
        while stream.tell() < len(data):
            text = _line(stream)
            if not text or text.startswith("#"):
                continue
            tokens = text.split()
            if len(tokens) not in (3, 6) or columns is not None and len(tokens) != columns:
                raise ValueError("XYZ text requires consistent 3 or 6 columns (xyz[ rgb])")
            columns = len(tokens)
            if len(rows) >= max_points:
                raise ValueError("point count exceeds limit")
            rows.append([float(v) for v in tokens])
        matrix = np.array(rows, dtype="f8").reshape(-1, columns or 3)
        names = ("x", "y", "z", "red", "green", "blue")[: columns or 3]
        attributes = _attributes({n: matrix[:, i] for i, n in enumerate(names)})
        extras = {"encoding": "ascii", "columns": columns or 3}
    else:
        raise ValueError("unsupported point-cloud extension; use PLY/PCD/BIN/XYZ/TXT/NPY")
    points, colors, normals, intensity = attributes
    extra_arrays = extras.pop("_attributes_arrays", {})
    topology_arrays = extras.pop("_topology_arrays", {})
    valid = np.isfinite(points).all(axis=1)
    scale = {"m": 1.0, "cm": 0.01, "mm": 0.001}.get(unit)
    metric = None if scale is None else points * scale
    metadata = {
        "schema": "embodiedsense.cloud.v1",
        "source_path": str(source),
        "source_sha256": hashlib.sha256(data).hexdigest(),
        "source_bytes": len(data),
        "format": fmt,
        "source_unit": unit or "unknown",
        "unit": unit or "unknown",
        "unit_basis": unit_basis,
        "frame_id": frame_id,
        "timestamp": None,
        "calibration_id": None,
        "point_count": len(points),
        "declared_point_count": len(points),
        "valid_count": int(valid.sum()),
        "invalid_count": int((~valid).sum()),
        "invalid_policy": "preserve rows; exclude nonfinite xyz from previews",
        "source_access": "read_only",
        "has_rgb": colors is not None,
        "has_normals": normals is not None,
        "has_intensity": intensity is not None,
        "extra_attributes": list(extra_arrays),
        "mesh_connectivity_discarded": False,
        **extras,
    }
    return CloudAsset(
        _readonly(points),
        _readonly(valid),
        _readonly(np.flatnonzero(valid)),
        None if metric is None else _readonly(metric),
        None if colors is None else _readonly(colors),
        None if normals is None else _readonly(normals),
        None if intensity is None else _readonly(intensity),
        metadata,
        {name: _readonly(array) for name, array in extra_arrays.items()},
        {name: _readonly(values) for name, values in topology_arrays.items()},
    )


def preview_cloud(asset, max_points=2048):
    if type(max_points) is not int or not 1 <= max_points <= 100000:
        raise ValueError("preview max_points must be 1..100000")
    indices = asset.source_indices
    if len(indices) > max_points:
        indices = indices[np.linspace(0, len(indices) - 1, max_points, dtype=np.int64)]
    metric = asset.points_m is not None
    points = (asset.points_m if metric else asset.points_source)[indices].tolist()
    return {
        "points": points,
        "points_m" if metric else "points_native": points,
        "source_indices": indices.tolist(),
        "unit": "m" if metric else "unknown",
        "frame_id": asset.metadata["frame_id"],
        "sampled_count": len(indices),
        "point_count": asset.metadata["point_count"],
        "valid_count": asset.metadata["valid_count"],
        "invalid_count": asset.metadata["invalid_count"],
        "colors_rgb": None if asset.colors_rgb is None else asset.colors_rgb[indices].tolist(),
        "sampling": "deterministic uniform valid-row sample",
    }


def write_cloud(asset, new_output_dir, *, include_ply=False):
    """Export native arrays and metadata into an exclusive new directory."""
    requested = Path(new_output_dir).absolute()
    target = requested.resolve()
    source = Path(asset.metadata["source_path"])
    if target != requested or target.is_relative_to(source.parent) or source.is_relative_to(target):
        raise ValueError("output must not contain the original source")
    target.mkdir(parents=True, exist_ok=False)
    manifest = {
        "schema": "embodiedsense.cloud.export.v1",
        "status": "incomplete",
        "source": asset.metadata,
        "arrays": {},
    }
    manifest_path = target / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    arrays = {
        name: getattr(asset, name)
        for name in (
            "points_source",
            "valid_mask",
            "source_indices",
            "points_m",
            "colors_rgb",
            "normals",
            "intensity",
        )
        if getattr(asset, name) is not None
    }
    for name, array in arrays.items():
        file = target / f"{name}.npy"
        np.save(file, array, allow_pickle=False)
        manifest["arrays"][name] = {
            "file": file.name,
            "shape": list(array.shape),
            "dtype": str(array.dtype),
            "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
        }
    manifest["extra_attributes"] = {}
    for index, (name, array) in enumerate(asset.attributes.items()):
        file = target / f"attribute_{index:04d}.npy"
        np.save(file, array, allow_pickle=False)
        manifest["extra_attributes"][name] = {
            "file": file.name,
            "shape": list(array.shape),
            "dtype": str(array.dtype),
            "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
        }
    manifest["topology"] = {}
    for index, (name, values) in enumerate(asset.topology.items()):
        file = target / f"topology_{index:04d}.npy"
        np.save(file, values, allow_pickle=False)
        manifest["topology"][name] = {
            "file": file.name,
            "shape": list(values.shape),
            "dtype": str(values.dtype),
            "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
        }
    if include_ply:
        points = asset.points_m if asset.points_m is not None else asset.points_source
        indices = asset.source_indices
        file = target / "valid_points.ply"
        with file.open("w", encoding="ascii", newline="\n") as stream:
            stream.write("ply\nformat ascii 1.0\ncomment EmbodiedSense derived point-only export\n")
            stream.write(f"element vertex {len(indices)}\nproperty double x\n")
            stream.write("property double y\nproperty double z\n")
            if asset.colors_rgb is not None:
                stream.write("property uchar red\nproperty uchar green\nproperty uchar blue\n")
            stream.write("end_header\n")
            for index in indices:
                text = " ".join(format(v, ".17g") for v in points[index])
                if asset.colors_rgb is not None:
                    text += " " + " ".join(str(v) for v in asset.colors_rgb[index])
                stream.write(text + "\n")
        manifest["ply"] = {
            "file": file.name,
            "unit": "m" if asset.points_m is not None else asset.metadata["source_unit"],
            "face_count": 0,
            "attributes": "xyz and optional RGB; all others in NPY",
        }
    manifest["status"] = "complete"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest
