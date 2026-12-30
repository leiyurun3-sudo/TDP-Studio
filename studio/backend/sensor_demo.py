"""Generate a small, original inspection-bench capture and prepare the first review run."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
import yaml
from filelock import FileLock

from .sensor_catalog import DEMO_DIR, PROJECT, Catalog, Recipe, input_root
from .sensor_delivery import build_run

WIDTH, HEIGHT = 480, 300
FOCAL = 420.0
FRAMES, PERIOD_NS = 36, 50_000_000
ORIGIN_NS = 1_000_000_000
SOURCE_TAG = "tdp.synthetic.inspection-slide.v1"


def clock(ns: int) -> str:
    whole, fraction = divmod(ns, 1_000_000_000)
    return f"{whole}.{fraction:09d}"


def render(t: float) -> tuple[np.ndarray, np.ndarray]:
    """Sample parallel surfaces along calibrated camera rays; depth is optical Z in metres."""
    v, u = np.indices((HEIGHT, WIDTH), dtype=np.float32)
    rx, ry = (u - (WIDTH - 1) / 2) / FOCAL, (v - (HEIGHT - 1) / 2) / FOCAL
    camera_x = 0.085 * math.sin(2.4 * t)
    depth = np.full(rx.shape, 1.55, np.float32)
    image = np.empty((HEIGHT, WIDTH, 3), np.float32)

    def surface(z, shape, shade):
        x, y = camera_x + z * rx, z * ry
        keep = shape(x, y) & (depth >= z)
        rgb = np.broadcast_to(np.asarray(shade(x, y), dtype=np.float32), image.shape)
        image[keep] = rgb[keep]
        depth[keep] = z

    def rectangle(xc, yc, width, height):
        return lambda x, y: (
            (np.abs(x - xc) <= width / 2) & (np.abs(y - yc) <= height / 2)
        )

    def disk(xc, yc, radius):
        return lambda x, y: (x - xc) ** 2 + (y - yc) ** 2 <= radius**2

    def brushed(base):
        def color(x, y):
            light = (
                0.95
                + 0.04 * np.cos(5 * x - 2 * y)
                + 0.018 * np.sin(y * 930)
                + 0.009 * np.sin(x * 421 + y * 135)
            )
            return light[..., None] * np.asarray(base)

        return color

    def grid(x, y):
        fine = (np.abs((x + 0.025) % 0.05 - 0.025) < 0.0014) | (
            np.abs((y + 0.025) % 0.05 - 0.025) < 0.0014
        )
        coarse = (np.abs((x + 0.10) % 0.2 - 0.10) < 0.0022) | (
            np.abs((y + 0.10) % 0.2 - 0.10) < 0.0022
        )
        return (
            brushed((58, 86, 88))(x, y) + fine[..., None] * 11 + coarse[..., None] * 9
        )

    surface(1.55, lambda x, y: np.ones(x.shape, bool), grid)
    surface(1.46, rectangle(0, 0.015, 1.02, 0.61), brushed((59, 66, 68)))
    surface(1.45, rectangle(0, 0.015, 0.997, 0.594), brushed((178, 184, 177)))
    for x0 in (-0.457, 0.457):
        for y0 in (-0.239, 0.264):
            surface(1.44, disk(x0, y0, 0.016), brushed((68, 76, 77)))
            surface(
                1.439,
                lambda x, y, a=x0, b=y0: (
                    ((x - a) ** 2 + (y - b) ** 2 < 0.010**2)
                    & (np.abs(x - y - a + b) < 0.003)
                ),
                brushed((159, 166, 160)),
            )
    surface(1.37, rectangle(-0.19, 0.017, 0.39, 0.25), brushed((67, 80, 83)))
    surface(1.32, rectangle(-0.19, 0.012, 0.368, 0.225), brushed((84, 112, 121)))
    for x0 in (-0.29, -0.18, -0.07):
        surface(1.31, disk(x0, -0.019, 0.032), brushed((38, 54, 58)))
        surface(1.307, disk(x0, -0.019, 0.020), brushed((176, 177, 159)))
    surface(1.40, disk(0.222, 0.002, 0.147), brushed((96, 95, 78)))
    surface(1.29, disk(0.218, -0.004, 0.126), brushed((184, 140, 73)))
    surface(1.26, disk(0.218, -0.004, 0.103), brushed((202, 161, 94)))
    surface(1.25, disk(0.218, -0.004, 0.032), brushed((84, 83, 70)))
    rgb = np.clip(image, 0, 255).astype(np.uint8)

    def pixel(x, y, z):
        return (
            round((x - camera_x) * FOCAL / z + (WIDTH - 1) / 2),
            round(y * FOCAL / z + (HEIGHT - 1) / 2),
        )

    for i in range(41):
        x = -0.4 + i * 0.02
        cv2.line(
            rgb,
            pixel(x, 0.227, 1.45),
            pixel(x, 0.227 - (0.026 if i % 5 == 0 else 0.012), 1.45),
            (74, 82, 78),
            1,
            cv2.LINE_AA,
        )
    cv2.putText(
        rgb,
        "A-01",
        pixel(-0.34, 0.08, 1.32),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.37,
        (217, 222, 212),
        1,
        cv2.LINE_AA,
    )
    cv2.putText(
        rgb,
        "REF",
        pixel(0.16, 0.055, 1.26),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.32,
        (97, 73, 46),
        1,
        cv2.LINE_AA,
    )
    return rgb, np.rint(depth * 5000).astype(np.uint16)


def generate(inputs: Path) -> Path:
    inputs.mkdir(parents=True, exist_ok=True)
    target = inputs / DEMO_DIR
    with FileLock(str(inputs / (DEMO_DIR + ".lock"))):
        if target.exists():
            marker = target / "SOURCE.json"
            if (
                marker.is_file()
                and json.loads(marker.read_text("utf8")).get("id") == SOURCE_TAG
            ):
                return target
            raise ValueError("示例目录已存在且来源不符。请选择另一个输入目录。")
        with TemporaryDirectory(dir=inputs) as tmp:
            stage = Path(tmp) / "capture"
            for kind in ("rgb", "depth"):
                (stage / kind).mkdir(parents=True)
            indexes = {
                "rgb": ["# Synthetic camera clock"],
                "depth": ["# Synthetic depth clock"],
            }
            for i in range(FRAMES):
                rgb, depth = render(i * PERIOD_NS / 1e9)
                if i == 0:
                    v, u = np.mgrid[0:HEIGHT:5, 0:WIDTH:5]
                    z = depth[::5, ::5].astype(np.float64) / 5000
                    xyz = np.stack(
                        (
                            (u - (WIDTH - 1) / 2) * z / FOCAL,
                            (v - (HEIGHT - 1) / 2) * z / FOCAL,
                            z,
                        ),
                        axis=-1,
                    )
                    np.savetxt(stage / "reference.xyz", xyz.reshape(-1, 3), fmt="%.6f")
                # Two delayed depth measurements and one masked image model known acquisition faults.
                if i == 27:
                    depth[:, : WIDTH * 3 // 4] = 0
                delta_ns = (
                    24_000_000
                    if i in (9, 22)
                    else round(4_000_000 * math.sin(i * 0.57))
                )
                stamp = ORIGIN_NS + i * PERIOD_NS
                for kind, img, ns in (
                    ("rgb", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), stamp),
                    ("depth", depth, stamp + delta_ns),
                ):
                    filename = f"{kind}/{i:03}.png"
                    success, encoded = cv2.imencode(".png", img)
                    if not success:
                        raise ValueError(f"Unable to encode {filename}")
                    (stage / filename).write_bytes(encoded.tobytes())
                    indexes[kind].append(f"{clock(ns)} {filename}")
            for kind, lines in indexes.items():
                (stage / (kind + ".txt")).write_text(
                    "\n".join(lines) + "\n", encoding="utf8"
                )
            with (stage / "accelerometer.txt").open("w", encoding="utf8") as f:
                f.write(
                    "# Synthetic specific force in camera axes in m/s^2; positive Z faces the board.\n"
                )
                for i in range(FRAMES * 5 + 1):
                    ns = (
                        ORIGIN_NS + i * 10_000_000 + round(850_000 * math.sin(i * 0.43))
                    )
                    t = (ns - ORIGIN_NS) / 1e9
                    ax = -0.085 * (2.4**2) * math.sin(2.4 * t)
                    f.write(f"{clock(ns)} {ax:.7f} 0.0000000 -9.8066500\n")
            camera = {
                "width": WIDTH,
                "height": HEIGHT,
                "fx": FOCAL,
                "fy": FOCAL,
                "cx": (WIDTH - 1) / 2,
                "cy": (HEIGHT - 1) / 2,
                "depth_scale": 5000.0,
                "calibration_id": "synthetic-inspection-pinhole",
                "frame_id": "camera_optical",
            }
            (stage / "camera.yaml").write_text(
                yaml.safe_dump({"clock_domain": "synthetic_session", "camera": camera}),
                encoding="utf8",
            )
            (stage / "SOURCE.json").write_text(
                json.dumps(
                    {
                        "id": SOURCE_TAG,
                        "synthetic": True,
                        "description": "Original analytic moving camera over an inspection fixture, generated by TDP Studio.",
                        "delayed_depth_frames": [9, 22],
                        "masked_depth_frame": 27,
                    },
                    indent=2,
                ),
                encoding="utf8",
            )
            stage.rename(target)
    return target


def prepare(inputs: Path, store: Path):
    catalog = Catalog(inputs, store / "multimodal")
    generate(catalog.inputs)
    catalog.work.mkdir(parents=True, exist_ok=True)
    result = []
    with FileLock(str(catalog.work / "seed.lock")):
        history = [
            json.loads(p.read_text("utf8"))
            for p in (catalog.work / "runs").glob("*/run.json")
            if not p.parent.name.startswith(".")
        ]
        for recipe in (
            Recipe(
                source="inspection-slide",
                count=FRAMES,
                depth_ms=12,
                motion_ms=3,
                min_valid=0.65,
            ),
            Recipe(source="inspection-cloud", voxel_m=0.025),
        ):
            previous = next(
                (r for r in history if r["recipe"] == recipe.model_dump(mode="json")),
                None,
            )
            result.append(previous or build_run(catalog, recipe))
    return result


if __name__ == "__main__":
    root = Path(os.environ.get("TDP_STUDIO_STORE", PROJECT / "studio/data_store"))
    for run in prepare(input_root(), root):
        print(f"{run['source']['title']} · {run['kept']} / {run['scanned']}")
