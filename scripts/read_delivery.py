"""Read a local TDP delivery offline. Select a retained video frame by its review index."""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np


def read_observation(archive, frame):
    selection = [
        json.loads(line) for line in archive.read("selection.jsonl").splitlines()
    ]
    kept = [row for row in selection if row["kept"]]
    if not 0 <= frame < len(kept):
        raise ValueError(f"review frame {frame} is outside 0..{len(kept) - 1}")
    row = kept[frame]
    entries = [
        json.loads(line)
        for line in archive.read("bundle/observations.jsonl").splitlines()
    ]
    entry = entries[frame]
    if entry["observation_id"] != row["observation_id"] or row["review_frame"] != frame:
        raise ValueError("frame mapping differs between the selection and bundle")
    data = io.BytesIO(archive.read("bundle/" + entry["payload_file"]))
    with np.load(data, allow_pickle=False) as payload:
        arrays = {
            item["source_key"]: payload[item["array_key"]] for item in entry["arrays"]
        }
    sensors = None
    if "aligned-imu.csv" in archive.namelist():
        table = csv.DictReader(
            io.StringIO(archive.read("aligned-imu.csv").decode("utf8"))
        )
        sensors = next(r for r in table if r["observation_id"] == row["observation_id"])
    return row, arrays, sensors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path)
    parser.add_argument("--review-frame", type=int, default=0)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    with ZipFile(args.zip) as archive:
        report = json.loads(archive.read("run.json"))
        result = {
            "source": report["source"]["title"],
            "kept": report["kept"],
            "dropped": report["dropped"],
        }
        if args.verify:
            sums = json.loads(archive.read("delivery-sha256.json"))
            if set(sums) != set(archive.namelist()) - {"delivery-sha256.json"}:
                raise ValueError(
                    "archive member list differs from the delivery manifest"
                )
            for path, expected in sums.items():
                with archive.open(path) as data:
                    if hashlib.file_digest(data, "sha256").hexdigest() != expected:
                        raise ValueError("integrity mismatch: " + path)
            result["verified_files"] = len(sums)
        if report["source"]["kind"] != "cloud" and report["kept"]:
            row, arrays, imu = read_observation(archive, args.review_frame)
            result.update(
                source_frame=row["source_frame"],
                time_ns=row["time_ns"],
                imu=imu,
                arrays={
                    k: {"dtype": str(v.dtype), "shape": v.shape}
                    for k, v in arrays.items()
                },
            )
        elif "cloud/cloud.npz" in archive.namelist():
            with np.load(
                io.BytesIO(archive.read("cloud/cloud.npz")), allow_pickle=False
            ) as cloud:
                result["arrays"] = {
                    k: {"dtype": str(cloud[k].dtype), "shape": cloud[k].shape}
                    for k in cloud.files
                }
        elif "cloud/manifest.json" in archive.namelist():
            result["native_cloud"] = json.loads(archive.read("cloud/manifest.json"))[
                "arrays"
            ]
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
