"""Portable observation bundles: real arrays, explicit mappings, no source writes."""

from __future__ import annotations

import hashlib
import io
import json
import math
from collections.abc import Iterable, Iterator
from dataclasses import asdict
from pathlib import Path, PurePosixPath
from typing import Any
from zipfile import BadZipFile, ZipFile

import numpy as np

from embodiedsense import __version__
from embodiedsense.api.service import Observation

BUNDLE_SCHEMA = "embodiedsense.bundle.v1"
MAX_PAYLOAD_BYTES = 256 * 1024 * 1024
MAX_METADATA_BYTES = 8 * 1024 * 1024
MAX_PAYLOAD_ARRAYS = 1024


class BundleError(ValueError):
    """A bundle or a requested export violates the portable data contract."""


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _json_value(text: str):
    def reject_constant(value: str):
        raise BundleError(f"nonstandard JSON constant: {value}")

    def finite_float(value: str):
        parsed = float(value)
        if not math.isfinite(parsed):
            raise BundleError("nonfinite JSON numeric value")
        return parsed

    return json.loads(text, parse_constant=reject_constant, parse_float=finite_float)


def _write_manifest(root: Path, manifest: dict) -> None:
    text = _json_text(manifest) + "\n"
    if len(text.encode("utf-8")) > MAX_METADATA_BYTES:
        raise BundleError("manifest metadata exceeds 8 MiB")
    (root / "manifest.json").write_text(text, encoding="utf-8")


def _encoded_array_bytes(array: np.ndarray) -> int:
    """NPZ budgets include NPY headers, not just the ndarray's logical nbytes."""
    header = io.BytesIO()
    np.lib.format.write_array_header_1_0(header, np.lib.format.header_data_from_array_1_0(array))
    return header.tell() + array.nbytes


def _source_key(summary: dict, role: str, fallback: str) -> str:
    return next((item["key"] for item in summary["streams"] if item["role"] == role), fallback)


def _payloads(observation: Observation, summary: dict):
    """Enumerate every carried array, including empty arrays but excluding None."""
    for role, group in (
        ("image", observation.images),
        ("state", observation.state),
        ("action", observation.action),
    ):
        for key, value in group.items():
            yield role, key, value
    for role, value in (
        ("depth", observation.depth),
        ("points_m", observation.points_m),
        ("colors_rgb", observation.colors_rgb),
    ):
        if value is not None:
            yield role, _source_key(summary, role, role), value


def _check_output_source(output: Path, source_root: str) -> Path:
    if not isinstance(source_root, str) or not source_root:
        raise BundleError("observation provenance must state a nonempty source_root")
    source = Path(source_root).resolve()
    if output.is_relative_to(source):
        raise BundleError("export directory must not be the source root or below it")
    return source


