"""Create two explicitly synthetic, playable cases using the public Studio API.

Run from the repository root with python -m studio.backend.seed_mock_data.
The side camera starts recording 0.4 s earlier; its native clock is 25 Hz
while the front camera is 20 Hz. The square at the upper left flashes at
the same physical event in both recordings after applying that offset.
"""

import json
import math
import os
import tempfile
from pathlib import Path

import av
import numpy as np
from fastapi.testclient import TestClient

WIDTH, HEIGHT = 640, 360
FRONT_RATE, SIDE_RATE = 20, 25
SIDE_LEAD = 0.4
DATA_A = "模拟 A · 双机位同步"
DATA_B = "模拟 B · 长视频切片"
HUMAN = "演示标注员"
MOCK = "模拟算法"


def line(image, a, b, color, width=1):
    """Rasterize a line between in-bounds coordinates."""
    x0, y0 = a
    x1, y1 = b
    count = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
    x = np.linspace(x0, x1, count).round().astype(int)
    y = np.linspace(y0, y1, count).round().astype(int)
    for dy in range(-width, width + 1):
        for dx in range(-width, width + 1):
            image[(y + dy).clip(0, HEIGHT - 1), (x + dx).clip(0, WIDTH - 1)] = color


def disc(image, center, radius, color):
    x, y = (round(value) for value in center)
    yy, xx = np.ogrid[-radius : radius + 1, -radius : radius + 1]
    image[y - radius : y + radius + 1, x - radius : x + radius + 1][
        xx**2 + yy**2 <= radius**2
    ] = color


def project(x, y, side):
    if side:
        x, y = 1 - y, x
    return (320 + (x - 0.5) * (305 + 220 * y), 82 + 205 * y)


def position(t, side):
    phase = t % 5
    x = 0.5 + 0.40 * math.sin(2.3 * phase)
    if t >= 5:
        x = 1 - x
    y = 0.5 + 0.37 * math.cos(2.7 * phase)
    return project(x, y, side)


def draw_counter(image, number):
    segments = (
        ((0, 0), (6, 0)),
        ((6, 0), (6, 7)),
        ((6, 7), (6, 14)),
        ((0, 14), (6, 14)),
        ((0, 7), (0, 14)),
        ((0, 0), (0, 7)),
        ((0, 7), (6, 7)),
    )
    digits = (
        "abcdef",
        "bc",
        "abdeg",
        "abcdg",
        "bcfg",
        "acdfg",
        "acdefg",
        "abc",
        "abcdefg",
        "abcdfg",
    )
    for i, digit in enumerate(f"{number:04d}"):
        x = 556 + i * 15
        for letter in digits[int(digit)]:
            (x1, y1), (x2, y2) = segments[ord(letter) - ord("a")]
            line(image, (x + x1, 25 + y1), (x + x2, 25 + y2), (190, 213, 223))


def draw_video(path, rate, side=False, long=False):
    bg = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
    bg[:] = (14, 26, 36) if not side else (22, 25, 41)
    grid = (37, 55, 65)
    for n in range(9):
        for a, b in [((n / 8, 0), (n / 8, 1)), ((0, n / 8), (1, n / 8))]:
            line(bg, project(*a, side), project(*b, side), grid, 0)
    paint = (114, 163, 172) if not side else (164, 148, 189)
    for a, b in [
        ((0, 0), (1, 0)),
        ((0, 1), (1, 1)),
        ((0, 0), (0, 1)),
        ((1, 0), (1, 1)),
        ((0, 0.5), (1, 0.5)),
        ((0.15, 0), (0.15, 1)),
        ((0.85, 0), (0.85, 1)),
    ]:
        line(bg, project(*a, side), project(*b, side), paint)
    # Camera identity bars; frame counter is the original zero-based index.
    bg[23:40, 82:88] = paint
    if side or long:
        bg[23:40, 94:100] = paint
    if long:
        bg[23:40, 106:112] = paint
    color = (246, 203, 96)
    with av.open(str(path), "w", options={"movflags": "+faststart"}) as container:
        stream = container.add_stream("libx264", rate=rate)
        stream.width, stream.height = WIDTH, HEIGHT
        stream.pix_fmt = "yuv420p"
        stream.options = {"preset": "veryfast", "crf": "21", "threads": "1"}
        frames = 10 * rate
        for i in range(frames):
            ticks = i - (round(SIDE_LEAD * rate) if side else 0)
            t = ticks / rate
            image = bg.copy()
            phase = t % 5
            flashing = any(start <= phase < start + 0.22 for start in (1.0, 2.5))
            image[17:47, 20:56] = (245, 207, 96) if flashing else (55, 72, 82)
            draw_counter(image, i)
            for step in range(9, 0, -1):
                disc(
                    image,
                    position(t - step * 0.032, side),
                    3,
                    (73 + 8 * (9 - step), 96, 89),
                )
            disc(image, position(t, side), 7, color)
            image[327:330, 32:608] = grid
            image[327:330, 32 : 32 + round(576 * i / (frames - 1))] = paint
            for packet in stream.encode(
                av.VideoFrame.from_ndarray(image, format="rgb24")
            ):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def choice_schema():
    return {
        "type": "object",
        "properties": {
            "cycle": {
                "title": "样本类别",
                "type": "string",
                "enum": list("ABCD"),
            }
        },
        "required": ["cycle"],
        "additionalProperties": False,
    }


