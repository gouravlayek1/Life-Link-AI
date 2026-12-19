"""Plain data types shared by the rule engine, the backends and the client."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

Box = tuple[float, float, float, float]  # x1, y1, x2, y2 in pixels

# Detector class name -> backend API ``VehicleKind``.
API_VEHICLE_KIND: dict[str, str] = {
    "person": "pedestrian",
    "bicycle": "bicycle",
    "car": "car",
    "motorcycle": "two_wheeler",
    "bus": "bus",
    "truck": "truck",
    "auto_rickshaw": "auto_rickshaw",
}

# Event kinds that may open an incident on their own.  ``sudden_stop`` is an
# advisory signal only.
ESCALATING_KINDS = frozenset({"collision", "fallen_rider"})


@dataclass(frozen=True)
class Observation:
    """One tracked object in one frame."""

    track_id: int
    cls: str
    box: Box
    t: float  # seconds (video time)


@dataclass
class DetectedEvent:
    """Something the rule engine decided is worth reporting.

    ``estimates`` is a snapshot taken when the event fired.  Use
    ``AccidentRuleEngine.refresh(event)`` to get a copy whose
    ``motionless_seconds`` / ``vehicle_overturned`` / ``rider_down`` reflect
    what has been observed since.

    Estimate keys: ``impact_speed_kmh`` (float | None), ``rider_down`` (bool),
    ``motionless_seconds`` (float), ``vehicle_overturned`` (bool).
    """

    kind: str
    t: float
    confidence: float
    track_ids: tuple[int, ...]
    vehicles: list[str]
    estimates: dict[str, Any] = field(default_factory=dict)
    event_id: str = ""

    @property
    def escalates(self) -> bool:
        return self.kind in ESCALATING_KINDS