def export_observations(
    observations: Iterable[Observation],
    output: str | Path,
    *,
    source_description: dict | None = None,
    limit: int | None = None,
) -> dict:
    """Export a single-source observation selection to a new, exclusive directory.

    Complete means the requested selection was exported, not that every source
    episode was read. Failed exports retain their written prefix with complete=False.
    The iterator is closed on exhaustion, a limit, refusal, and failure.
    """
    root = Path(output).resolve()
    iterator = iter(observations)
    manifest: dict | None = None
    failure: BaseException | None = None
    sentinel = object()
    try:
        if limit is not None and (type(limit) is not int or limit <= 0):
            raise BundleError("limit must be a positive integer")
        if source_description is not None and not isinstance(source_description, dict):
            raise BundleError("source_description must be a dictionary or None")
        _json_text(source_description)
        if root.exists():
            raise FileExistsError(f"export directory already exists: {root}")
        # Peek before mkdir: refusal must not create even a directory in the source.
        observation = next(iterator, sentinel)
        source = None
        if observation is not sentinel:
            source = _check_output_source(root, observation.provenance.source_root)
        # Empty sources can still supply a known root through their description.
        if source_description is not None:
            declared = source_description.get("root", source_description.get("source_root"))
            if declared is not None:
                _check_output_source(root, declared)
        root.mkdir(parents=True, exist_ok=False)
        manifest = {
            "schema": BUNDLE_SCHEMA,
            "complete": False,
            "count": 0,
            "derived": True,
            "source_description": source_description,
            "array_key_map": {},
            "delivery_capabilities": {"has_episodes": False, "has_calibration": False},
            "selection": {"limit": limit, "limit_reached": False},
            "provenance": {
                "software": __version__,
                "operation": "export_observations",
                "source_root": None if source is None else str(source),
                "format_note": "derived observation bundle; not a LeRobot dataset",
            },
        }
        _write_manifest(root, manifest)
        (root / "payloads").mkdir()
        key_by_stream: dict[tuple[str, str], str] = {}
        with (root / "observations.jsonl").open("x", encoding="utf-8") as events:
            while observation is not sentinel:
                current_source = _check_output_source(root, observation.provenance.source_root)
                if current_source != source:
                    raise BundleError("one bundle must contain observations from one source root")
                row = observation.summary()
                row["geometry_metadata"] = (
                    None if observation.geometry is None else asdict(observation.geometry.metadata)
                )
                manifest["delivery_capabilities"]["has_episodes"] |= (
                    observation.episode_index is not None
                )
                manifest["delivery_capabilities"]["has_calibration"] |= (
                    observation.geometry is not None
                )
                row["coverage"]["delivered_complete"] = observation.coverage.delivered_complete
                for item, original in zip(row["coverage"]["streams"], observation.coverage.streams):
                    item["delivered_complete"] = original.delivered_complete
                # Observation.summary omits colors; include its presence/shape explicitly.
                row["colors_rgb"] = (
                    None if observation.colors_rgb is None else list(observation.colors_rgb.shape)
                )
                arrays, descriptors = {}, []
                for role, source_key, value in _payloads(observation, row):
                    if not isinstance(source_key, str) or not source_key:
                        raise BundleError("payload source keys must be nonempty strings")
                    array = np.asarray(value)
                    if array.dtype.hasobject:
                        raise BundleError(f"object dtype cannot be exported: {role}/{source_key}")
                    if role == "points_m" and (array.ndim != 2 or array.shape[1] != 3):
                        raise BundleError(
                            "point payload must have declared count and 3 coordinates"
                        )
                    identity = (role, source_key)
                    if identity not in key_by_stream:
                        key_by_stream[identity] = f"array_{len(key_by_stream):06d}"
                    key = key_by_stream[identity]
                    arrays[key] = array
                    descriptors.append(
                        {
                            "array_key": key,
                            "dtype": str(array.dtype),
                            "shape": list(array.shape),
                            "role": role,
                            "source_key": source_key,
                        }
                    )
                relative = f"payloads/{manifest['count']:06d}.npz"
                if (
                    len(arrays) > MAX_PAYLOAD_ARRAYS
                    or sum(_encoded_array_bytes(array) for array in arrays.values())
                    > MAX_PAYLOAD_BYTES
                ):
                    raise BundleError("observation exceeds bounded payload allocation budget")
                row.update(
                    export_index=manifest["count"], payload_file=relative, arrays=descriptors
                )
                # Include the eventual fixed-size checksum in the reader's row budget.
                row["sha256"] = "0" * 64
                if len((_json_text(row) + "\n").encode("utf-8")) > MAX_METADATA_BYTES:
                    raise BundleError("observation metadata exceeds 8 MiB")
                with (root / relative).open("xb") as payload:
                    np.savez_compressed(payload, **arrays)
                _check_payload_budget(root / relative)
                row["sha256"] = hashlib.sha256((root / relative).read_bytes()).hexdigest()
                events.write(_json_text(row) + "\n")
                events.flush()
                for descriptor in descriptors:
                    manifest["array_key_map"][descriptor["array_key"]] = {
                        "role": descriptor["role"],
                        "source_key": descriptor["source_key"],
                    }
                manifest["count"] += 1
                if limit is not None and manifest["count"] >= limit:
                    manifest["selection"]["limit_reached"] = True
                    break
                observation = next(iterator, sentinel)
    except BaseException as error:
        failure = error
        raise
    finally:
        try:
            close = getattr(iterator, "close", None)
            if close is not None:
                close()
        except BaseException as error:
            if failure is None:
                failure = error
                raise
        finally:
            if manifest is not None:
                manifest["complete"] = failure is None
                if failure is not None:
                    manifest["failure"] = {
                        "type": type(failure).__name__,
                        "message": str(failure),
                    }
                _write_manifest(root, manifest)
    return manifest


