from app.data import CITIES, build_ambulances, build_hospitals, offset
from app.dispatch import build_plan, incident_weight
from app.geo import StraightLineRouting, haversine_km
from app.matching import rank_hospitals
from app.models import (
    Incident, IncidentStatus, Signals, UnitStatus, UnitType,
)
from app.triage import assess

CITY = CITIES["hyderabad"]
ROUTING = StraightLineRouting()


def make_incident(iid, e, n, t=0.0, **sig):
    lat, lon = offset(CITY, e, n)
    s = Signals(**sig)
    return Incident(id=iid, status=IncidentStatus.AWAITING_REVIEW, title=iid, lat=lat, lon=lon,
                    source=s.source, signals=s, triage=assess(s), detected_sim_t=t, created_wall="t")


def test_haversine_one_degree_latitude():
    assert abs(haversine_km(0, 0, 1, 0) - 111.19) < 0.2


def test_critical_incident_gets_the_nearest_unit_over_a_minor_one():
    """Two incidents, but the unit nearest to BOTH is only nearest to the minor one
    if served first-come-first-served.  The optimiser must give it to the critical one."""
    units = build_ambulances(CITY)
    for u in units:
        if u.id not in ("A1", "A4"):
            u.status = UnitStatus.AT_HOSPITAL        # leave exactly two units
    a1 = next(u for u in units if u.id == "A1")
    minor = make_incident("MINOR", 0.9, 0.5, t=0, vehicles=["car", "car"], impact_speed_kmh=10)
    critical = make_incident("CRIT", 1.6, 0.9, t=30, vehicles=["two_wheeler", "truck"], impact_speed_kmh=60,
                             rider_down=True, motionless_seconds=60)
    plan = build_plan([minor, critical], units, build_hospitals(CITY), ROUTING, now_sim_t=40)
    by = {a.incident_id: a for a in plan.assignments}
    assert by["CRIT"].ambulance_id == "A1" == a1.id
    assert plan.metrics.weighted_response_min <= plan.metrics.baseline_weighted_response_min


def test_optimised_plan_never_costs_more_than_first_come_first_served():
    units = build_ambulances(CITY)
    incidents = [
        make_incident("I1", 1.5, -1.2, t=0, vehicles=["two_wheeler", "truck"], impact_speed_kmh=55, rider_down=True),
        make_incident("I2", -2.2, 3.4, t=5, vehicles=["car", "car"], impact_speed_kmh=12),
        make_incident("I3", 10.5, 0.8, t=9, vehicles=["truck", "car", "car", "van"], fire_or_smoke=True),
        make_incident("I4", -5.6, -3.1, t=12, vehicles=["auto_rickshaw", "car"], vehicle_overturned=True),
        make_incident("I5", 3.9, 5.2, t=15, vehicles=["pedestrian", "car"], rider_down=True),
    ]
    plan = build_plan(incidents, units, build_hospitals(CITY), ROUTING, now_sim_t=20)
    m = plan.metrics
    assert len(plan.assignments) == 5 and not plan.unassigned
    assert m.weighted_response_min <= m.baseline_weighted_response_min + 1e-6
    assert 0 <= m.improvement_pct <= 100
    # No unit is used twice.
    assert len({a.ambulance_id for a in plan.assignments}) == 5


def test_shortage_leaves_the_least_urgent_incident_waiting():
    units = build_ambulances(CITY)
    for u in units[1:]:
        u.status = UnitStatus.AT_HOSPITAL            # one unit only
    crit = make_incident("CRIT", 4, 4, vehicles=["two_wheeler", "truck"], impact_speed_kmh=60, rider_down=True)
    minor = make_incident("MINOR", -3, -2, vehicles=["car", "car"], impact_speed_kmh=10)
    plan = build_plan([minor, crit], units, build_hospitals(CITY), ROUTING, 10)
    assert [a.incident_id for a in plan.assignments] == ["CRIT"]
    assert [u.incident_id for u in plan.unassigned] == ["MINOR"]


def test_waiting_raises_priority():
    inc = make_incident("X", 0, 0, t=0, vehicles=["car", "car"], impact_speed_kmh=40)
    assert incident_weight(inc, now_sim_t=600) > incident_weight(inc, now_sim_t=0)


def test_als_is_reserved_for_cases_that_need_it():
    units = build_ambulances(CITY)
    for u in units:
        if u.id not in ("A1", "A4"):                 # A1 = ALS, A4 = BLS
            u.status = UnitStatus.AT_HOSPITAL
    minor = make_incident("MINOR", 0.9, 0.5, vehicles=["car", "car"], impact_speed_kmh=10)
    plan = build_plan([minor], units, build_hospitals(CITY), ROUTING, 0)
    assert minor.triage.ambulance_type == UnitType.BLS
    # A1 is far closer, but the BLS unit is chosen once the over-resourcing cost outweighs the extra minutes.
    chosen = plan.assignments[0].ambulance_id
    a1, a4 = [u for u in units if u.id in ("A1", "A4")]
    d_a1 = ROUTING.travel_minutes(a1.lat, a1.lon, minor.lat, minor.lon)
    d_a4 = ROUTING.travel_minutes(a4.lat, a4.lon, minor.lat, minor.lon)
    assert chosen == ("A4" if (d_a4 - d_a1) * incident_weight(minor, 0) < 5 else "A1")


def test_hospital_matching_respects_capability_diversion_and_beds():
    hospitals = build_hospitals(CITY)
    lat, lon = offset(CITY, -4.0, 2.4)               # next to Lakeside (H2)
    critical = assess(Signals(vehicles=["two_wheeler", "truck"], impact_speed_kmh=60, rider_down=True,
                              motionless_seconds=60))
    assert critical.min_trauma_tier == 1
    top = rank_hospitals(lat, lon, critical, hospitals, ROUTING)[0]
    assert top.hospital_id == "H1"                   # the only tier-1 centre wins despite being farther

    next(h for h in hospitals if h.id == "H1").diversion = True
    top = rank_hospitals(lat, lon, critical, hospitals, ROUTING)[0]
    assert top.hospital_id != "H1"
    assert "On diversion" not in top.cautions


def test_burn_cases_prefer_burn_units():
    hospitals = build_hospitals(CITY)
    lat, lon = offset(CITY, 9.0, 3.0)
    t = assess(Signals(vehicles=["car", "car"], fire_or_smoke=True))
    best = rank_hospitals(lat, lon, t, hospitals, ROUTING)[0]
    assert best.hospital_id in ("H5", "H1") and "Burn care available" in best.reasons


def test_promised_beds_count_against_a_hospital():
    """Beds already promised to other patients in the same plan must lower a
    hospital's rank, otherwise five casualties could all be sent to one bed."""
    hospitals = build_hospitals(CITY)
    lat, lon = offset(CITY, 6.9, -1.6)
    low = assess(Signals(vehicles=["car", "car"], impact_speed_kmh=10))
    before = next(o for o in rank_hospitals(lat, lon, low, hospitals, ROUTING, limit=8) if o.hospital_id == "H4")
    projected = {h.id: h.er_beds_free for h in hospitals}
    projected["H4"] = 0
    after = next(o for o in rank_hospitals(lat, lon, low, hospitals, ROUTING, projected, limit=8) if o.hospital_id == "H4")
    assert after.score == before.score + 15.0
    assert "No free ER beds" in after.cautions and "No free ER beds" not in before.cautions
