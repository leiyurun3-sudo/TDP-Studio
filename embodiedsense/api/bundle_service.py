"""Read-only native bundle source; verify only the consumed observation prefix."""

from dataclasses import fields
from pathlib import Path
from zipfile import BadZipFile

from embodiedsense import __version__
from embodiedsense.api.export import (
    BundleError,
    _contained_file,
    _json_value,
    _read_verified_row,
    read_bundle_manifest,
)
from embodiedsense.api.geometry import GeometryHandle, GeometryMetadata
from embodiedsense.api.service import (
    Absence,
    Coverage,
    Observation,
    ProcessingProvenance,
    Quality,
    SourceCapabilities,
    StreamCoverage,
    StreamRef,
    TimeBase,
)
from embodiedsense.core.config import PipelineConfig
from embodiedsense.core.types import CameraCalibration


def _geometry(row, depth):
    value = row.get("geometry_metadata")
    if value is None:
        return None
    if depth is None or not isinstance(value, dict):
        raise BundleError("geometry metadata requires a real depth payload")
    value = dict(value)
    limits = value["valid_depth_range_m"]
    if not isinstance(limits, (list, tuple)) or len(limits) != 2:
        raise BundleError("geometry depth range requires two explicit bounds")
    value["valid_depth_range_m"] = tuple(limits)
    meta = GeometryMetadata(**value)
    if (
        type(meta.width) is not int
        or type(meta.height) is not int
        or meta.metric_unit != "metre"
        or meta.depth_unit != "uint16_counts"
        or meta.sampling_stride != 1
    ):
        raise BundleError("unsupported geometry dimensions, units or sampling")
    for name in ("frame_id", "calibration_id", "source", "calibration_basis"):
        if not isinstance(getattr(meta, name), str) or not getattr(meta, name):
            raise BundleError("geometry provenance requires explicit nonempty identifiers")
    if row.get("calibration_id") != meta.calibration_id or row.get("frame_id") != meta.frame_id:
        raise BundleError("geometry metadata disagrees with observation calibration/frame")
    camera = CameraCalibration(
        **{item.name: getattr(meta, item.name) for item in fields(CameraCalibration)}
    )
    config = PipelineConfig(
        camera=camera,
        min_depth_m=meta.valid_depth_range_m[0],
        max_depth_m=meta.valid_depth_range_m[1],
    )
    handle = GeometryHandle(depth, config)
    handle.metadata = meta  # Preserve declared basis/source, do not upgrade calibration accuracy.
    return handle


