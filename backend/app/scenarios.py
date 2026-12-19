"""Demo scenarios.  Pure data: each returns the setup and the incidents to spawn.

Positions are kilometre offsets from the city centre so scenarios work in any
city preset.  Every number here is invented for demonstration.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from .data import City, offset
from .models import IncidentCreate, Signals


@dataclass
class Spawn:
    delay_s: float                 # simulated seconds after scenario start
    request: IncidentCreate


@dataclass
class Scenario:
    key: str
    label: str
    description: str
    spawns: list[Spawn]
    busy_units: dict[str, float] = field(default_factory=dict)   # unit id -> busy for N sim seconds
    diversion: list[str] = field(default_factory=list)           # hospital ids
    beds: dict[str, int] = field(default_factory=dict)           # hospital id -> free beds


def _inc(city: City, e: float, n: float, title: str, **sig) -> IncidentCreate:
    lat, lon = offset(city, e, n)
    return IncidentCreate(lat=lat, lon=lon, title=title, signals=Signals(**sig))


def rush_hour_five(city: City) -> Scenario:
    spawns = [
        Spawn(0, _inc(city, 1.5, -1.2, "Motorcycle rider hit by truck",
                      source="dashcam", vehicles=["two_wheeler", "truck"], impact_speed_kmh=55,
                      rider_down=True, motionless_seconds=45, detector_confidence=0.86)),
        Spawn(15, _inc(city, -2.2, 3.4, "Low-speed car collision at signal",
                       source="dashcam", vehicles=["car", "car"], impact_speed_kmh=12,
                       occupants_estimate=2, detector_confidence=0.72)),
        Spawn(35, _inc(city, 10.5, 0.8, "Highway pile-up with fire",
                       source="dashcam", vehicles=["truck", "car", "car", "van"], impact_speed_kmh=70,
                       fire_or_smoke=True, vehicle_overturned=True, airbag_deployed=True,
                       occupants_estimate=6, road_type="highway", detector_confidence=0.9)),
        Spawn(55, _inc(city, -5.6, -3.1, "Auto-rickshaw overturned",
                       source="bystander", vehicles=["auto_rickshaw", "car"], impact_speed_kmh=35,
                       vehicle_overturned=True, occupants_estimate=3, motionless_seconds=20,
                       detector_confidence=0.78)),
        Spawn(80, _inc(city, 3.9, 5.2, "Pedestrian struck at night",
                       source="dashcam", vehicles=["pedestrian", "car"], impact_speed_kmh=35,
                       rider_down=True, motionless_seconds=15, night=True, detector_confidence=0.8)),
    ]
    return Scenario(
        key="rush-hour-five",
        label="Five accidents, four free ambulances",
        description=("Five crashes in 80 simulated seconds. Four ambulances are already busy, one hospital "
                     "is on diversion and another is nearly full - the plan has to choose who waits."),
        spawns=spawns,
        busy_units={"A2": 25 * 60, "A5": 25 * 60, "A6": 25 * 60, "A8": 25 * 60},
        diversion=["H2"],
        beds={"H4": 1},
    )


def highway_pileup(city: City) -> Scenario:
    spawns = [
        Spawn(0, _inc(city, 11.0, -4.8, "Multi-vehicle pile-up, fire reported",
                      source="phone", vehicles=["truck", "bus", "car", "car", "car", "two_wheeler"],
                      impact_speed_kmh=80, peak_g=14, fire_or_smoke=True, vehicle_overturned=True,
                      occupants_estimate=9, rider_down=True, road_type="highway",
                      motionless_seconds=35, detector_confidence=0.93)),
        Spawn(25, _inc(city, 10.6, -4.5, "Secondary collision behind pile-up",
                       source="dashcam", vehicles=["car", "car"], impact_speed_kmh=45,
                       occupants_estimate=3, road_type="highway", detector_confidence=0.8)),
    ]
    return Scenario(
        key="highway-pileup",
        label="Highway pile-up",
        description="A mass-casualty style event far from the centre. Watch hospital capacity and the additional-unit advice.",
        spawns=spawns,
    )


def random_mix(city: City, seed: int = 11, count: int = 6) -> Scenario:
    rng = random.Random(seed)
    templates = [
        ("Two-wheeler fall", dict(vehicles=["two_wheeler"], rider_down=True)),
        ("Two-wheeler vs car", dict(vehicles=["two_wheeler", "car"], rider_down=True)),
        ("Pedestrian struck", dict(vehicles=["pedestrian", "car"], rider_down=True)),
        ("Car vs car", dict(vehicles=["car", "car"])),
        ("Truck rear-end", dict(vehicles=["truck", "car"], road_type="highway")),
        ("Auto-rickshaw collision", dict(vehicles=["auto_rickshaw", "car"])),
    ]
    spawns = []
    for i in range(count):
        title, base = rng.choice(templates)
        sig = dict(base)
        sig.update(source="dashcam", impact_speed_kmh=round(rng.uniform(10, 75)),
                   detector_confidence=round(rng.uniform(0.6, 0.95), 2), night=rng.random() < 0.3)
        if sig.get("rider_down"):
            sig["motionless_seconds"] = rng.choice([0, 12, 25, 50])
        if rng.random() < 0.15:
            sig["fire_or_smoke"] = True
        spawns.append(Spawn(i * rng.uniform(15, 40),
                            _inc(city, rng.gauss(0, 5), rng.gauss(0, 5), title, **sig)))
    return Scenario(key="random-mix", label="Random mix", description="Six random incidents (seeded, repeatable).",
                    spawns=spawns, busy_units={"A6": 15 * 60})


SCENARIOS = {
    "rush-hour-five": rush_hour_five,
    "highway-pileup": highway_pileup,
    "random-mix": random_mix,
}


def catalogue(city: City) -> list[dict]:
    return [{"key": s.key, "label": s.label, "description": s.description}
            for s in (fn(city) for fn in SCENARIOS.values())]
