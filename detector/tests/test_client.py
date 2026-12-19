import base64
import json
import sys
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest

from lifelink_detector.client import DeliveryError, IncidentClient, build_payload, encode_snapshot, snapshot_b64
from lifelink_detector.types import DetectedEvent

BACKEND = Path(__file__).resolve().parents[2] / "backend"


def collision_event():
    return DetectedEvent("collision", 2.4, 0.9, (1, 2), ["car", "truck"],
                         {"impact_speed_kmh": 41.0, "rider_down": False,
                          "motionless_seconds": 3.5, "vehicle_overturned": False}, "collision-1")


def fall_event():
    return DetectedEvent("fallen_rider", 6.3, 0.75, (3, 4), ["two_wheeler"],
                         {"impact_speed_kmh": None, "rider_down": True,
                          "motionless_seconds": 2.0, "vehicle_overturned": False}, "fallen_rider-2")


def noisy_frame(w=1280, h=720):
    return np.random.default_rng(0).integers(0, 255, (h, w, 3), dtype=np.uint8)


def test_snapshot_is_small_jpeg_downscaled():
    raw = base64.b64decode(snapshot_b64(noisy_frame()))
    assert raw[:2] == b"\xff\xd8" and len(raw) < 2_000_000
    assert cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR).shape[1] == 960


def test_snapshot_lowers_quality_to_fit_limit():
    big = encode_snapshot(noisy_frame(), quality=80)
    small = encode_snapshot(noisy_frame(), quality=80, max_bytes=len(big) - 1)
    assert len(small) < len(big)
    with pytest.raises(ValueError):
        encode_snapshot(noisy_frame(), max_bytes=10)


@pytest.mark.parametrize("events,title", [
    ([collision_event()], "Dashcam: collision involving car and truck"),
    ([fall_event()], "Dashcam: two-wheeler fallen, rider down"),
    ([collision_event(), fall_event()],
     "Dashcam: collision involving car and truck and two-wheeler, rider down"),
])
def test_payload_validates_against_backend_model(events, title):
    sys.path.insert(0, str(BACKEND))
    try:
        from app.models import IncidentCreate
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"backend models not importable: {exc}")
    finally:
        sys.path.remove(str(BACKEND))
    payload = build_payload(events, 17.385, 78.4867, snapshot_b64(noisy_frame()), "dashcam-01")
    model = IncidentCreate.model_validate(payload)
    assert model.title == title
    assert model.signals.source == "dashcam"
    assert len(base64.b64decode(model.snapshot_b64)) < 2_000_000


def test_payload_merges_events():
    p = build_payload([collision_event(), fall_event()], 1.0, 2.0)
    s = p["signals"]
    assert s["rider_down"] and s["impact_speed_kmh"] == 41.0
    assert s["motionless_seconds"] == 3.5 and s["detector_confidence"] == 0.9
    assert "snapshot_b64" not in p
    with pytest.raises(ValueError):
        build_payload([], 0, 0)


def make_client(handler, sleeps):
    return IncidentClient("http://api/", transport=httpx.MockTransport(handler),
                          backoff_s=0.5, sleep=sleeps.append)


def test_retries_5xx_then_succeeds():
    calls, sleeps = [], []

    def handler(req):
        calls.append(req)
        return httpx.Response(500) if len(calls) < 3 else httpx.Response(201, json={"id": "inc-1"})
    assert make_client(handler, sleeps).send({"lat": 1}) == {"id": "inc-1"}
    assert len(calls) == 3 and sleeps == [0.5, 1.0]
    assert str(calls[0].url) == "http://api/api/incidents"
    assert json.loads(calls[0].content) == {"lat": 1}


def test_retries_network_errors_then_gives_up():
    calls, sleeps = [], []

    def handler(req):
        calls.append(1)
        raise httpx.ConnectError("refused")
    with pytest.raises(DeliveryError, match="3 attempts"):
        make_client(handler, sleeps).send({})
    assert len(calls) == 3 and len(sleeps) == 2


def test_4xx_is_not_retried():
    calls, sleeps = [], []

    def handler(req):
        calls.append(1)
        return httpx.Response(422, text="bad")
    with pytest.raises(DeliveryError, match="422"):
        make_client(handler, sleeps).send({})
    assert len(calls) == 1 and sleeps == []


def test_dry_run_prints_and_does_not_post(capsys):
    def handler(req):
        raise AssertionError("must not be called")
    c = IncidentClient("http://api", dry_run=True, transport=httpx.MockTransport(handler))
    assert c.send({"lat": 1, "snapshot_b64": "AAAA"}) is None
    out = capsys.readouterr().out
    assert '"lat": 1' in out and "AAAA" not in out
