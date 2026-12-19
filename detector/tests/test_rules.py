import pytest

from helpers import Actor, car, rider_scene, run
from lifelink_detector.rules import (
    COLLISION_CONFIDENCE, FALLEN_RIDER_CONFIDENCE, SUDDEN_STOP_CONFIDENCE,
    AccidentRuleEngine, RuleConfig,
)
from lifelink_detector.types import Observation


def head_on(speed_a=200, bounce=False):
    """Car (right) and truck (left) meet around x=430 and stop dead."""
    a = car(1, [(0, 0, 100), (1.98, 396, 100), (2.1, 400, 100), (6, 400, 100)])
    b = car(2, [(0, 760, 100), (1.98, 463, 100), (2.1, 462, 100), (6, 462, 100)],
            cls="truck", size=(80, 44))
    return [a, b]


def test_collision_fires_with_estimates():
    eng = AccidentRuleEngine()
    events = run(eng, head_on(), 6)
    assert [e.kind for e in events] == ["collision"]
    ev = events[0]
    assert ev.escalates and ev.track_ids == (1, 2)
    assert ev.vehicles == ["car", "truck"]
    # closing ~350 px/s over mean width 68 px, mean real width 2.15 m -> ~40 km/h
    assert 30 <= ev.estimates["impact_speed_kmh"] <= 50
    assert ev.confidence == 1.0
    # motionless time keeps growing after the event
    assert eng.motionless_seconds(ev.event_id) == pytest.approx(6 - ev.t, abs=0.1)
    assert eng.refresh(ev).estimates["motionless_seconds"] > 3


def test_metres_per_pixel_overrides_assumed_widths():
    eng = AccidentRuleEngine(RuleConfig(metres_per_pixel=0.05))
    ev = run(eng, head_on(), 6)[0]
    assert ev.estimates["impact_speed_kmh"] == pytest.approx(350 * 0.05 * 3.6, rel=0.05)


def test_overtake_with_overlapping_boxes_does_not_fire():
    fast = car(1, [(0, 0, 100), (6, 1200, 100)])             # 200 px/s
    slow = car(2, [(0, 200, 112), (6, 560, 112)], cls="truck", size=(80, 44))  # 60 px/s, overlaps
    eng = AccidentRuleEngine()
    assert run(eng, [fast, slow], 6) == []


def test_fast_pass_through_without_slowing_does_not_fire():
    a = car(1, [(0, 0, 100), (4, 800, 100)])
    b = car(2, [(0, 800, 104), (4, 0, 104)])
    assert run(AccidentRuleEngine(), [a, b], 4) == []


def test_gradual_slowdown_after_contact_does_not_fire():
    # 200 px/s into a parked truck, then only 150 -> 100 -> 50 -> 0 px/s over the next 3 s
    a = car(1, [(0, 0, 100), (1.975, 395, 100), (3, 549, 100), (4, 649, 100), (5, 699, 100), (6, 699, 100)])
    b = car(2, [(0, 463, 100), (6, 463, 100)], cls="truck", size=(80, 44))
    assert [e for e in run(AccidentRuleEngine(), [a, b], 6) if e.escalates] == []


def test_slow_queue_does_not_fire():
    queue = [car(i, [(0, 100 + 90 * i, 100), (10, 100 + 90 * i + 150, 100)]) for i in range(4)]
    queue[0].keys = [(0, 400, 100), (4, 400, 100), (10, 520, 100)]  # lead stops, then creeps
    assert run(AccidentRuleEngine(), queue, 10) == []


def test_stationary_struck_vehicle_scores_lower():
    mover = car(1, [(0, 0, 100), (1.5, 390, 100), (1.6, 398, 100), (6, 398, 100)])  # 260 px/s then stop
    parked = car(2, [(0, 462, 100), (6, 462, 100)], cls="truck", size=(80, 44))
    ev = [e for e in run(AccidentRuleEngine(), [mover, parked], 6) if e.escalates][0]
    assert ev.kind == "collision"
    assert ev.confidence == 0.85 == COLLISION_CONFIDENCE.score({"strong_approach", "stopped_after"})


def test_cooldown_blocks_repeat_for_same_pair():
    def bounce():
        a = car(1, [(0, 0, 100), (1.98, 396, 100), (2.1, 400, 100), (4, 400, 100), (5, 100, 100),
                    (6.98, 396, 100), (7.1, 400, 100), (9, 400, 100)])
        b = car(2, [(0, 760, 100), (1.98, 463, 100), (2.1, 462, 100), (9, 462, 100)],
                cls="truck", size=(80, 44))
        return [a, b]
    assert len(run(AccidentRuleEngine(), bounce(), 9)) == 1
    assert len(run(AccidentRuleEngine(RuleConfig(cooldown_s=2.0)), bounce(), 9)) == 2


