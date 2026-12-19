"""Build ``IncidentCreate`` payloads and POST them to the LIFE-LINK backend."""
from __future__ import annotations

import base64
import json
import logging
import sys
import time
from typing import Any, Callable, Optional, Sequence, TextIO

import cv2
import httpx
import numpy as np

from .types import DetectedEvent

log = logging.getLogger("lifelink_detector")

MAX_SNAPSHOT_BYTES = 2_000_000
_LABELS = {"two_wheeler": "two-wheeler", "auto_rickshaw": "auto-rickshaw"}


class DeliveryError(RuntimeError):
    """The incident could not be delivered (rejected, or retries exhausted)."""


# --------------------------------------------------------------------------- #
# Snapshot
# --------------------------------------------------------------------------- #
def encode_snapshot(frame: np.ndarray, max_width: int = 960, quality: int = 80,
                    max_bytes: int = MAX_SNAPSHOT_BYTES) -> bytes:
    """Downscale to ``max_width`` and JPEG-encode, lowering quality if too big."""
    h, w = frame.shape[:2]
    if w > max_width:
        frame = cv2.resize(frame, (max_width, round(h * max_width / w)),
                           interpolation=cv2.INTER_AREA)
    while True:
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            raise ValueError("JPEG encoding failed")
        if len(buf) <= max_bytes:
            return buf.tobytes()
        if quality <= 30:
            raise ValueError(f"snapshot still {len(buf)} bytes at JPEG quality {quality}")
        quality -= 10


def snapshot_b64(frame: np.ndarray, **kwargs: Any) -> str:
    return base64.b64encode(encode_snapshot(frame, **kwargs)).decode("ascii")


# --------------------------------------------------------------------------- #
# Payload
# --------------------------------------------------------------------------- #
def _label(kind: str) -> str:
    return _LABELS.get(kind, kind)


def _title(events: Sequence[DetectedEvent], vehicles: list[str], rider_down: bool) -> str:
    fallen = [e for e in events if e.kind == "fallen_rider"]
    collision = [e for e in events if e.kind == "collision"]
    if collision:
        title = "Dashcam: collision"
        if vehicles:
            title += " involving " + " and ".join(_label(v) for v in vehicles[:3])
        if rider_down:
            title += ", rider down"
        return title
    if fallen:
        bike = next((v for v in fallen[0].vehicles if v in ("two_wheeler", "bicycle")), "two_wheeler")
        return f"Dashcam: {_label(bike)} fallen, rider down"
    return "Dashcam: possible incident"


def build_payload(events: Sequence[DetectedEvent], lat: float, lon: float,
                  snapshot: Optional[str] = None, reporter_id: Optional[str] = None) -> dict[str, Any]:
    """Merge one or more events of the same incident into an ``IncidentCreate`` body.

    Callers should pass events refreshed with ``engine.refresh`` so that
    ``motionless_seconds`` is current.  Merging: vehicles are unioned, flags
    OR-ed, impact speed / motionless time / confidence take the maximum.
    """
    if not events:
        raise ValueError("build_payload needs at least one event")
    vehicles = list(dict.fromkeys(v for e in events for v in e.vehicles))
    impacts = [e.estimates["impact_speed_kmh"] for e in events
               if e.estimates.get("impact_speed_kmh") is not None]
    rider_down = any(e.estimates.get("rider_down") for e in events)
    notes = "; ".join(f"{e.kind} at t={e.t:.1f}s (rule confidence {e.confidence:.2f})" for e in events)
    payload: dict[str, Any] = {
        "lat": lat,
        "lon": lon,
        "signals": {
            "source": "dashcam",
            "vehicles": vehicles,
            "impact_speed_kmh": max(impacts) if impacts else None,
            "rider_down": rider_down,
            "motionless_seconds": max(e.estimates.get("motionless_seconds", 0.0) for e in events),
            "vehicle_overturned": any(e.estimates.get("vehicle_overturned") for e in events),
            "detector_confidence": max(e.confidence for e in events),
        },
        "title": _title(events, vehicles, rider_down)[:140],
        "notes": ("Automatic rule-based detection, not verified by a person. " + notes
                  + ". Impact speed is a rough estimate from box motion.")[:1000],
        "reporter_id": reporter_id,
    }
    if snapshot is not None:
        payload["snapshot_b64"] = snapshot
    return payload


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
class IncidentClient:
    """POSTs payloads to ``{api_url}/api/incidents`` with retry and backoff.

    Retries (``attempts`` tries in total, ``backoff_s * 2**n`` between them) on
    network errors, HTTP 5xx and 429.  Other 4xx responses are not retried.
    With ``dry_run`` nothing is sent; the payload is printed instead.
    """

    def __init__(self, api_url: str, *, dry_run: bool = False, attempts: int = 3,
                 backoff_s: float = 1.0, timeout_s: float = 10.0,
                 transport: Optional[httpx.BaseTransport] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 out: Optional[TextIO] = None) -> None:
        self.url = api_url.rstrip("/") + "/api/incidents"
        self.dry_run = dry_run
        self.attempts, self.backoff_s = attempts, backoff_s
        self._timeout, self._transport, self._sleep = timeout_s, transport, sleep
        self._out = out or sys.stdout

    def send(self, payload: dict[str, Any]) -> Optional[dict[str, Any]]:
        if self.dry_run:
            shown = dict(payload)
            if shown.get("snapshot_b64"):
                shown["snapshot_b64"] = f"<jpeg, {len(shown['snapshot_b64'])} base64 chars>"
            print(json.dumps(shown, indent=2), file=self._out)
            return None

        last_error = "no attempt made"
        with httpx.Client(transport=self._transport, timeout=self._timeout) as http:
            for attempt in range(1, self.attempts + 1):
                try:
                    resp = http.post(self.url, json=payload)
                except httpx.TransportError as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                else:
                    if resp.status_code < 300:
                        return resp.json()
                    last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
                    if resp.status_code < 500 and resp.status_code != 429:
                        raise DeliveryError(f"rejected by server ({last_error})")
                if attempt < self.attempts:
                    delay = self.backoff_s * 2 ** (attempt - 1)
                    log.warning("POST %s failed (%s); retrying in %.1fs", self.url, last_error, delay)
                    self._sleep(delay)
        raise DeliveryError(f"gave up after {self.attempts} attempts ({last_error})")
