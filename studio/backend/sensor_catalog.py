"""Local capture profiles and operator-selected processing parameters."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from filelock import FileLock
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .repository import _atomic_write

PROJECT = Path(__file__).resolve().parents[2]
Kind = Literal["tum", "advio", "lerobot", "cloud"]


class DataModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class SourceInput(DataModel):
    title: str = Field(min_length=1, max_length=120)
    kind: Kind
    path: str = Field(min_length=1, max_length=500)
    calibration: str | None = Field(default=None, max_length=500)
    unit: Literal["m", "cm", "mm", "unknown"] = "unknown"
    frame: str | None = Field(default=None, max_length=100)
    basis: str | None = Field(default=None, max_length=350)

    @model_validator(mode="after")
    def require_metadata(self):
        if self.kind == "tum" and not self.calibration:
            raise ValueError("RGB-D 需要已配准的相机内参、深度标度和坐标系配置")
        if (
            self.kind == "cloud"
            and self.unit != "unknown"
            and not (self.frame and self.basis)
        ):
            raise ValueError("请填写点云坐标系和物理单位依据")
        return self


class Source(SourceInput):
    synthetic: bool | None = None
    id: str
    origin: str
    streams: list[str]


class Recipe(DataModel):
    source: str
    start: int = Field(default=0, ge=0, le=100_000, strict=True)
    count: int = Field(default=24, ge=1, le=240, strict=True)
    exclude_frames: list[Annotated[int, Field(strict=True, ge=0)]] = Field(
        default_factory=list, max_length=240, strict=True
    )
    episode: int = Field(default=0, ge=0, strict=True)
    every: int = Field(default=1, ge=1, le=240, strict=True)
    depth_ms: float = Field(default=20, ge=0, le=1000)
    motion_ms: float = Field(default=6, ge=0, le=1000)
    offset_us: int = Field(default=0, ge=-60_000_000, le=60_000_000, strict=True)
    offset_basis: str = Field(default="", max_length=300)
    min_valid: float = Field(default=0.5, ge=0, le=1)
    near_m: float = Field(default=0.2, gt=0, le=1000)
    far_m: float = Field(default=10, gt=0, le=10000)
    stride: int = Field(default=4, ge=1, le=64, strict=True)
    require_motion: bool = True
    require_state_action: bool = True
    drop_warnings: bool = False
    voxel_m: float | None = Field(default=None, gt=0, le=100)
    crop_min: tuple[float, float, float] | None = None
    crop_max: tuple[float, float, float] | None = None

    @model_validator(mode="after")
    def check_boundaries(self):
        if len(set(self.exclude_frames)) != len(self.exclude_frames) or any(
            n < 0 for n in self.exclude_frames
        ):
            raise ValueError("排除清单应为互不重复的非负源帧号")
        if self.near_m >= self.far_m:
            raise ValueError("深度上限须大于下限")
        if self.offset_us and not self.offset_basis.strip():
            raise ValueError("修改惯性时钟偏移需要填写校准依据")
        if (self.crop_min is None) != (self.crop_max is None):
            raise ValueError("空间裁剪需要同时填写最小点和最大点")
        if self.crop_min and any(x > y for x, y in zip(self.crop_min, self.crop_max)):
            raise ValueError("空间下界超出上界")
        return self


STREAMS = {
    "tum": ["RGB", "深度", "相机点云"],
    "advio": ["相机", "加速度", "角速度"],
    "lerobot": ["视频", "Parquet"],
    "cloud": ["XYZ"],
}
DEMO_DIR = "tdp-inspection-v1"
BUILTINS = [
    Source(
        id="inspection-slide",
        title="检验台横移",
        kind="tum",
        path=DEMO_DIR,
        calibration=f"{DEMO_DIR}/camera.yaml",
        origin="合成采集",
        synthetic=True,
        streams=[*STREAMS["tum"], "加速度"],
    ),
    Source(
        id="inspection-cloud",
        title="检验台参考扫描",
        kind="cloud",
        path=f"{DEMO_DIR}/reference.xyz",
        unit="m",
        frame="camera_optical",
        basis="Analytic pinhole projection of the synthetic inspection fixture, in metres.",
        origin="合成采集",
        synthetic=True,
        streams=["XYZ"],
    ),
]


def input_root() -> Path:
    import os

    return Path(
        os.environ.get("TDP_SENSOR_INPUTS", PROJECT / "local-data" / "sensor-inputs")
    )


def contained(base: Path, rel: str) -> Path:
    candidate = (base / rel).resolve()
    if (
        Path(rel).is_absolute()
        or not candidate.is_relative_to(base.resolve())
        or candidate == base.resolve()
    ):
        raise ValueError("数据路径需位于所配置的本地输入目录内")
    if not candidate.exists():
        raise ValueError(f"输入不存在：{rel}")
    return candidate


def write_json(path: Path, value) -> None:
    raw = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode(
        "utf-8"
    )
    _atomic_write(path, raw)


class Catalog:
    def __init__(self, inputs: Path, work: Path):
        self.inputs, self.work = inputs.resolve(), work.resolve()
        if self.work.is_relative_to(self.inputs) or self.inputs.is_relative_to(
            self.work
        ):
            raise ValueError("原始输入目录和交付目录需要彼此独立")

    def list(self):
        custom = self.work / "sources.json"
        registered = (
            json.loads(custom.read_text(encoding="utf-8")) if custom.exists() else []
        )
        return [s for s in BUILTINS if (self.inputs / s.path).exists()] + [
            Source.model_validate(item) for item in registered
        ]

    def get(self, source_id):
        for source in self.list():
            if source.id == source_id:
                return source
        raise KeyError(source_id)

    def calibration(self, src):
        if src.calibration == "@tum-registered":
            return PROJECT / "config/tum_rgbd.yaml"
        return contained(self.inputs, src.calibration)

    def add(self, request: SourceInput):
        from embodiedsense.core.config import load_config

        path = contained(self.inputs, request.path)
        required = {
            "tum": ["rgb.txt", "depth.txt"],
            "advio": ["frames.mov", "frames.csv", "accelerometer.csv", "gyro.csv"],
            "lerobot": ["meta/info.json"],
        }
        if request.kind == "cloud":
            if not path.is_file() or path.suffix.lower() not in {
                ".bin",
                ".xyz",
                ".ply",
                ".pcd",
                ".npy",
            }:
                raise ValueError("选择 BIN、XYZ、PLY、PCD 或 NPY 点云文件")
        else:
            for name in required[request.kind]:
                if not (path / name).is_file():
                    raise ValueError(f"该格式需要 {name}")
        if request.kind == "tum":
            load_config(self.calibration(request))
        streams = list(STREAMS[request.kind])
        if request.kind == "tum" and (path / "accelerometer.txt").exists():
            streams.append("加速度")
        self.work.mkdir(parents=True, exist_ok=True)
        with FileLock(str(self.work / "sources.lock")):
            existing = self.list()
            match = next(
                (
                    s
                    for s in existing
                    if s.model_dump(include=set(SourceInput.model_fields))
                    == request.model_dump()
                ),
                None,
            )
            if match:
                return match
            src = Source(
                **request.model_dump(),
                id=uuid4().hex,
                origin="本地登记",
                streams=streams,
            )
            custom = [
                s.model_dump() for s in existing if s.id not in {b.id for b in BUILTINS}
            ]
            write_json(self.work / "sources.json", [*custom, src.model_dump()])
        return src