def _contained_file(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or "\\" in relative or ":" in relative:
        raise BundleError("bundle file path must be a portable relative path")
    parts = PurePosixPath(relative)
    if parts.is_absolute() or ".." in parts.parts:
        raise BundleError("bundle file path escapes its directory")
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise BundleError("bundle file missing or outside its directory")
    return path


def _shape(shape: Any) -> tuple[int, ...]:
    if not isinstance(shape, list) or any(type(n) is not int or n < 0 for n in shape):
        raise BundleError("array shape must contain nonnegative integers")
    return tuple(shape)


def _check_payload_budget(path: Path | bytes) -> None:
    size = len(path) if isinstance(path, bytes) else path.stat().st_size
    if size > MAX_PAYLOAD_BYTES:
        raise BundleError("payload exceeds 256 MiB")
    with ZipFile(io.BytesIO(path) if isinstance(path, bytes) else path) as archive:
        members = archive.infolist()
        if (
            len(members) > MAX_PAYLOAD_ARRAYS
            or sum(item.file_size for item in members) > MAX_PAYLOAD_BYTES
        ):
            raise BundleError("uncompressed payload exceeds bounded allocation budget")
        declared_bytes = 0
        for item in members:
            if not item.filename.endswith(".npy"):
                raise BundleError("NPZ contains a non-array member")
            with archive.open(item) as stream:
                version = np.lib.format.read_magic(stream)
                if version == (1, 0):
                    shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
                elif version == (2, 0):
                    shape, _, dtype = np.lib.format.read_array_header_2_0(stream)
                else:
                    raise BundleError("unsupported NPY header version")
            if dtype.hasobject:
                raise BundleError("object dtype is forbidden in bundles")
            declared_bytes += math.prod(shape) * dtype.itemsize
            if declared_bytes > MAX_PAYLOAD_BYTES:
                raise BundleError("declared array allocation exceeds 256 MiB")


def read_bundle_manifest(path: str | Path, *, allow_partial: bool = False) -> dict:
    """Validate bounded manifest metadata only; never claim payload verification."""
    root = Path(path).resolve()
    file = _contained_file(root, "manifest.json")
    if file.stat().st_size > 8 * 1024 * 1024:
        raise BundleError("manifest exceeds 8 MiB")
    try:
        manifest = _json_value(file.read_text(encoding="utf-8"))
        if manifest["schema"] != BUNDLE_SCHEMA or manifest.get("derived") is not True:
            raise BundleError("unsupported observation bundle")
        if type(manifest.get("complete")) is not bool or (
            not allow_partial and manifest["complete"] is not True
        ):
            raise BundleError("incomplete observation bundle")
        if type(manifest["count"]) is not int or manifest["count"] < 0:
            raise BundleError("invalid manifest count")
        if not isinstance(manifest["array_key_map"], dict):
            raise BundleError("invalid array mapping")
        capability = manifest.get("delivery_capabilities", {})
        if not isinstance(capability, dict) or any(
            type(value) is not bool for value in capability.values()
        ):
            raise BundleError("invalid delivery capability declarations")
        identities = set()
        for key, value in manifest["array_key_map"].items():
            if (
                not isinstance(key, str)
                or not key
                or not isinstance(value, dict)
                or set(value) != {"role", "source_key"}
                or value["role"]
                not in {"image", "state", "action", "depth", "points_m", "colors_rgb"}
                or not isinstance(value["source_key"], str)
                or not value["source_key"]
            ):
                raise BundleError("invalid array mapping entry")
            identity = (value["role"], value["source_key"])
            if identity in identities:
                raise BundleError("duplicate logical array mapping")
            identities.add(identity)
        _contained_file(root, "observations.jsonl")
        return manifest
    except (KeyError, TypeError, ValueError) as error:
        if isinstance(error, BundleError):
            raise
        raise BundleError(f"invalid bundle manifest: {error}") from error


def _read_verified_row(
    root: Path, row: dict, manifest: dict, index: int, *, retain_arrays: bool = True
) -> dict:
    if type(row["export_index"]) is not int or row["export_index"] != index:
        raise BundleError("observation export indexes are not sequential")
    payload = _contained_file(root, row["payload_file"])
    with payload.open("rb") as file:
        content = file.read(MAX_PAYLOAD_BYTES + 1)
    _check_payload_budget(content)
    if hashlib.sha256(content).hexdigest() != row["sha256"]:
        raise BundleError("payload checksum mismatch")
    expected = _expected_payloads(row)
    descriptors = row["arrays"]
    if not isinstance(descriptors, list):
        raise BundleError("array descriptors must be a list")
    result, identities = {}, set()
    with np.load(io.BytesIO(content), allow_pickle=False) as stored:
        if len(stored.files) != len(set(stored.files)):
            raise BundleError("duplicate NPZ array keys")
        for descriptor in descriptors:
            key = descriptor["array_key"]
            identity = (descriptor["role"], descriptor["source_key"])
            if key in result or identity in identities or identity not in expected:
                raise BundleError("duplicate or undeclared payload descriptor")
            if manifest["array_key_map"].get(key) != {
                "role": identity[0],
                "source_key": identity[1],
            }:
                raise BundleError("array descriptor disagrees with manifest mapping")
            array = stored[key]
            if array.dtype.hasobject or str(array.dtype) != descriptor["dtype"]:
                raise BundleError("array dtype differs from descriptor")
            if array.shape != _shape(descriptor["shape"]):
                raise BundleError("array shape differs from descriptor")
            shape = expected[identity]
            if isinstance(shape, int):
                if array.shape != (shape, 3):
                    raise BundleError("point payload must have declared count and 3 coordinates")
            elif array.shape != shape:
                raise BundleError("payload shape differs from observation summary")
            # Bytes-backed arrays cannot be made writable by a consumer.
            result[key] = (
                np.frombuffer(array.tobytes(), dtype=array.dtype).reshape(array.shape)
                if retain_arrays
                else None
            )
            identities.add(identity)
        if set(result) != set(stored.files) or identities != set(expected):
            raise BundleError("missing or extra observation payload arrays")
    return result


def _bounded_lines(events):
    while True:
        line = events.readline(8 * 1024 * 1024 + 1)
        if not line:
            return
        if len(line.encode("utf-8")) > 8 * 1024 * 1024:
            raise BundleError("observation metadata exceeds 8 MiB")
        yield line


def _expected_payloads(row: dict) -> dict[tuple[str, str], tuple[int, ...] | int]:
    expected = {}
    for role, name in (("image", "images"), ("state", "state"), ("action", "action")):
        group = row[name]
        if not isinstance(group, dict):
            raise BundleError(f"observation {name} must be a mapping")
        for key, shape in group.items():
            expected[role, key] = _shape(shape)
    for role in ("depth", "colors_rgb"):
        if row[role] is not None:
            expected[role, _source_key(row, role, role)] = _shape(row[role])
    if row["points_m"] is not None:
        count = row["points_m"]
        if type(count) is not int or count < 0:
            raise BundleError("point count must be a nonnegative integer or None")
        expected["points_m", _source_key(row, "points_m", "points_m")] = count
    return expected


def verify_bundle(path: str | Path, *, checkpoint=None, progress=None) -> dict:
    """Verify complete bundles against every declared array and observation summary.

    Hashes detect payload damage, not authenticity: this format is not a signature.
    No original dataset or pickle is read and no files are written.
    """
    root = Path(path).resolve()
    try:
        manifest = read_bundle_manifest(root)
        if manifest["schema"] != BUNDLE_SCHEMA or manifest["complete"] is not True:
            raise BundleError("unsupported or incomplete observation bundle")
        if manifest.get("derived") is not True:
            raise BundleError("bundle must explicitly identify its derived provenance")
        count, mapping = manifest["count"], manifest["array_key_map"]
        if type(count) is not int or count < 0 or not isinstance(mapping, dict):
            raise BundleError("invalid manifest count or array key mapping")
        seen_keys, payload_files = set(), set()
        actual_count = 0
        with _contained_file(root, "observations.jsonl").open(encoding="utf-8") as events:
            for line in _bounded_lines(events):
                if checkpoint is not None:
                    checkpoint()
                if len(line.encode("utf-8")) > 8 * 1024 * 1024:
                    raise BundleError("observation metadata exceeds 8 MiB")
                row = _json_value(line)
                if type(row["export_index"]) is not int or row["export_index"] != actual_count:
                    raise BundleError("observation export indexes are not sequential")
                relative = row["payload_file"]
                if relative in payload_files:
                    raise BundleError("observations must not share a payload file")
                payload_files.add(relative)
                arrays = _read_verified_row(root, row, manifest, actual_count, retain_arrays=False)
                seen_keys.update(arrays)
                actual_count += 1
                if progress is not None:
                    progress(actual_count)
        if actual_count != count:
            raise BundleError("manifest observation count differs from JSONL")
        if seen_keys != set(mapping):
            raise BundleError("manifest mapping contains missing or unused array keys")
        disk_payloads = {
            item.relative_to(root).as_posix() for item in (root / "payloads").rglob("*.npz")
        }
        if disk_payloads != payload_files:
            raise BundleError("unindexed or missing payload files")
        return {"schema": BUNDLE_SCHEMA, "verified": True, "count": actual_count}
    except BundleError:
        raise
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        EOFError,
        BadZipFile,
    ) as error:
        raise BundleError(f"invalid observation bundle: {error}") from error


def iter_bundle(path: str | Path) -> Iterator[tuple[dict, dict[str, np.ndarray]]]:
    """Verify first, then yield each row and all of its owned, read-only arrays.

    NPZ handles are closed before yielding. Payload hashes are checked again while
    reading, so a payload changed after the initial verification is not trusted.
    """
    root = Path(path).resolve()
    manifest = read_bundle_manifest(root)
    verify_bundle(root)
    if read_bundle_manifest(root) != manifest:
        raise BundleError("bundle manifest changed after verification")
    index, payloads = 0, set()
    with _contained_file(root, "observations.jsonl").open(encoding="utf-8") as events:
        for line in _bounded_lines(events):
            row = _json_value(line)
            if index >= manifest["count"] or row["payload_file"] in payloads:
                raise BundleError("observation indexes or payloads changed after verification")
            payloads.add(row["payload_file"])
            arrays = _read_verified_row(root, row, manifest, index)
            index += 1
            yield row, arrays
    if index != manifest["count"]:
        raise BundleError("manifest observation count differs from JSONL")
