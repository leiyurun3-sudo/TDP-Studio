"""Review explicit object observations at matching source frames."""

from collections import Counter
from dataclasses import dataclass, field
from math import hypot


def _box_iou(a, b):
    (x0, y0), (x1, y1) = a
    (u0, v0), (u1, v1) = b
    intersection = max(0.0, min(x1, u1) - max(x0, u0)) * max(
        0.0, min(y1, v1) - max(y0, v0)
    )
    union = (x1 - x0) * (y1 - y0) + (u1 - u0) * (v1 - v0) - intersection
    return intersection / union


@dataclass
class SpatialReview:
    observations: Counter = field(default_factory=Counter)
    paired_answers: int = 0
    manual_only: int = 0
    algorithm_only: int = 0
    shared: int = 0
    mismatches: int = 0
    point_pairs: int = 0
    point_error_sum_px: float = 0.0
    box_pairs: int = 0
    box_iou_sum: float = 0.0

    def observe(self, manual, algorithm, dimensions):
        for author, rows in (("human", manual), ("ai", algorithm)):
            if rows is not None:
                self.observations[author] += len(rows)
        if manual is None or algorithm is None:
            return
        self.paired_answers += 1

        def index(rows):
            return {(r["slot"], r["frame"], r["track_id"]): r for r in rows}

        left, right = index(manual), index(algorithm)
        self.manual_only += len(left.keys() - right.keys())
        self.algorithm_only += len(right.keys() - left.keys())
        for key in left.keys() & right.keys():
            self.shared += 1
            a, b = left[key], right[key]
            if any(a[name] != b[name] for name in ("label", "kind", "visibility")):
                self.mismatches += 1
                continue
            if a["visibility"] != "visible":
                continue
            if a["kind"] == "point":
                (x, y), (u, v) = a["points"][0], b["points"][0]
                width, height = dimensions[a["slot"]]
                self.point_error_sum_px += hypot((x - u) * width, (y - v) * height)
                self.point_pairs += 1
            elif a["kind"] == "box":
                self.box_iou_sum += _box_iou(a["points"], b["points"])
                self.box_pairs += 1

    def report(self):
        return {
            "manual_observations": self.observations["human"],
            "algorithm_observations": self.observations["ai"],
            "paired_answers": self.paired_answers,
            "manual_only": self.manual_only,
            "algorithm_only": self.algorithm_only,
            "shared": self.shared,
            "attribute_mismatches": self.mismatches,
            "point_pairs": self.point_pairs,
            "mean_point_error_px": self.point_error_sum_px / self.point_pairs
            if self.point_pairs
            else None,
            "box_pairs": self.box_pairs,
            "mean_box_iou": self.box_iou_sum / self.box_pairs
            if self.box_pairs
            else None,
        }
