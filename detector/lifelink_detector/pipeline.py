"""Video loop: frames -> tracker backend -> rule engine -> incident reports."""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field
from typing import Any, Optional, Union

import cv2
import numpy as np

from .backends import TrackerBackend
from .client import DeliveryError, IncidentClient, build_payload, snapshot_b64
from .gps import GpsSource
from .rules import AccidentRuleEngine
from .types import DetectedEvent, Observation

log = logging.getLogger("lifelink_detector")


@dataclass
class PipelineConfig:
    confirm_seconds: float = 4.0   # video time to wait after the first escalating event
    cooldown_s: float = 30.0       # video time during which no further incident is opened
    realtime: bool = False         # throttle file playback to its fps
    reporter_id: str = "dashcam-01"
    max_snapshot_width: int = 960
    jpeg_quality: int = 80
    show: bool = False


@dataclass
class Report:
    payload: dict[str, Any]
    events: list[DetectedEvent]
    delivered: bool
    response: Optional[dict[str, Any]] = None
    error: Optional[str] = None


@dataclass
class PipelineResult:
    frames: int = 0
    events: list[DetectedEvent] = field(default_factory=list)  # everything that fired
    reports: list[Report] = field(default_factory=list)        # incidents opened


@dataclass
class _Pending:
    first_t: float
    snapshot: str
    events: list[DetectedEvent]


class SourceError(RuntimeError):
    pass


def open_source(source: Union[str, int]) -> tuple[cv2.VideoCapture, Optional[float]]:
    """Open a file, URL or camera index.  Returns (capture, fps or None).

    ``None`` fps means "use the wall clock" (cameras and streams that report
    no usable frame rate).
    """
    if isinstance(source, str) and source.isdigit():
        source = int(source)
    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise SourceError(f"cannot open video source {source!r}")
    fps = cap.get(cv2.CAP_PROP_FPS)
    usable = isinstance(source, str) and math.isfinite(fps) and fps >= 1.0
    return cap, (fps if usable else None)


def draw_overlay(frame: np.ndarray, observations: list[Observation],
                 events: list[DetectedEvent]) -> np.ndarray:
    out = frame.copy()
    for ob in observations:
        x1, y1, x2, y2 = (int(v) for v in ob.box)
        cv2.rectangle(out, (x1, y1), (x2, y2), (255, 255, 255), 1)
        cv2.putText(out, f"{ob.cls}#{ob.track_id}", (x1, max(10, y1 - 3)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 255), 1, cv2.LINE_AA)
    for i, ev in enumerate(events):
        cv2.putText(out, f"{ev.kind} {ev.confidence:.2f}", (8, 20 + 18 * i),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2, cv2.LINE_AA)
    return out


class DetectorPipeline:
    def __init__(self, backend: TrackerBackend, engine: AccidentRuleEngine,
                 client: IncidentClient, gps: GpsSource,
                 config: Optional[PipelineConfig] = None) -> None:
        self.backend, self.engine, self.client, self.gps = backend, engine, client, gps
        self.cfg = config or PipelineConfig()

    def run(self, source: Union[str, int]) -> PipelineResult:
        cap, fps = open_source(source)
        result = PipelineResult()
        pending: Optional[_Pending] = None
        cooldown_until = -math.inf
        wall_start = time.monotonic()
        recent: list[DetectedEvent] = []  # events to annotate in --show mode
        show = self.cfg.show
        t = 0.0
        try:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                t = result.frames / fps if fps else time.monotonic() - wall_start
                result.frames += 1
                if self.cfg.realtime and fps:
                    delay = wall_start + t - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)

                observations = self.backend.process(frame, t)
                for ev in self.engine.update(t, observations):
                    result.events.append(ev)
                    log.info("t=%.2fs %s conf=%.2f tracks=%s%s", t, ev.kind, ev.confidence,
                             list(ev.track_ids), "" if ev.escalates else " (advisory)")
                    if not ev.escalates:
                        continue
                    if pending is not None:
                        pending.events.append(ev)  # same incident: merge
                    elif t >= cooldown_until:
                        pending = _Pending(t, snapshot_b64(
                            frame, max_width=self.cfg.max_snapshot_width,
                            quality=self.cfg.jpeg_quality), [ev])
                        recent = [ev]
                    else:
                        log.info("ignored during cooldown (%.1fs left)", cooldown_until - t)

                if pending is not None and t - pending.first_t >= self.cfg.confirm_seconds:
                    result.reports.append(self._report(pending, t))
                    cooldown_until = t + self.cfg.cooldown_s
                    pending = None

                if show and not self._show(frame, observations, recent):
                    show = False
            if pending is not None:  # clip ended before the confirm window did
                result.reports.append(self._report(pending, t))
        finally:
            cap.release()
            if self.cfg.show:
                try:
                    cv2.destroyAllWindows()
                except cv2.error:
                    pass
        return result

    def _report(self, pending: _Pending, t: float) -> Report:
        events = [self.engine.refresh(e) for e in pending.events]
        lat, lon = self.gps.at(pending.first_t)
        payload = build_payload(events, lat, lon, pending.snapshot, self.cfg.reporter_id)
        try:
            response = self.client.send(payload)
        except DeliveryError as exc:
            log.error("incident not delivered: %s", exc)
            return Report(payload, events, delivered=False, error=str(exc))
        return Report(payload, events, delivered=not self.client.dry_run, response=response)

    def _show(self, frame: np.ndarray, observations: list[Observation],
              events: list[DetectedEvent]) -> bool:
        try:
            cv2.imshow("lifelink-detector", draw_overlay(frame, observations, events))
            cv2.waitKey(1)
            return True
        except cv2.error:
            log.warning("--show needs a GUI-enabled OpenCV build; continuing without a window")
            return False
