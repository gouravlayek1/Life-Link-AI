from app.models import Severity, Signals, UnitType
from app.triage import assess, describe


def test_no_evidence_is_low_and_needs_verification():
    t = assess(Signals(detector_confidence=0.9))
    assert t.level == Severity.LOW and t.score == 0
    assert t.needs_verification
    assert t.ambulance_type == UnitType.BLS


def test_rider_down_under_truck_is_critical_and_explained():
    s = Signals(vehicles=["two_wheeler", "truck"], impact_speed_kmh=55, rider_down=True, motionless_seconds=45)
    t = assess(s)
    assert t.level == Severity.CRITICAL
    assert t.ambulance_type == UnitType.ALS and t.min_trauma_tier == 1
    # Every point is accounted for by a named factor.
    assert abs(sum(f.points for f in t.factors) - t.score) < 0.2
    assert {f.key for f in t.factors} >= {"vulnerable", "impact", "down", "still", "heavy"}


def test_fire_forces_als_burn_care_and_fire_rescue():
    t = assess(Signals(vehicles=["car", "car"], fire_or_smoke=True))
    assert t.ambulance_type == UnitType.ALS
    assert t.needs_burn_care and t.fire_rescue_advised


def test_low_speed_car_collision_stays_low():
    t = assess(Signals(vehicles=["car", "car"], impact_speed_kmh=12, occupants_estimate=2))
    assert t.level == Severity.LOW and t.min_trauma_tier == 3


def test_score_is_monotonic_in_impact_speed():
    scores = [assess(Signals(vehicles=["car", "car"], impact_speed_kmh=v)).score for v in (10, 30, 50, 80)]
    assert scores == sorted(scores) and scores[-1] > scores[0]


def test_phone_g_force_counts_without_video():
    low = assess(Signals(peak_g=2.0)).score
    high = assess(Signals(peak_g=16.0)).score
    assert high > low + 20


def test_speed_and_g_are_not_double_counted():
    both = assess(Signals(impact_speed_kmh=90, peak_g=20)).score
    assert both < 36 + 30   # less than the plain sum of both maxima


def test_score_is_capped_at_100():
    s = Signals(vehicles=["two_wheeler", "pedestrian", "truck", "bus", "car", "car"], impact_speed_kmh=120,
                peak_g=30, rider_down=True, motionless_seconds=90, vehicle_overturned=True, fire_or_smoke=True,
                airbag_deployed=True, occupants_estimate=12, road_type="highway", night=True)
    assert assess(s).score == 100


def test_low_confidence_flags_verification_without_changing_severity():
    a = assess(Signals(vehicles=["car", "car"], impact_speed_kmh=50, detector_confidence=0.95))
    b = assess(Signals(vehicles=["car", "car"], impact_speed_kmh=50, detector_confidence=0.4))
    assert a.score == b.score
    assert b.needs_verification and not a.needs_verification


def test_describe_titles():
    assert describe(Signals(vehicles=["two_wheeler", "truck"], rider_down=True)).startswith("Two-wheeler × Truck")
    assert "5-vehicle" in describe(Signals(vehicles=["car"] * 5))


def test_phone_only_hard_impact_is_not_under_triaged():
    """7.4 g at 52 km/h with no vehicle information used to score 19 (Low)."""
    t = assess(Signals(source="phone", peak_g=7.4, impact_speed_kmh=52, detector_confidence=0.8))
    assert t.level in (Severity.MODERATE, Severity.HIGH)
    assert "unknown" in {f.key for f in t.factors}


def test_unknown_premium_does_not_apply_to_gentle_or_described_events():
    assert "unknown" not in {f.key for f in assess(Signals(peak_g=2.0, impact_speed_kmh=15)).factors}
    assert "unknown" not in {f.key for f in assess(Signals(vehicles=["car"], impact_speed_kmh=60)).factors}
