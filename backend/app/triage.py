"""Explainable severity estimation.

This is a transparent, additive points model - NOT a clinical triage tool and
NOT a trained model.  Every point in the score traces back to a named factor
that an operator can read and disagree with.  The weights are judgement-based
starting values meant to be calibrated against real outcome data; see README
("Calibration and validation").
"""
from __future__ import annotations

from .models import Factor, Severity, Signals, Triage, UnitType

VULNERABLE = {"two_wheeler", "bicycle", "pedestrian", "auto_rickshaw"}
HEAVY = {"truck", "bus"}

LABELS = {
    "two_wheeler": "Two-wheeler", "bicycle": "Cyclist", "pedestrian": "Pedestrian",
    "auto_rickshaw": "Auto-rickshaw", "car": "Car", "van": "Van", "bus": "Bus", "truck": "Truck",
}

LEVEL_THRESHOLDS = [(70.0, Severity.CRITICAL), (45.0, Severity.HIGH), (25.0, Severity.MODERATE)]


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def level_for(score: float) -> Severity:
    for threshold, level in LEVEL_THRESHOLDS:
        if score >= threshold:
            return level
    return Severity.LOW


def describe(signals: Signals) -> str:
    """Short human title, e.g. 'Two-wheeler x Truck - rider down'."""
    names = [LABELS.get(v, v) for v in dict.fromkeys(signals.vehicles)]
    head = " × ".join(names[:3]) if names else "Road accident"
    if len(signals.vehicles) >= 4:
        head = f"{len(signals.vehicles)}-vehicle collision"
    tags = []
    if signals.rider_down:
        tags.append("rider/person down")
    if signals.fire_or_smoke:
        tags.append("fire or smoke")
    if signals.vehicle_overturned:
        tags.append("overturned")
    return head + (" · " + ", ".join(tags) if tags else "")


def assess(s: Signals) -> Triage:
    factors: list[Factor] = []

    def add(key: str, label: str, pts: float, detail: str) -> None:
        if pts > 0:
            factors.append(Factor(key=key, label=label, points=round(pts, 1), detail=detail))

    n_vuln = sum(1 for v in s.vehicles if v in VULNERABLE)
    if n_vuln == 0 and s.rider_down:
        n_vuln = 1
    if n_vuln:
        add("vulnerable", "Unprotected road user", min(30.0, 18.0 + 6.0 * (n_vuln - 1)),
            f"{n_vuln} person(s) without a protective vehicle shell")

    speed_pts = _clamp01(((s.impact_speed_kmh or 0) - 10) / 60) * 36
    g_pts = _clamp01(((s.peak_g or 0) - 3) / 17) * 30
    energy = max(speed_pts, g_pts) + 0.2 * min(speed_pts, g_pts)
    parts = []
    if s.impact_speed_kmh:
        parts.append(f"≈{s.impact_speed_kmh:.0f} km/h")
    if s.peak_g:
        parts.append(f"{s.peak_g:.1f} g peak")
    add("impact", "Impact energy", energy, ", ".join(parts) or "no impact data")

    # Uncertainty premium: a hard impact with no idea who is involved (typical of a
    # phone-only alert) is scored cautiously, because under-triage is the costlier error.
    if not s.vehicles and not s.rider_down and ((s.impact_speed_kmh or 0) >= 30 or (s.peak_g or 0) >= 5):
        add("unknown", "Who is involved is unknown", 12.0,
            "No vehicle or person information. Scored cautiously until someone confirms")

    if s.rider_down:
        add("down", "Person down", 14.0, "Rider or pedestrian seen on the ground")

    m = s.motionless_seconds or 0
    still_pts = 18.0 if m >= 60 else 12.0 if m >= 30 else 6.0 if m >= 10 else 0.0
    add("still", "No movement after impact", still_pts, f"Motionless for ≈{m:.0f} s")

    if s.vehicle_overturned:
        add("overturn", "Vehicle overturned", 10.0, "Rollover raises occupant injury risk")
    if s.fire_or_smoke:
        add("fire", "Fire or smoke", 22.0, "Fire/smoke reported or detected at the scene")
    if s.airbag_deployed:
        add("airbag", "Airbag deployed", 6.0, "Indicates a significant frontal impact")

    nv = len(s.vehicles)
    if nv >= 5:
        add("multi", "Multi-vehicle pile-up", 14.0, f"{nv} vehicles involved")
    elif nv >= 3:
        add("multi", "Multiple vehicles", 8.0, f"{nv} vehicles involved")

    occ = s.occupants_estimate or 0
    if occ >= 5:
        add("occupants", "Many people involved", 10.0, f"≈{occ} people - possible mass casualty")
    elif occ >= 3:
        add("occupants", "Several people involved", 5.0, f"≈{occ} people")

    if any(v in HEAVY for v in s.vehicles):
        add("heavy", "Heavy vehicle involved", 8.0, "Truck or bus mass increases force transferred")
    if s.road_type == "highway":
        add("road", "Highway speeds", 6.0, "Secondary collisions and higher closing speeds")
    if s.night:
        add("night", "Night-time", 3.0, "Reduced visibility, slower discovery")

    score = round(min(100.0, sum(f.points for f in factors)), 1)
    level = level_for(score)

    als = (level in (Severity.CRITICAL, Severity.HIGH) or s.fire_or_smoke
           or (s.rider_down and (s.motionless_seconds or 0) >= 30))
    tier = {Severity.CRITICAL: 1, Severity.HIGH: 2}.get(level, 3)
    fire_rescue = s.fire_or_smoke or nv >= 4 or (s.vehicle_overturned and occ >= 1)
    extra_unit = occ >= 3 or n_vuln >= 2 or nv >= 4
    unknown_evidence = (not s.vehicles and s.impact_speed_kmh is None and s.peak_g is None
                        and not s.rider_down and not s.fire_or_smoke)
    needs_verification = s.detector_confidence < 0.6 or unknown_evidence

    top = sorted(factors, key=lambda f: -f.points)[:3]
    summary = (f"{level.value.title()} ({score:.0f}/100). "
               + ("Main drivers: " + "; ".join(f.label.lower() for f in top) + "."
                  if top else "Little evidence of severity - verify with the reporter."))

    return Triage(
        score=score, level=level, factors=sorted(factors, key=lambda f: -f.points),
        ambulance_type=UnitType.ALS if als else UnitType.BLS,
        min_trauma_tier=tier, needs_burn_care=s.fire_or_smoke,
        fire_rescue_advised=fire_rescue, additional_unit_advised=extra_unit,
        needs_verification=needs_verification, summary=summary,
    )