def keyframe_schema():
    def event(title):
        return {
            "title": title,
            "type": "object",
            "x-widget": "keyframe_timestamp",
            "properties": {"slot": {"type": "string"}, "frame": {"type": "integer"}},
            "required": ["slot", "frame"],
            "additionalProperties": False,
        }

    return {
        "type": "object",
        "properties": {
            "first": event("第一次亮灯"),
            "second": event("第二次亮灯"),
        },
        "required": ["first", "second"],
        "additionalProperties": False,
    }


def seed(client):
    response = client.get("/api/workspace")
    response.raise_for_status()
    state = response.json()

    def ensure(collection, attributes, identity=None):
        fields = identity or attributes.keys()
        for item in state[collection]:
            if all(item.get(key) == attributes[key] for key in fields):
                return item
        response = client.post(f"/api/{collection}", json=attributes)
        response.raise_for_status()
        created = response.json()
        state[collection].append(created)
        return created

    with tempfile.TemporaryDirectory(
        prefix="studio-seed-", dir=get_temp_parent()
    ) as tmp:
        assets = []
        for name, rate, side, long in [
            ("synthetic-front-20hz.mp4", FRONT_RATE, False, False),
            ("synthetic-side-25hz.mp4", SIDE_RATE, True, False),
            ("synthetic-sequence-20hz.mp4", FRONT_RATE, False, True),
        ]:
            # The API deduplicates by content, not the user-visible filename.
            path = Path(tmp) / name
            draw_video(path, rate, side, long)
            with path.open("rb") as media:
                response = client.post(
                    "/api/assets", files={"file": (name, media, "video/mp4")}
                )
            response.raise_for_status()
            assets.append(response.json()["id"])

    dataset_a = ensure("datasets", {"name": DATA_A})
    dataset_b = ensure("datasets", {"name": DATA_B})
    ensure("annotators", {"name": HUMAN, "type": "human"})
    ensure("annotators", {"name": MOCK, "type": "ai"})
    for ds, name, schema, guidelines in [
        (
            dataset_a,
            "目标分区",
            choice_schema(),
            "在第一次亮灯时暂停，按正视图中目标所在的场地分区作答：A 左上、B 右上、C 左下、D 右下。侧视图用于核对亮灯时刻。",
        ),
        (
            dataset_b,
            "两次亮灯关键帧",
            keyframe_schema(),
            "分别记录左上角方灯两次由暗转亮的第一帧。",
        ),
    ]:
        ensure(
            "definitions",
            {
                "dataset_id": ds["id"],
                "name": name,
                "version": "1",
                "guidelines": guidelines,
                "schema": schema,
            },
            ("dataset_id", "name", "version"),
        )
    for index, start in enumerate((0, 5), 1):
        clips = []
        for asset, name, rate, lead in zip(
            assets,
            ("正视", "侧视", "连续记录"),
            (FRONT_RATE, SIDE_RATE, FRONT_RATE),
            (0, SIDE_LEAD, 0),
        ):
            clip = ensure(
                "clips",
                {
                    "name": f"{name} · 片段 {index}",
                    "asset_id": asset,
                    "start_frame": start * rate,
                    "end_frame": round((start + 4 + lead) * rate) - 1,
                },
            )
            clips.append(clip["id"])
        for ds, name, channels in [
            (
                dataset_a,
                f"同步视角 {index:02d}",
                [
                    {"slot": "view_front", "clip_id": clips[0], "offset_s": 0},
                    {"slot": "view_side", "clip_id": clips[1], "offset_s": SIDE_LEAD},
                ],
            ),
            (
                dataset_b,
                f"亮灯片段 {index:02d}",
                [{"slot": "view_main", "clip_id": clips[2], "offset_s": 0}],
            ),
        ]:
            ensure(
                "samples",
                {"dataset_id": ds["id"], "name": name, "channels": channels},
                ("dataset_id", "name"),
            )
    return {
        "datasets": [dataset_a["id"], dataset_b["id"]],
        "assets": assets,
        "source": "synthetic",
        "flash_times_in_each_sample_s": [1.0, 2.5],
        "side_camera_lead_s": SIDE_LEAD,
    }


def get_temp_parent():
    """Use the configured studio data volume for temporary encoded files."""
    store = Path(os.environ.get("TDP_STUDIO_STORE", "data_store")).resolve()
    store.parent.mkdir(parents=True, exist_ok=True)
    return str(store.parent)


if __name__ == "__main__":
    from .main import app

    with TestClient(app) as session:
        print(json.dumps(seed(session), ensure_ascii=False, indent=2))
