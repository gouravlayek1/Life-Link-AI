"""Seed data for the simulated city.

All facilities and units are FICTIONAL.  Real hospitals, bed counts and
ambulance fleets are deliberately not used: showing invented capacity numbers
under real names would be misleading.  Positions are laid out as kilometre
offsets from a city centre so the same demo works over any city preset.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .models import Ambulance, Hospital, UnitStatus, UnitType


@dataclass(frozen=True)
class City:
    key: str
    label: str
    lat: float
    lon: float
    zoom: int


CITIES: dict[str, City] = {
    "hyderabad": City("hyderabad", "Hyderabad", 17.3850, 78.4867, 12),
    "kolkata": City("kolkata", "Kolkata", 22.5726, 88.3639, 12),
    "bengaluru": City("bengaluru", "Bengaluru", 12.9716, 77.5946, 12),
    "delhi": City("delhi", "Delhi", 28.6139, 77.2090, 11),
}
DEFAULT_CITY = "hyderabad"


def offset(city: City, east_km: float, north_km: float) -> tuple[float, float]:
    """Convert a km offset from the city centre into (lat, lon)."""
    dlat = north_km / 111.32
    dlon = east_km / (111.32 * math.cos(math.radians(city.lat)))
    return round(city.lat + dlat, 6), round(city.lon + dlon, 6)


# name, east_km, north_km, tier, beds_total, beds_free, specialties
_HOSPITALS = [
    ("Meridian Trauma Institute",        0.5,  1.0, 1, 16, 7, ["neuro", "burn", "ortho", "paediatric", "ct"]),
    ("Lakeside General Hospital",       -4.2,  2.4, 2, 12, 5, ["ortho", "neuro", "ct"]),
    ("Northgate Medical Centre",         2.8,  7.1, 2,  9, 3, ["ortho", "ct"]),
    ("Riverside Community Hospital",     6.9, -1.6, 3,  7, 4, []),
    ("Eastfield Burns & Plastics Centre", 9.4,  3.3, 2,  8, 4, ["burn", "ortho"]),
    ("Southern Cross Hospital",         -1.8, -6.4, 2, 10, 6, ["ortho", "paediatric", "ct"]),
    ("Westbrook Emergency Clinic",      -8.1, -1.2, 3,  5, 2, []),
    ("Ring Road Trauma Care",           11.8, -5.2, 2,  8, 3, ["ortho", "ct"]),
]

# callsign number, type, east_km, north_km  (base station position)
_UNITS = [
    (1, UnitType.ALS,  0.8,  0.4),
    (2, UnitType.ALS, -3.6,  2.9),
    (3, UnitType.ALS,  3.4,  6.4),
    (4, UnitType.BLS,  6.1, -2.2),
    (5, UnitType.ALS, 10.1,  2.6),
    (6, UnitType.BLS, -2.4, -5.8),
    (7, UnitType.ALS,  9.6, -4.1),
    (8, UnitType.BLS, -7.2, -0.6),
]


def build_hospitals(city: City) -> list[Hospital]:
    out = []
    for i, (name, e, n, tier, total, free, spec) in enumerate(_HOSPITALS, start=1):
        lat, lon = offset(city, e, n)
        out.append(Hospital(
            id=f"H{i}", name=name, lat=lat, lon=lon, trauma_tier=tier,
            er_beds_total=total, er_beds_free=free, specialties=list(spec),
        ))
    return out


def build_ambulances(city: City) -> list[Ambulance]:
    out = []
    for num, utype, e, n in _UNITS:
        lat, lon = offset(city, e, n)
        out.append(Ambulance(
            id=f"A{num}", callsign=f"Medic {num}", type=utype,
            status=UnitStatus.AVAILABLE, lat=lat, lon=lon, base_lat=lat, base_lon=lon,
        ))
    return out