def test_sudden_stop_is_advisory_only():
    solo = car(1, [(0, 0, 100), (2, 600, 100), (2.5, 640, 100), (6, 640, 100)])
    events = run(AccidentRuleEngine(), [solo], 6)
    assert [e.kind for e in events] == ["sudden_stop"]
    assert not events[0].escalates
    assert events[0].confidence < 0.5


def test_fallen_rider_fires_and_motionless_grows():
    eng = AccidentRuleEngine()
    events = [e for e in run(eng, rider_scene(), 8) if e.kind == "fallen_rider"]
    assert len(events) == 1
    ev = events[0]
    assert ev.escalates and ev.vehicles == ["two_wheeler"]
    assert ev.estimates["rider_down"] is True
    assert ev.track_ids == (1, 2)
    assert ev.confidence == FALLEN_RIDER_CONFIDENCE.score({"rider_associated", "deep_flip"})
    assert ev.t >= 2.0 + 0.8 + 2.0 - 0.1          # not before the hold time has passed
    assert eng.refresh(ev).estimates["motionless_seconds"] > ev.estimates["motionless_seconds"]


def test_rider_who_keeps_moving_after_flip_does_not_fire():
    bike, person = rider_scene(still_until=10)
    bike.keys[-2:] = [(2.8, 420, 227), (10, 1800, 227)]
    person.keys[-2:] = [(2.8, 454, 227), (10, 1834, 227)]
    assert [e for e in run(AccidentRuleEngine(), [bike, person], 8) if e.kind == "fallen_rider"] == []


def test_fallen_rider_needs_hold_time():
    events = run(AccidentRuleEngine(), rider_scene(), 3.8)
    assert [e for e in events if e.kind == "fallen_rider"] == []


def test_upright_rider_stopped_at_light_does_not_fire():
    bike = Actor(1, "motorcycle", (36, 18), [(0, 0, 223), (2, 300, 223), (9, 300, 223)])
    rider = Actor(2, "person", (16, 28), [(0, 0, 204), (2, 300, 204), (9, 300, 204)])
    assert [e for e in run(AccidentRuleEngine(), [bike, rider], 9) if e.escalates] == []


def test_lone_person_lying_next_to_two_wheeler_fires():
    bike = Actor(1, "motorcycle", (36, 18), [(0, 100, 223), (9, 100, 223)])
    person = Actor(2, "person", (16, 28), [(0, 150, 204), (2, 150, 204), (2.5, 150, 227), (9, 150, 227)],
                   size_keys=[(0, 16, 28), (2, 16, 28), (2.5, 34, 12), (9, 34, 12)])
    events = run(AccidentRuleEngine(), [bike, person], 9)
    assert [e.kind for e in events] == ["fallen_rider"]
    assert events[0].track_ids == (2, 1)


def test_collision_context_raises_fallen_rider_confidence():
    assert FALLEN_RIDER_CONFIDENCE.score({"collision_context"}) == pytest.approx(0.70)


def test_overturned_vehicle_flag_after_collision():
    a = car(1, [(0, 0, 100), (1.98, 396, 100), (2.1, 400, 100), (6, 400, 100)])
    truck = Actor(2, "truck", (40, 70), [(0, 760, 100), (1.98, 441, 100), (2.1, 440, 100), (6, 440, 100)],
                  size_keys=[(0, 40, 70), (2.5, 40, 70), (3.0, 90, 30), (6, 90, 30)])
    eng = AccidentRuleEngine()
    ev = [e for e in run(eng, [a, truck], 6) if e.kind == "collision"][0]
    assert ev.estimates["vehicle_overturned"] is False
    assert eng.refresh(ev).estimates["vehicle_overturned"] is True


def test_confidence_formula():
    assert COLLISION_CONFIDENCE.score(set()) == 0.45
    assert COLLISION_CONFIDENCE.score({"strong_approach", "both_decelerated", "stopped_after"}) == 1.0
    assert SUDDEN_STOP_CONFIDENCE.score({"full_stop"}) == 0.35
    assert FALLEN_RIDER_CONFIDENCE.score({"rider_associated", "deep_flip", "collision_context"}) == 1.0


def test_tracks_are_garbage_collected():
    eng = AccidentRuleEngine()
    eng.update(0.0, [Observation(1, "car", (0, 0, 50, 30), 0.0)])
    assert eng.track_count == 1
    eng.update(5.0, [])
    assert eng.track_count == 0


def test_track_churn_does_not_leak():
    eng = AccidentRuleEngine()
    for i in range(1500):
        t = i / 30
        obs = [Observation(i // 30, "car", (i, 0, i + 50, 30), t)]
        eng.update(t, obs)
    assert eng.track_count <= 3


def test_time_must_not_go_backwards():
    eng = AccidentRuleEngine()
    eng.update(1.0, [])
    with pytest.raises(ValueError):
        eng.update(0.5, [])


def test_unknown_event_id_raises():
    with pytest.raises(KeyError):
        AccidentRuleEngine().motionless_seconds("nope")
