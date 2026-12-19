"""Tracker backends: frame -> list of tracked ``Observation``.

* ``YoloTracker`` wraps ultralytics (YOLO + ByteTrack) for real footage.
* ``BlobTracker`` finds saturated coloured rectangles; it exists only so the
  synthetic demo video can run the whole pipeline without weights or a GPU.
  It is a demo backend, not an accident detector and not a vehicle detector.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional, Protocol

import cv2
import numpy as np

from .types import Box, Observation


class TrackerBackend(Protocol):
    def process(self, frame: np.ndarray, t: float) -> list[Observation]: ...


# --------------------------------------------------------------------------- #
# YOLO
# --------------------------------------------------------------------------- #
_COCO_IDS = {0: "person", 1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}
_NAME_ALIASES = {
    "person": "person", "bicycle": "bicycle", "car": "car", "motorcycle": "motorcycle",
    "motorbike": "motorcycle", "bus": "bus", "truck": "truck",
    "auto_rickshaw": "auto_rickshaw", "auto-rickshaw": "auto_rickshaw",
    "auto rickshaw": "auto_rickshaw", "autorickshaw": "auto_rickshaw",
    "rickshaw": "auto_rickshaw",
}


class YoloTracker:
    """YOLO detection + ByteTrack via ``ultralytics`` (``pip install ultralytics``).

    Class ids are mapped by *name* from the weights' ``names`` table, so custom
    weights that add e.g. ``auto_rickshaw`` work.  If the weights expose no
    names, the COCO ids are used.  ``model`` can be injected (tests do this with
    a stub); otherwise ``weights`` is loaded with ultralytics.

    The ultralytics code path is not exercised in this repository's sandbox.
    """

    def __init__(self, weights: str = "yolov8n.pt", conf: float = 0.35,
                 device: Optional[str] = None, model: Any = None) -> None:
        if model is None:
            try:
                from ultralytics import YOLO
            except ImportError as exc:
                raise ImportError(
                    "The 'yolo' backend needs ultralytics: pip install ultralytics "
                    "(or pip install 'lifelink-detector[yolo]')."
                ) from exc
            model = YOLO(weights)
        self._model = model
        self._conf = conf
        self._device = device
        self.class_map = self.build_class_map(getattr(model, "names", None))

    @staticmethod
    def build_class_map(names: Optional[dict[int, str]]) -> dict[int, str]:
        if not names:
            return dict(_COCO_IDS)
        mapped = {}
        for idx, name in names.items():
            canonical = _NAME_ALIASES.get(str(name).strip().lower())
            if canonical:
                mapped[int(idx)] = canonical
        return mapped

    def process(self, frame: np.ndarray, t: float) -> list[Observation]:
        kwargs: dict[str, Any] = dict(persist=True, tracker="bytetrack.yaml",
                                      conf=self._conf, verbose=False)
        if self._device:
            kwargs["device"] = self._device
        boxes = self._model.track(frame, **kwargs)[0].boxes
        if boxes is None or boxes.id is None:
            return []
        ids = boxes.id.int().cpu().tolist()
        xyxy = boxes.xyxy.cpu().tolist()
        classes = boxes.cls.int().cpu().tolist()
        out = []
        for track_id, box, c in zip(ids, xyxy, classes):
            cls = self.class_map.get(c)
            if cls is not None:
                out.append(Observation(int(track_id), cls, tuple(box), t))  # type: ignore[arg-type]
        return out


# --------------------------------------------------------------------------- #
# Colour blobs (demo only)
# --------------------------------------------------------------------------- #
# Colour convention of the synthetic demo video (OpenCV hue, 0-179):
#   red -> car          orange -> auto_rickshaw   yellow -> person (rider)
#   green -> motorcycle cyan -> bicycle           blue -> truck
#   magenta -> bus
# Everything with low saturation (road, grass, markings) is ignored.
COLOUR_CLASSES: tuple[tuple[str, tuple[tuple[int, int], ...]], ...] = (
    ("car", ((0, 7), (172, 179))),
    ("auto_rickshaw", ((8, 22),)),
    ("person", ((23, 38),)),
    ("motorcycle", ((40, 85),)),
    ("bicycle", ((86, 99),)),
    ("truck", ((100, 130),)),
    ("bus", ((135, 170),)),
)


@dataclass
class _BlobTrack:
    id: int
    cls: str
    centre: tuple[float, float]
    t: float
    velocity: tuple[float, float] = (0.0, 0.0)  # px/s
    missed: int = 0


class BlobTracker:
    """Detects saturated coloured rectangles and tracks them by proximity."""

    def __init__(self, min_sat: int = 130, min_val: int = 90, min_area: int = 80,
                 gate_px: float = 60.0, max_missed: int = 8) -> None:
        self.min_sat, self.min_val, self.min_area = min_sat, min_val, min_area
        self.gate_px, self.max_missed = gate_px, max_missed
        self._tracks: dict[int, _BlobTrack] = {}
        self._next_id = 1
        self._kernel = np.ones((3, 3), np.uint8)

    def detect(self, frame: np.ndarray) -> list[tuple[str, Box]]:
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        out: list[tuple[str, Box]] = []
        for cls, ranges in COLOUR_CLASSES:
            mask = np.zeros(hsv.shape[:2], np.uint8)
            for lo, hi in ranges:
                mask |= cv2.inRange(hsv, (lo, self.min_sat, self.min_val), (hi, 255, 255))
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, self._kernel)
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for c in contours:
                x, y, w, h = cv2.boundingRect(c)
                if w >= 4 and h >= 4 and w * h >= self.min_area:
                    out.append((cls, (float(x), float(y), float(x + w), float(y + h))))
        return out

    def process(self, frame: np.ndarray, t: float) -> list[Observation]:
        detections = self.detect(frame)
        centres = [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for _, b in detections]

        # Greedy nearest-neighbour matching on predicted position, same class only.
        candidates = []
        for ti, tr in self._tracks.items():
            dt = t - tr.t
            px, py = tr.centre[0] + tr.velocity[0] * dt, tr.centre[1] + tr.velocity[1] * dt
            for di, (cls, box) in enumerate(detections):
                if cls != tr.cls:
                    continue
                d = math.hypot(centres[di][0] - px, centres[di][1] - py)
                if d <= max(self.gate_px, 0.75 * max(box[2] - box[0], box[3] - box[1])):
                    candidates.append((d, ti, di))
        candidates.sort()
        used_tracks: set[int] = set()
        matched: dict[int, int] = {}  # detection index -> track id
        for _, ti, di in candidates:
            if ti in used_tracks or di in matched:
                continue
            used_tracks.add(ti)
            matched[di] = ti

        for di, ti in matched.items():
            tr = self._tracks[ti]
            dt = t - tr.t
            if dt > 0:
                new_v = ((centres[di][0] - tr.centre[0]) / dt, (centres[di][1] - tr.centre[1]) / dt)
                tr.velocity = (0.5 * tr.velocity[0] + 0.5 * new_v[0],
                               0.5 * tr.velocity[1] + 0.5 * new_v[1])
            tr.centre, tr.t, tr.missed = centres[di], t, 0
        for ti, tr in list(self._tracks.items()):
            if ti not in used_tracks:
                tr.missed += 1
                if tr.missed > self.max_missed:
                    del self._tracks[ti]

        out = []
        for di, (cls, box) in enumerate(detections):
            if di not in matched:
                ti = self._next_id
                self._next_id += 1
                self._tracks[ti] = _BlobTrack(ti, cls, centres[di], t)
                matched[di] = ti
            out.append(Observation(matched[di], cls, box, t))
        return out