class BundleService:
    """Bounded per-row validation; complete export is not complete source delivery.

    Construction validates metadata only. Each yielded row has checksum, mapping,
    dtype and shape checks. The unread suffix is not verified and is never decoded
    on a satisfied limit. Whole-bundle checks remain ``verify_bundle``.
    """

    kind = "observation_bundle"

    def __init__(self, root: str | Path, *, allow_partial: bool = False):
        if type(allow_partial) is not bool:
            raise ValueError("allow_partial must be boolean")
        self.root = Path(root).resolve()
        self.allow_partial = allow_partial
        self.manifest = read_bundle_manifest(self.root, allow_partial=allow_partial)

    def capabilities(self) -> SourceCapabilities:
        mapping = self.manifest["array_key_map"].values()
        roles = {item["role"] for item in mapping}
        images = tuple(item["source_key"] for item in mapping if item["role"] == "image")
        declared = self.manifest.get("delivery_capabilities", {})
        return SourceCapabilities(
            self.kind,
            str(self.root),
            declared.get("has_episodes") is True,
            "depth" in roles,
            "points_m" in roles,
            "state" in roles,
            "action" in roles,
            declared.get("has_calibration") is True,
            images,
            (
                "capabilities describe declared array mappings, not verified full-source coverage",
                "geometry availability is per observation; no calibration is inferred",
                "each consumed payload is verified; unread suffix is not verified",
                "upstream coverage is preserved and does not describe this replay session",
                "old manifests without capability declarations do not assert episodes/calibration",
            ),
            tuple(item["source_key"] for item in mapping if item["role"] == "depth"),
            "preserved upstream observation identity",
        )

    def inspect(self):
        return {
            "kind": self.kind,
            "count": self.manifest["count"],
            "export_complete": self.manifest["complete"],
            "verification_scope": "manifest_metadata_only",
            "capabilities": self.capabilities().__dict__,
        }

    def _observation(self, row, arrays, inspected):
        time = row["time"]
        if type(time["value"]) not in (int, float):
            raise BundleError("source time must be an exact integer or finite float")
        if time["unit"] == "nanosecond" and type(time["value"]) is not int:
            raise BundleError("nanosecond source time must remain an exact integer")
        for name in ("clock_domain", "unit"):
            if not isinstance(time[name], str) or not time[name]:
                raise BundleError("source time requires an explicit clock domain and unit")
        for name in ("episode_index", "frame_index", "sequence_id"):
            value = row[name]
            if value is not None and (type(value) is not int or value < 0):
                raise BundleError("observation indexes must be nonnegative integers or None")
        grouped = {"image": {}, "state": {}, "action": {}}
        single = {}
        for descriptor in row["arrays"]:
            role, key = descriptor["role"], descriptor["source_key"]
            value = arrays[descriptor["array_key"]]
            if role in grouped:
                grouped[role][key] = value
            else:
                if role in single:
                    raise BundleError("multiple scalar modality payloads cannot be represented")
                single[role] = value
        geometry = _geometry(row, single.get("depth"))
        absent = tuple(Absence(**item) for item in row["absent"])
        if geometry is None and not any(item.role == "geometry" for item in absent):
            absent += (
                Absence("geometry", "bundle carries no explicit calibrated geometry metadata"),
            )
        quality = dict(row["quality"])
        quality["flags"] = tuple(quality["flags"])
        cov = dict(row["coverage"])
        streams = []
        for item in cov.pop("streams"):
            item = dict(item)
            item.setdefault("delivered_complete", item["yielded_frames"] >= item["expected_frames"])
            streams.append(StreamCoverage(**item))
        cov["streams"] = tuple(streams)
        return Observation(
            source_kind=self.kind,
            source_id=self.root.name,
            observation_id=row["observation_id"],
            episode_index=row["episode_index"],
            frame_index=row["frame_index"],
            sequence_id=row["sequence_id"],
            time=TimeBase(**row["time"]),
            quality=Quality(**quality),
            streams=tuple(StreamRef(**item) for item in row["streams"]),
            absent=absent,
            coverage=Coverage(**cov),
            provenance=ProcessingProvenance(
                __version__,
                self.kind,
                str(self.root),
                (str(self.root / "manifest.json"), str(self.root / row["payload_file"])),
                {
                    "operation": "read_observation_bundle",
                    "upstream_provenance": row["provenance"],
                    "upstream_source_kind": row["source_kind"],
                    "upstream_source_id": row["source_id"],
                    "verified_payload_rows": inspected,
                    "verification_scope": "consumed_prefix",
                    "bundle_export_complete": self.manifest["complete"],
                },
            ),
            identity_basis=row.get("identity_basis", ""),
            images=grouped["image"],
            state=grouped["state"],
            action=grouped["action"],
            depth=single.get("depth"),
            points_m=single.get("points_m"),
            colors_rgb=single.get("colors_rgb"),
            calibration_id=row["calibration_id"],
            frame_id=row["frame_id"],
            geometry_source=row["geometry_source"],
            stream_identity=row.get("stream_identity", {}),
            geometry=geometry,
        )

    def iter_observations(self, *, limit=None, episode=None, chunk_size=None):
        for name, value in (("limit", limit), ("chunk_size", chunk_size)):
            if value is not None and (type(value) is not int or value <= 0):
                raise ValueError(f"{name} must be a positive integer")
        if episode is not None and (type(episode) is not int or episode < 0):
            raise ValueError("episode must be a nonnegative integer")
        # Re-read manifest so edits between construction and iteration are rejected.
        if read_bundle_manifest(self.root, allow_partial=self.allow_partial) != self.manifest:
            raise BundleError("bundle manifest changed since opening")
        yielded, index, payloads = 0, 0, set()
        try:
            with _contained_file(self.root, "observations.jsonl").open(encoding="utf-8") as events:
                while limit is None or yielded < limit:
                    line = events.readline(8 * 1024 * 1024 + 1)
                    if not line:
                        if index != self.manifest["count"]:
                            raise BundleError("manifest observation count differs from JSONL")
                        return
                    if len(line.encode("utf-8")) > 8 * 1024 * 1024:
                        raise BundleError("observation metadata exceeds 8 MiB")
                    row = _json_value(line)
                    if index >= self.manifest["count"]:
                        raise BundleError("more observations than manifest count")
                    if type(row["export_index"]) is not int or row["export_index"] != index:
                        raise BundleError("observation export indexes are not sequential")
                    if row["payload_file"] in payloads:
                        raise BundleError("observations must not share a payload file")
                    payloads.add(row["payload_file"])
                    current = index
                    index += 1
                    if episode is not None and row["episode_index"] != episode:
                        continue  # Metadata scanned; unrelated payloads are never decoded.
                    arrays = _read_verified_row(self.root, row, self.manifest, current)
                    yielded += 1
                    yield self._observation(row, arrays, yielded)
        except BundleError:
            raise
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            OverflowError,
            AttributeError,
            EOFError,
            BadZipFile,
        ) as error:
            raise BundleError(f"invalid observation bundle: {error}") from error
