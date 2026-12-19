"""Smart Emergency Prioritisation: a dispatch *recommendation* engine.

Given every incident waiting for review and every unit that could respond, it
computes the assignment that minimises urgency-weighted response time, then
picks a destination hospital for each, tracking beds already promised.  It
produces a plan for a human operator to approve - it never dispatches anything.

Why an optimiser and not "nearest unit first"?  With several incidents at once
the nearest-unit rule lets a minor crash grab the ambulance that a critical
incident two streets away needed.  Minimising the sum of
weight(incident) x ETA(unit, incident) over the whole set fixes that, and the
plan reports how much it differs from a first-come-first-served baseline so the
benefit (or lack of it) is visible rather than asserted.
"""
from __future__ import annotations

from statistics import mean
from typing import Optional

import numpy as np
from scipy.optimize import linear_sum_assignment

from .geo import Routing
from .matching import rank_hospitals
from .models import (
    Ambulance, Assignment, Hospital, Incident, Plan, PlanMetrics, Severity,
    Unassigned, UnitStatus, UnitType,
)

MOBILISATION_MIN = 1.5            # crew turnout when leaving a station
UNASSIGNED_WAIT_MIN = 60.0        # assumed wait if no unit is free (a busy unit needs ~30-60 min to clear and return)
CAPABILITY_SHORTFALL_MIN = 10.0   # BLS sent where ALS is recommended
OVER_RESOURCE_COST = 5.0          # ALS sent to a case that needs only BLS
AGING_PER_MIN = 0.04              # priority rises 4 % per minute of waiting


def incident_weight(inc: Incident, now_sim_t: float) -> float:
    """Urgency weight: ~1 for trivial incidents up to ~12 for the worst."""
    base = 1.0 + 11.0 * (inc.triage.score / 100.0) ** 2
    waited_min = max(0.0, (now_sim_t - inc.detected_sim_t) / 60.0)
    confidence = 0.7 + 0.3 * inc.signals.detector_confidence
    return base * (1.0 + AGING_PER_MIN * waited_min) * confidence


def unit_eta(unit: Ambulance, inc: Incident, routing: Routing) -> float:
    eta = routing.travel_minutes(unit.lat, unit.lon, inc.lat, inc.lon)
    if unit.status == UnitStatus.AVAILABLE:
        eta += MOBILISATION_MIN
    return eta


def _cost(w: float, eta: float, need: UnitType, have: UnitType) -> float:
    c = w * eta
    if need == UnitType.ALS and have == UnitType.BLS:
        c += w * CAPABILITY_SHORTFALL_MIN
    elif need == UnitType.BLS and have == UnitType.ALS:
        c += OVER_RESOURCE_COST
    return c


def _candidates(units: list[Ambulance]) -> list[Ambulance]:
    return [u for u in units if u.status in (UnitStatus.AVAILABLE, UnitStatus.RETURNING)]


def _fcfs(incidents: list[Incident], units: list[Ambulance], routing: Routing,
          weights: dict[str, float]) -> dict[str, tuple[Ambulance, float]]:
    """Baseline: oldest incident first, each takes the nearest free unit."""
    free = list(units)
    out: dict[str, tuple[Ambulance, float]] = {}
    for inc in sorted(incidents, key=lambda i: i.detected_sim_t):
        if not free:
            break
        best = min(free, key=lambda u: unit_eta(u, inc, routing))
        out[inc.id] = (best, unit_eta(best, inc, routing))
        free.remove(best)
    return out


