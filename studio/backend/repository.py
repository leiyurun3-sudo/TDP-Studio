from __future__ import annotations

import hashlib
import json
import logging
import os
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from itertools import pairwise
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile
from typing import BinaryIO, TypeVar

import av
from filelock import FileLock

from .domain import RawAsset, VideoClock, Workspace, by_id

logger = logging.getLogger(__name__)

T = TypeVar("T")
MAX_MEDIA_BYTES = 256 * 1024 * 1024
MAX_FRAMES = 100_000
MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
}


class BaseRepository(ABC):
    @abstractmethod
    def snapshot(self) -> Workspace: ...

    @abstractmethod
    def update(self, change: Callable[[Workspace], T]) -> T: ...

    @abstractmethod
    def import_video(self, name: str, source: BinaryIO) -> RawAsset: ...

    @abstractmethod
    def media(self, sha: str) -> tuple[Path, RawAsset]: ...

    @abstractmethod
    def clock(self, asset: RawAsset) -> VideoClock: ...


def _open(path: Path, media_type: str):
    demuxer = "matroska" if media_type == "video/webm" else "mov"
    return av.open(str(path), format=demuxer, options={"protocol_whitelist": "file"})


def _video(container):
    tracks = [
        s
        for s in container.streams.video
        if not (s.disposition & av.stream.Disposition.attached_pic)
    ]
    if len(tracks) != 1:
        raise ValueError("Select media with a single playable video track")
    return tracks[0]


@dataclass
class Index:
    clock: VideoClock
    basis: str
    discarded: int
    cover: tuple[dict, bytes] | None


def _end_time(times, last_duration, stream, container):
    if last_duration and last_duration > 0:
        return times[-1] + last_duration
    if stream.duration is not None:
        end = float(((stream.start_time or 0) + stream.duration) * stream.time_base)
        if end > times[-1]:
            return end
    if container.duration is not None:
        end = ((container.start_time or 0) + container.duration) / av.time_base
        if end > times[-1]:
            return end
    if len(times) >= 2:
        return times[-1] + median(b - a for a, b in pairwise(times))
    raise ValueError("Unknown end of the only frame")


def decode_clock(path: Path, preview: bool = False) -> Index:
    """Index presentation order, excluding edit-list pre-roll marked AV_PKT_FLAG_DISCARD."""
    media_type = MEDIA_TYPES[path.suffix.lower()]
    basis = "packet_pts"
    discarded = 0
    origin = None
    cover = None
    with _open(path, media_type) as container:
        stream = _video(container)
        scale = stream.time_base
        packets = {}
        if preview:
            stream.codec_context.thread_count = 1
        # A real packet lacking PTS needs a decoder. A zero-size flush packet does not.
        for packet in container.demux(stream):
            if preview and cover is None:
                preview_frames = packet.decode()
                if preview_frames:
                    cover = _encode_cover(preview_frames[0], stream, container)
            if not packet.size:
                continue
            if packet.pts is not None:
                origin = packet.pts if origin is None else min(origin, packet.pts)
            if packet.is_discard:
                discarded += 1
                continue
            if packet.pts is None or packet.pts in packets:
                basis = "decoded_pts"
                break
            packets[packet.pts] = packet.duration or 0
            if len(packets) > MAX_FRAMES:
                raise ValueError("Video exceeds the 100,000 frame local import limit")
        if basis == "packet_pts":
            if not packets:
                raise ValueError("No playable frames")
            ordered = sorted(packets)
            times = [pts * scale.numerator / scale.denominator for pts in ordered]
            end = _end_time(
                times, float(packets[ordered[-1]] * scale), stream, container
            )
    if basis == "decoded_pts":
        with _open(path, media_type) as container:
            stream = _video(container)
            times = []
            for frame in container.decode(stream):
                if preview and cover is None:
                    cover = _encode_cover(frame, stream, container)
                if len(times) >= MAX_FRAMES:
                    raise ValueError(
                        "Video exceeds the 100,000 frame local import limit"
                    )
                if frame.pts is None or frame.time_base is None:
                    raise ValueError("Missing frame presentation timestamp")
                times.append(float(frame.pts * frame.time_base))
                last_duration = float((frame.duration or 0) * frame.time_base)
            if not times:
                raise ValueError("No playable frames")
            end = _end_time(times, last_duration, stream, container)
    if any(b <= a for a, b in pairwise(times)) or end <= times[-1]:
        raise ValueError("Video has ambiguous frame presentation intervals")
    shift = max(0, -times[0])
    clock = VideoClock(
        frame_times_s=[t + shift for t in times],
        media_end_s=end + shift,
        pts_origin_s=min(times[0], float(origin * scale))
        if origin is not None
        else times[0],
        pts_shift_s=shift,
    )
    return Index(clock, basis, discarded, cover)


