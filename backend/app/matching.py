"""Hospital matching.

Ranks facilities for one incident.  The score is "minutes-equivalent": drive
time plus penalties for each way a facility is a poorer fit.  Lower is better.
Penalties are explicit constants so an operator can see why a farther hospital
won (e.g. the nearest one is on diversion or lacks the needed capability).
"""
from __future__ import annotations

from typing import Optional

from .geo import Routing
from .models import Hospital, HospitalOption, Severity, Triage

TIER_GAP_PENALTY_MIN = 12.0       # per tier below the required capability
OVER_CAPABLE_PENALTY_MIN = 4.0    # sending minor cases to a tier-1 centre
NO_BEDS_PENALTY_MIN = 15.0
LOW_BEDS_PENALTY_MIN = 4.0
MISSING_SPECIALTY_PENALTY_MIN = 10.0
DIVERSION_PENALTY_MIN = 40.0


def rank_hospitals(
    lat: float,
    lon: float,
    triage: Triage,
    hospitals: list[Hospital],
    routing: Routing,
    projected_free: Optional[dict[str, int]] = None,
    limit: int = 3,
) -> list[HospitalOption]:
    """`projected_free` lets a caller account for patients already assigned to a
    hospital during planning, so five simultaneous casualties are not all sent
    to the same hospital with one free bed."""
    options: list[HospitalOption] = []
    for h in hospitals:
        eta = routing.travel_minutes(lat, lon, h.lat, h.lon)
        free = projected_free.get(h.id, h.er_beds_free) if projected_free else h.er_beds_free
        score = eta
        reasons: list[str] = []
        cautions: list[str] = []

        if h.trauma_tier <= triage.min_trauma_tier:
            reasons.append(f"Tier {h.trauma_tier} trauma capability meets tier {triage.min_trauma_tier} need")
            if h.trauma_tier < triage.min_trauma_tier and triage.level in (Severity.LOW, Severity.MODERATE):
                score += OVER_CAPABLE_PENALTY_MIN
                cautions.append("More capable than needed - keeps tier-1 capacity free")
        else:
            gap = h.trauma_tier - triage.min_trauma_tier
            score += gap * TIER_GAP_PENALTY_MIN
            cautions.append(f"Tier {h.trauma_tier} is below the recommended tier {triage.min_trauma_tier}")

        if triage.needs_burn_care:
            if "burn" in h.specialties:
                reasons.append("Burn care available")
            else:
                score += MISSING_SPECIALTY_PENALTY_MIN
                cautions.append("No burn unit")

        if h.diversion:
            score += DIVERSION_PENALTY_MIN
            cautions.append("On diversion")
        if free <= 0:
            score += NO_BEDS_PENALTY_MIN
            cautions.append("No free ER beds")
        elif free <= 1:
            score += LOW_BEDS_PENALTY_MIN
            cautions.append("Only 1 free ER bed")
        else:
            reasons.append(f"{free} free ER beds")

        reasons.insert(0, f"{eta:.0f} min drive from scene")
        options.append(HospitalOption(
            hospital_id=h.id, name=h.name, eta_min=round(eta, 1),
            score=round(score, 1), reasons=reasons, cautions=cautions,
        ))
    options.sort(key=lambda o: o.score)
    return options[:limit]