def build_plan(
    incidents: list[Incident],
    units: list[Ambulance],
    hospitals: list[Hospital],
    routing: Routing,
    now_sim_t: float,
) -> Plan:
    queue = [i for i in incidents if i.triage is not None]
    cands = _candidates(units)
    weights = {i.id: incident_weight(i, now_sim_t) for i in queue}
    ordered = sorted(queue, key=lambda i: -weights[i.id])
    rank = {inc.id: n for n, inc in enumerate(ordered, start=1)}

    # Hospital options are useful to show even for incidents without a unit.
    projected = {h.id: h.er_beds_free - h.inbound for h in hospitals}
    hospital_options = {
        inc.id: rank_hospitals(inc.lat, inc.lon, inc.triage, hospitals, routing, projected)
        for inc in ordered
    }

    if not queue:
        return Plan(generated_sim_t=now_sim_t, assignments=[], unassigned=[], hospital_options={})

    n, m = len(ordered), len(cands)
    chosen: dict[str, tuple[Ambulance, float]] = {}
    if m:
        big = np.zeros((n, m + n))
        for r, inc in enumerate(ordered):
            w = weights[inc.id]
            for c, u in enumerate(cands):
                big[r, c] = _cost(w, unit_eta(u, inc, routing), inc.triage.ambulance_type, u.type)
            big[r, m:] = w * UNASSIGNED_WAIT_MIN + 1000.0  # "leave unassigned" columns
            big[r, m + r] = w * UNASSIGNED_WAIT_MIN        # each incident owns one such column
        rows, cols = linear_sum_assignment(big)
        for r, c in zip(rows, cols):
            if c < m:
                u = cands[c]
                chosen[ordered[r].id] = (u, unit_eta(u, ordered[r], routing))

    def total_cost(assign: dict[str, tuple[Ambulance, float]]) -> float:
        total = 0.0
        for inc in ordered:
            w = weights[inc.id]
            if inc.id in assign:
                u, eta = assign[inc.id]
                total += _cost(w, eta, inc.triage.ambulance_type, u.type)
            else:
                total += w * UNASSIGNED_WAIT_MIN
        return total

    baseline = _fcfs(ordered, cands, routing, weights)

    def crit_eta(assign: dict[str, tuple[Ambulance, float]]) -> Optional[float]:
        etas = [assign[i.id][1] for i in ordered
                if i.triage.level == Severity.CRITICAL and i.id in assign]
        return round(mean(etas), 1) if etas else None

    opt_cost, base_cost = total_cost(chosen), total_cost(baseline)
    improvement = 0.0 if base_cost <= 0 else max(0.0, (base_cost - opt_cost) / base_cost * 100.0)

    # Choose hospitals in priority order, promising beds as we go.
    assignments: list[Assignment] = []
    unassigned: list[Unassigned] = []
    for inc in ordered:
        if inc.id not in chosen:
            reason = "No unit free" if not cands else "Every free unit is better used on higher-priority incidents"
            unassigned.append(Unassigned(incident_id=inc.id, rank=rank[inc.id], reason=reason))
            continue
        unit, eta = chosen[inc.id]
        opts = rank_hospitals(inc.lat, inc.lon, inc.triage, hospitals, routing, projected, limit=3)
        hospital_options[inc.id] = opts
        best = opts[0] if opts else None
        if best:
            projected[best.hospital_id] = projected.get(best.hospital_id, 0) - 1

        why = [f"{unit.callsign} ({unit.type.value.upper()}) is {eta:.0f} min away"]
        cautions: list[str] = []
        nearest = min(cands, key=lambda u: unit_eta(u, inc, routing))
        if nearest.id != unit.id:
            ne = unit_eta(nearest, inc, routing)
            why.append(f"{nearest.callsign} is closer ({ne:.0f} min) but is needed by a more urgent incident")
        if inc.triage.ambulance_type == UnitType.ALS and unit.type == UnitType.BLS:
            cautions.append("BLS unit only - request ALS intercept")
        if inc.triage.additional_unit_advised:
            cautions.append("Additional unit advised")
        if inc.triage.fire_rescue_advised:
            cautions.append("Fire & rescue advised")
        assignments.append(Assignment(
            incident_id=inc.id, ambulance_id=unit.id, callsign=unit.callsign, eta_min=round(eta, 1),
            hospital_id=best.hospital_id if best else None,
            hospital_name=best.name if best else None,
            hospital_eta_min=best.eta_min if best else None,
            rank=rank[inc.id], rationale=why, cautions=cautions,
        ))

    metrics = PlanMetrics(
        incidents=len(queue), units_available=len(cands),
        weighted_response_min=round(opt_cost, 1),
        baseline_weighted_response_min=round(base_cost, 1),
        improvement_pct=round(improvement, 1),
        worst_case_eta_min=round(max((e for _, e in chosen.values()), default=0.0), 1),
        baseline_critical_eta_min=crit_eta(baseline),
        optimised_critical_eta_min=crit_eta(chosen),
    )
    return Plan(generated_sim_t=now_sim_t, assignments=assignments, unassigned=unassigned,
                metrics=metrics, hospital_options=hospital_options)