def _cover(path: Path, media_type: str) -> tuple[dict, bytes]:
    with _open(path, media_type) as container:
        stream = _video(container)
        frame = next(container.decode(stream), None)
        if frame is None:
            raise ValueError("No decodable preview frame")
        return _encode_cover(frame, stream, container)


def _encode_cover(frame, stream, container):
    metadata = {
        "width": frame.width,
        "height": frame.height,
        "codec": stream.codec_context.name,
        "has_audio": bool(container.streams.audio),
    }
    scale = min(1, 320 / max(frame.width, frame.height))
    encoder = av.CodecContext.create("mjpeg", "w")
    encoder.width = max(2, int(frame.width * scale) // 2 * 2)
    encoder.height = max(2, int(frame.height * scale) // 2 * 2)
    encoder.pix_fmt = "yuvj420p"
    encoder.time_base = Fraction(1, 1)
    cover = frame.reformat(encoder.width, encoder.height, encoder.pix_fmt)
    cover.pts = 0
    return metadata, bytes(encoder.encode(cover)[0])


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False, suffix=".tmp") as out:
            tmp = Path(out.name)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _metadata(clock, sha, cover):
    duration = clock.media_end_s - clock.frame_times_s[0]
    count = len(clock.frame_times_s)
    return {
        **cover,
        "thumbnail_url": f"/api/assets/{sha}/thumbnail" if cover["width"] else "",
        "frame_count": count,
        "fps": count / duration,
        "duration_s": duration,
        "media_end_s": clock.media_end_s,
        "pts_origin_s": clock.pts_origin_s,
        "pts_shift_s": clock.pts_shift_s,
    }


class LocalFileRepository(BaseRepository):
    """Locked manifest of lightweight entities; clocks and previews are immutable per asset."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.manifest = self.root / "workspace.json"
        self.blobs = self.root / "media"
        self.clocks = self.root / "clocks"
        self.thumbnails = self.root / "thumbnails"

    def _lock(self):
        self.root.mkdir(parents=True, exist_ok=True)
        return FileLock(str(self.root / ".workspace.lock"), timeout=30)

    def _migrate(self, raw: dict) -> Workspace:
        # Keep v1 IDs and exact frame numbering; only new imports use packet indexing.
        for old in raw["assets"]:
            sha = old["sha256"]
            if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
                raise ValueError("Invalid media digest")
            times = old.pop("frame_times_s")
            clock = VideoClock(
                frame_times_s=times,
                media_end_s=old["media_end_s"],
                pts_origin_s=times[0],
            )
            meta = {"width": 0, "height": 0, "has_audio": False, "codec": "unknown"}
            path = self.blobs / sha
            if path.is_file():
                try:
                    meta, jpeg = _cover(path, old["media_type"])
                except (av.FFmpegError, ValueError):
                    logger.warning("Cannot create thumbnail for %s", sha)
                else:
                    _atomic_write(self.thumbnails / f"{sha}.jpg", jpeg)
            _atomic_write(self.clocks / f"{sha}.json", clock.model_dump_json().encode())
            old.update(_metadata(clock, sha, meta))
            old.setdefault("clock", "decoded_pts")
        raw["format_version"] = 2
        result = Workspace.model_validate(raw)
        self._save(result)
        return result

    def _read(self) -> Workspace:
        if not self.manifest.exists():
            return Workspace()
        raw = json.loads(self.manifest.read_bytes())
        if raw.get("format_version", 1) == 1:
            return self._migrate(raw)
        return Workspace.model_validate(raw)

    def _save(self, state: Workspace) -> None:
        _atomic_write(self.manifest, state.model_dump_json(by_alias=True).encode())

    def snapshot(self) -> Workspace:
        with self._lock():
            return self._read()

    def update(self, change: Callable[[Workspace], T]) -> T:
        with self._lock():
            state = self._read()
            existing = {a.sha256 for a in state.assets}
            result = change(state)
            self._save(state)
            # Drop only unreferenced managed copies after committing the manifest.
            for sha in existing - {a.sha256 for a in state.assets}:
                for path in (
                    self.blobs / sha,
                    self.clocks / f"{sha}.json",
                    self.thumbnails / f"{sha}.jpg",
                ):
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        logger.warning("Could not remove unreferenced file %s", path)
            return result

    def import_video(self, name: str, source: BinaryIO) -> RawAsset:
        return self.import_chunks(name, iter(lambda: source.read(1024 * 1024), b""))

    def import_chunks(self, name: str, chunks: Iterable[bytes]) -> RawAsset:
        name = Path(name.replace("\\", "/")).name.strip()
        suffix = Path(name).suffix.lower()
        if not name or len(name) > 200 or suffix not in MEDIA_TYPES:
            raise ValueError(
                "Select a named .mp4, .mov or .webm file (maximum name length 200)"
            )
        self.blobs.mkdir(parents=True, exist_ok=True)
        size = 0
        digest = hashlib.sha256()
        tmp = None
        try:
            with NamedTemporaryFile(dir=self.blobs, suffix=suffix, delete=False) as out:
                tmp = Path(out.name)
                for block in chunks:
                    size += len(block)
                    if size > MAX_MEDIA_BYTES:
                        raise ValueError("Video exceeds the 256 MiB local import limit")
                    digest.update(block)
                    out.write(block)
            sha = digest.hexdigest()
            media_type = MEDIA_TYPES[suffix]
            index = decode_clock(tmp, preview=True)
            if index.cover is None:
                raise ValueError("No decodable preview frame")
            cover, jpeg = index.cover
            with self._lock():
                state = self._read()
                match = next(
                    (asset for asset in state.assets if asset.sha256 == sha), None
                )
                if match is not None:
                    if not (self.blobs / sha).is_file():
                        os.replace(tmp, self.blobs / sha)
                    if not match.thumbnail_url:
                        _atomic_write(self.thumbnails / f"{sha}.jpg", jpeg)
                        match.thumbnail_url = f"/api/assets/{sha}/thumbnail"
                        for key, value in cover.items():
                            setattr(match, key, value)
                        self._save(state)
                    return match
                asset = RawAsset(
                    **_metadata(index.clock, sha, cover),
                    clock=index.basis,
                    discarded_packets=index.discarded,
                    name=name,
                    sha256=sha,
                    size_bytes=size,
                    media_type=media_type,
                    media_url="/api/media/" + sha,
                )
                # Register only when every backing file is complete.
                os.replace(tmp, self.blobs / sha)
                _atomic_write(
                    self.clocks / f"{sha}.json", index.clock.model_dump_json().encode()
                )
                _atomic_write(self.thumbnails / f"{sha}.jpg", jpeg)
                state.assets.append(asset)
                self._save(state)
                return asset
        except av.FFmpegError as exc:
            raise ValueError("Unable to decode the uploaded video") from exc
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def media(self, sha: str) -> tuple[Path, RawAsset]:
        asset = next((a for a in self.snapshot().assets if a.sha256 == sha), None)
        if asset is None:
            raise KeyError(sha)
        path = self.blobs / asset.sha256
        if not path.is_file():
            raise KeyError("Indexed media file is missing")
        return path, asset

    def thumbnail(self, sha: str) -> Path:
        _, asset = self.media(sha)
        path = self.thumbnails / f"{asset.sha256}.jpg"
        if not path.is_file():
            raise KeyError("Thumbnail is missing")
        return path

    def clock_path(self, asset_id: str) -> Path:
        asset = by_id(self.snapshot().assets, asset_id)
        path = self.clocks / f"{asset.sha256}.json"
        if not path.is_file():
            raise KeyError("Clock table is missing")
        return path

    @staticmethod
    @lru_cache(maxsize=32)
    def _clock(path: Path, asset_id: str) -> VideoClock:
        # asset_id changes when the same bytes are imported after deletion.
        try:
            data = path.read_bytes()
        except FileNotFoundError as exc:
            raise KeyError(f"Missing frame clock for {asset_id}") from exc
        return VideoClock.model_validate_json(data)

    def clock(self, asset: RawAsset) -> VideoClock:
        return self._clock(self.clocks / f"{asset.sha256}.json", asset.id)
