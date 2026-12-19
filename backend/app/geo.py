"""Geometry and routing helpers.

Routing is deliberately behind a tiny interface so a real provider (Google
Maps Distance Matrix, OSRM, Valhalla) can replace the straight-line model
without touching triage, matching or dispatch code.
"""
from __future__ import annotations

import math
from typing import Protocol

EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def interpolate(lat1: float, lon1: float, lat2: float, lon2: float, f: float) -> tuple[float, float]:
    """Linear interpolation; accurate enough at city scale."""
    f = max(0.0, min(1.0, f))
    return lat1 + (lat2 - lat1) * f, lon1 + (lon2 - lon1) * f


class Routing(Protocol):
    def travel_minutes(self, lat1: float, lon1: float, lat2: float, lon2: float) -> float: ...


class StraightLineRouting:
    """Great-circle distance inflated by a detour factor, at an average speed.

    Emergency vehicles use sirens and lane priority, hence the speed above
    typical city traffic.  Both numbers are assumptions, not measurements.
    """

    def __init__(self, avg_speed_kmh: float = 36.0, detour_factor: float = 1.35) -> None:
        self.avg_speed_kmh = avg_speed_kmh
        self.detour_factor = detour_factor

    def distance_km(self, lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        return haversine_km(lat1, lon1, lat2, lon2) * self.detour_factor

    def travel_minutes(self, lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        return self.distance_km(lat1, lon1, lat2, lon2) / self.avg_speed_kmh * 60.0
