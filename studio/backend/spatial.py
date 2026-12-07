"""Geometry observations anchored to the decoded image and the original frame index."""

from itertools import pairwise

MAX_OBSERVATIONS = 512
MAX_VERTICES = 128


def observation_schema():
    point = {
        "type": "array",
        "minItems": 2,
        "maxItems": 2,
        "items": {"type": "number", "minimum": 0, "maximum": 1},
    }
    properties = {
        "slot": {"type": "string", "minLength": 1, "maxLength": 80},
        "frame": {"type": "integer", "minimum": 0},
        "track_id": {"type": "string", "minLength": 1, "maxLength": 120},
        "label": {"type": "string", "minLength": 1, "maxLength": 120},
        "kind": {"type": "string", "enum": ["point", "box", "polyline", "polygon"]},
        "points": {
            "type": "array",
            "minItems": 1,
            "maxItems": MAX_VERTICES,
            "items": point,
        },
        "visibility": {"type": "string", "enum": ["visible", "occluded"]},
    }
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def spatial_field(title="画面标注", *, min_items=0, max_items=MAX_OBSERVATIONS):
    return {
        "title": title,
        "type": "array",
        "x-widget": "spatial_observations",
        "minItems": min_items,
        "maxItems": max_items,
        "items": observation_schema(),
    }


def complete_spatial_schema(prop):
    canonical = observation_schema()
    items = prop.get("items", canonical)
    if items != {"type": "object"} and items != canonical:
        raise ValueError("空间观测的 items 须使用平台的标准字段")
    prop["items"] = canonical
    prop.setdefault("maxItems", MAX_OBSERVATIONS)


def validate_geometry(kind, points):
    # The stored answer schema already checks arity, types and normalized bounds.
    if kind == "point":
        if len(points) != 1:
            raise ValueError("点标注需要一个坐标")
    elif kind == "box":
        if len(points) != 2:
            raise ValueError("框标注需要左上角和右下角")
        (left, top), (right, bottom) = points
        if not (left < right and top < bottom):
            raise ValueError("框的左上角须位于右下角的左上方")
    elif kind == "polyline":
        if len(points) < 2 or any(a == b for a, b in pairwise(points)):
            raise ValueError("折线需要至少两个点，相邻顶点须区分")
    elif kind == "polygon":
        if len({tuple(point) for point in points}) != len(points) or len(points) < 3:
            raise ValueError("多边形需要至少三个不同顶点，闭合边由系统生成")
        shoelace = sum(
            x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in pairwise([*points, points[0]])
        )
        if not shoelace:
            raise ValueError("多边形的面积须大于零")


def validate_observations(rows, ranges):
    seen = set()
    for row in rows:
        slot, frame, track = row["slot"], row["frame"], row["track_id"]
        bounds = ranges.get(slot)
        if (
            type(frame) is not int
            or bounds is None
            or not bounds[0] <= frame <= bounds[1]
        ):
            raise ValueError("空间标注需要样本共同播放区内的原片整数帧号和机位")
        if not track.strip() or not row["label"].strip():
            raise ValueError("对象编号和标签须有文字")
        key = slot, frame, track
        if key in seen:
            raise ValueError("同一机位和原片帧内的对象编号须唯一")
        seen.add(key)
        validate_geometry(row["kind"], row["points"])
