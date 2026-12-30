import csv
import hashlib
import io
import json
from zipfile import ZipFile

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from studio.backend.main import create_app
from studio.backend.sensor_catalog import DEMO_DIR
from studio.backend.sensor_demo import prepare
from studio.backend.sensor_motion import MotionStream, seconds_ns


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    root = tmp_path_factory.mktemp("public-sensor-demo")
    inputs, store = root / "captures", root / "workspace"
    runs = prepare(inputs, store)
    return inputs, store, runs


def test_empty_installation(tmp_path, monkeypatch):
    monkeypatch.setenv("TDP_SENSOR_INPUTS", str(tmp_path / "new-inputs"))
    with TestClient(create_app(tmp_path / "workspace")) as client:
        assert client.get("/api/sensors/sources").json() == {"sources": []}
        assert client.get("/api/sensors/runs").json() == []
        assert client.get("/api/workspace").status_code == 200


def test_generator_is_idempotent(demo):
    inputs, store, runs = demo
    assert [r["id"] for r in prepare(inputs, store)] == [r["id"] for r in runs]
    assert json.loads((inputs / DEMO_DIR / "SOURCE.json").read_text("utf8"))[
        "synthetic"
    ]


def test_review_delivery_from_synthetic_capture(demo, monkeypatch):
    inputs, store, (report, _) = demo
    monkeypatch.setenv("TDP_SENSOR_INPUTS", str(inputs))
    with TestClient(create_app(store)) as client:
        endpoint = "/api/sensors/runs/" + report["id"]
        rows = client.get(endpoint).json()["rows"]
        assert report["scanned"] == 36 and report["kept"] == 33
        assert [row["source_frame"] for row in rows if not row["kept"]] == [9, 22, 27]
        assert all(row["clock"] == "synthetic_session" for row in rows)
        assert client.get(endpoint + "/verify").json()["verified"]
        review = client.post(endpoint + "/review").json()
        assert review["sample"] == client.post(endpoint + "/review").json()["sample"]
        with ZipFile(io.BytesIO(client.get(endpoint + "/download").content)) as z:
            assert json.loads(z.read("run.json"))["source"]["synthetic"] is True
            assert (
                json.loads(z.read("bundle/manifest.json"))["source_description"][
                    "synthetic"
                ]
                is True
            )
            sums = json.loads(z.read("delivery-sha256.json"))
            assert set(sums) == set(z.namelist()) - {"delivery-sha256.json"}
            for name, checksum in sums.items():
                data = z.read(name)
                assert hashlib.sha256(data).hexdigest() == checksum
                if name.endswith((".json", ".jsonl")):
                    text = data.decode().replace("\\\\", "/")
                    assert (
                        inputs.as_posix() not in text and store.as_posix() not in text
                    )
            imu = list(csv.DictReader(io.StringIO(z.read("aligned-imu.csv").decode())))
            manifest = [
                json.loads(line)
                for line in z.read("bundle/observations.jsonl").splitlines()
            ]
            assert len(imu) == len(manifest) == 33
            assert manifest[0]["provenance"]["source_root"] == DEMO_DIR
            selection = next(row for row in rows if row["source_frame"] == 4)
            record = manifest[selection["review_frame"]]
            assert (
                record["observation_id"]
                == imu[selection["review_frame"]]["observation_id"]
                == selection["observation_id"]
            )
            assert (
                str(seconds_ns(selection["time_text"]))
                == imu[selection["review_frame"]]["time_ns"]
            )
            ref = inputs / DEMO_DIR / selection["depth_ref"]
            raw = cv2.imdecode(
                np.frombuffer(ref.read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED
            )
            with np.load(
                io.BytesIO(z.read("bundle/" + record["payload_file"])),
                allow_pickle=False,
            ) as arrays:
                depthkey = next(
                    a["array_key"] for a in record["arrays"] if a["role"] == "depth"
                )
                np.testing.assert_array_equal(raw, arrays[depthkey])
            assert review["sample"] in z.read("tdp-annotations.json").decode()


def test_cloud_lineage(demo, monkeypatch):
    inputs, store, (_, report) = demo
    monkeypatch.setenv("TDP_SENSOR_INPUTS", str(inputs))
    with TestClient(create_app(store)) as client:
        endpoint = "/api/sensors/runs/" + report["id"]
        assert client.post(endpoint + "/review").status_code == 422
        with ZipFile(io.BytesIO(client.get(endpoint + "/download").content)) as z:
            source = json.loads(z.read("cloud/manifest.json"))["source"]
            assert (
                source["source_path"] == f"{DEMO_DIR}/reference.xyz"
                and source["source_unit"] == "m"
            )
            native = np.loadtxt(inputs / source["source_path"])
            with np.load(
                io.BytesIO(z.read("cloud/cloud.npz")), allow_pickle=False
            ) as arrays:
                np.testing.assert_allclose(
                    arrays["points_m"], native[arrays["source_indices"]], atol=1e-6
                )
                assert 0 < len(arrays["points_m"]) == report["kept"] < report["scanned"]


def test_integer_timestamps_and_ties(tmp_path):
    raw = tmp_path / "measurement.csv"
    raw.write_text(
        "1305031102.000000010,1,2,3\n1305031102.000000030,4,5,6\n", encoding="ascii"
    )
    stream = MotionStream(raw, "m/s²")
    stamp = seconds_ns("1305031102.000000020")
    assert stream.match(stamp, 9, 0) is None
    assert stream.match(stamp, 10, 0)["timestamp_ns"] == str(stamp - 10)
    assert stream.match(stamp, 0, -10)["values"] == (4, 5, 6)
