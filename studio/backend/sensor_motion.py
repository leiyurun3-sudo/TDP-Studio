"""Exact native timestamps, separate axes and independent nearest-sample lookup."""

from __future__ import annotations

import csv
import math
from bisect import bisect_left
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path


def seconds_ns(text: str) -> int:
    try:
        value = Decimal(text) * 1_000_000_000
        if (
            not value.is_finite()
            or value != value.to_integral_value()
            or abs(value) > 2**63 - 1
        ):
            raise ValueError("timestamp exceeds nanosecond precision or int64 range")
        return int(value)
    except InvalidOperation as error:
        raise ValueError(f"invalid source timestamp {text!r}") from error


@dataclass(frozen=True)
class MotionRow:
    line: int
    text: str
    timestamp: int
    axes: tuple[float, float, float]


class MotionStream:
    def __init__(self, path: Path, unit: str, whitespace=False):
        self.path, self.unit, self.rows, self.times = path, unit, [], []
        with path.open(encoding="utf-8-sig") as f:
            for line_number, raw in enumerate(f, 1):
                if not raw.strip() or raw.lstrip().startswith("#"):
                    continue
                parts = raw.split() if whitespace else next(csv.reader([raw]))
                if len(parts) != 4:
                    raise ValueError(f"{path.name}:{line_number}: expected time,x,y,z")
                stamp = seconds_ns(parts[0])
                axes = tuple(float(v) for v in parts[1:])
                if self.times and stamp <= self.times[-1]:
                    raise ValueError(
                        f"{path.name}:{line_number}: non-increasing source time"
                    )
                if not all(map(math.isfinite, axes)):
                    raise ValueError(
                        f"{path.name}:{line_number}: non-finite measurement"
                    )
                if len(self.rows) >= 1_000_000:
                    raise ValueError("该开发版每路惯性流最多接收一百万行")
                self.rows.append(MotionRow(line_number, parts[0], stamp, axes))
                self.times.append(stamp)

    def match(self, reference_ns: int, tolerance_ns: int, offset_ns: int):
        target = reference_ns - offset_ns
        i = bisect_left(self.times, target)
        candidates = self.rows[max(0, i - 1) : i + 1]
        if not candidates:
            return None
        row = min(candidates, key=lambda r: (abs(r.timestamp - target), r.timestamp))
        delta = row.timestamp - target
        if abs(delta) > tolerance_ns:
            return None
        return {
            "file": self.path.name,
            "line": row.line,
            "timestamp_s": row.text,
            "timestamp_ns": str(row.timestamp),
            "delta_ns": str(delta),
            "delta_ms": delta / 1e6,
            "values": row.axes,
            "unit": self.unit,
        }
