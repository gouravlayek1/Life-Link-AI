import base64
import time

import cv2
import numpy as np

from app.models import IncidentStatus


def payload(**over):
    body = {"lat": 17.39, "lon": 78.49, "signals": {
        "source": "dashcam", "vehicles": ["two_wheeler", "truck"], "impact_speed_kmh": 55,
        "rider_down": True, "motionless_seconds": 45, "detector_confidence": 0.86}}
    body.update(over)
    return body


def run(world, sim_seconds, step=2.0):
    """Advance simulated time deterministically (wall dt * speed = step)."""
    world.speed = 1.0
    for _ in range(int(sim_seconds / step)):
        world.tick(step)


def jpeg_b64():
    ok, buf = cv2.imencode(".jpg", np.full((40, 60, 3), 90, np.uint8))
    assert ok
    return base64.b64encode(buf.tobytes()).decode()


def test_health_and_config(client):
    assert client.get("/api/health").json()["simulated_dispatch"] is True
    cfg = client.get("/api/config").json()
    assert {s["key"] for s in cfg["scenarios"]} >= {"rush-hour-five", "highway-pileup"}


def test_full_lifecycle_from_detection_to_closed(client, world):
    r = client.post("/api/incidents", json=payload(contacts=[{"name": "Asha", "phone": "+910000000000"}]))
    assert r.status_code == 201
    inc = r.json()
    assert inc["status"] == "awaiting_review" and inc["triage"]["level"] == "critical"

    plan = client.get("/api/state").json()["plan"]
    rec = plan["assignments"][0]
    assert rec["incident_id"] == inc["id"] and rec["hospital_id"] == "H1"

    d = client.post(f"/api/incidents/{inc['id']}/dispatch", json={"operator": "tester"})
    assert d.status_code == 200 and d.json()["status"] == "dispatched"
    unit_id = d.json()["assigned_unit_id"]

    run(world, 40 * 60)
    final = client.get(f"/api/incidents/{inc['id']}").json()
    assert final["status"] == "closed"
    assert final["arrived_sim_t"] > final["detected_sim_t"]
    texts = " | ".join(t["text"] for t in final["timeline"])
    assert "on scene" in texts and "Arrived at" in texts and "incident closed" in texts

    # Unit returns to base and becomes available again; the bed was consumed then recovered.
    run(world, 40 * 60)
    assert world.unit(unit_id).status.value == "available"
    assert world.hospital("H1").er_beds_free == 7

    bodies = [m["body"] for m in client.get("/api/state").json()["outbox"]]
    assert any("on the way" in b for b in bodies) and all(not m["delivered"] for m in client.get("/api/state").json()["outbox"])


def test_dispatch_requires_review_state_and_valid_units(client, world):
    inc = client.post("/api/incidents", json=payload()).json()
    assert client.post(f"/api/incidents/{inc['id']}/dispatch", json={"ambulance_id": "NOPE"}).status_code == 404
    assert client.post(f"/api/incidents/{inc['id']}/dispatch", json={}).status_code == 200
    again = client.post(f"/api/incidents/{inc['id']}/dispatch", json={})
    assert again.status_code == 409


def test_operator_override_is_recorded(client):
    inc = client.post("/api/incidents", json=payload()).json()
    d = client.post(f"/api/incidents/{inc['id']}/dispatch",
                    json={"ambulance_id": "A8", "hospital_id": "H2", "operator": "dr.rao"}).json()
    assert d["assigned_unit_id"] == "A8" and d["hospital_id"] == "H2"
    assert any("operator override" in t["text"] for t in d["timeline"])


def test_phone_confirmation_window_and_cancel(client, world):
    inc = client.post("/api/incidents", json=payload(confirmation_window_s=30)).json()
    assert inc["status"] == "pending_confirmation"
    assert client.get("/api/state").json()["plan"]["assignments"] == []   # not in the operator queue yet
    r = client.post(f"/api/incidents/{inc['id']}/cancel", json={"by": "reporter", "reason": "I'm OK"})
    assert r.json()["status"] == "cancelled"


def test_confirmation_window_escalates_automatically(client, world):
    inc = client.post("/api/incidents", json=payload(confirmation_window_s=1)).json()
    time.sleep(1.1)
    world.tick(0.0)
    assert world.get(inc["id"]).status == IncidentStatus.AWAITING_REVIEW


def test_reporter_ok_after_dispatch_does_not_stand_the_unit_down(client):
    inc = client.post("/api/incidents", json=payload()).json()
    client.post(f"/api/incidents/{inc['id']}/dispatch", json={})
    r = client.post(f"/api/incidents/{inc['id']}/cancel", json={"by": "reporter", "reason": "I'm OK"}).json()
    assert r["status"] == "dispatched"
    assert any("operator to verify" in t["text"] for t in r["timeline"])
    r = client.post(f"/api/incidents/{inc['id']}/cancel", json={"by": "operator", "reason": "verified false alarm"}).json()
    assert r["status"] == "cancelled"


def test_cannot_cancel_after_arrival(client, world):
    inc = client.post("/api/incidents", json=payload()).json()
    client.post(f"/api/incidents/{inc['id']}/dispatch", json={})
    run(world, 8 * 60)
    assert world.get(inc["id"]).status in (IncidentStatus.ON_SCENE, IncidentStatus.TRANSPORTING, IncidentStatus.AT_HOSPITAL)
    assert client.post(f"/api/incidents/{inc['id']}/cancel", json={"by": "operator"}).status_code == 409


def test_second_report_of_same_crash_is_merged_not_duplicated(client):
    a = client.post("/api/incidents", json=payload()).json()
    b = client.post("/api/incidents", json=payload(lat=17.3902, lon=78.4903,
                    signals={"source": "bystander", "fire_or_smoke": True, "detector_confidence": 0.6})).json()
    assert a["id"] == b["id"]
    assert b["signals"]["fire_or_smoke"] is True and b["signals"]["detector_confidence"] > 0.86
    assert len(client.get("/api/state").json()["incidents"]) == 1


def test_snapshot_upload_validation(client):
    ok = client.post("/api/incidents", json=payload(snapshot_b64=jpeg_b64()))
    assert ok.status_code == 201 and ok.json()["snapshot_url"].endswith(".jpg")
    assert client.get(ok.json()["snapshot_url"]).status_code == 200
    bad = client.post("/api/incidents", json=payload(lat=18.0, snapshot_b64=base64.b64encode(b"not an image").decode()))
    assert bad.status_code == 422


def test_input_validation(client):
    assert client.post("/api/incidents", json={"lat": 999, "lon": 0}).status_code == 422
    assert client.post("/api/incidents", json={"lat": 1, "lon": 1, "signals": {"impact_speed_kmh": -5}}).status_code == 422


def test_rush_hour_scenario_prioritises_and_respects_constraints(client, world):
    assert client.post("/api/sim/scenarios/rush-hour-five").status_code == 200
    world.speed = 1.0
    for _ in range(60):
        world.tick(2.0)                       # 120 sim seconds: all five incidents have been reported
    snap = client.get("/api/state").json()
    plan, incidents = snap["plan"], {i["id"]: i for i in snap["incidents"]}
    assert len(incidents) == 5 and snap["stats"]["units_available"] == 4
    assigned_levels = {incidents[a["incident_id"]]["triage"]["level"] for a in plan["assignments"]}
    assert len(plan["assignments"]) == 4 and len(plan["unassigned"]) == 1
    assert incidents[plan["unassigned"][0]["incident_id"]]["triage"]["level"] == "low"
    assert "critical" in assigned_levels
    assert plan["metrics"]["weighted_response_min"] <= plan["metrics"]["baseline_weighted_response_min"]
    # Hospital H2 is on diversion in this scenario and must not be recommended.
    assert all(a["hospital_id"] != "H2" for a in plan["assignments"])
    # No two assignments share a unit, and capacity is not over-promised.
    assert len({a["ambulance_id"] for a in plan["assignments"]}) == len(plan["assignments"])

    assert client.post("/api/dispatch/approve-plan", json={"operator": "tester"}).json()["approved"]
    assert world.stats().awaiting_review == 1


def test_autopilot_dispatches_only_when_enabled(client, world):
    client.post("/api/incidents", json=payload())
    run(world, 120)
    assert world.stats().awaiting_review == 1
    client.post("/api/sim/autopilot", json={"enabled": True})
    run(world, 60)
    assert world.stats().awaiting_review == 0


def test_websocket_pushes_snapshots(client):
    with client.websocket_connect("/ws") as ws:
        first = ws.receive_json()
    assert {"sim", "incidents", "ambulances", "hospitals", "plan", "stats"} <= set(first)


def test_audit_log_records_actions(client, world):
    inc = client.post("/api/incidents", json=payload()).json()
    client.post(f"/api/incidents/{inc['id']}/dispatch", json={"operator": "dr.rao"})
    lines = (world.data_dir / "audit.jsonl").read_text().splitlines()
    assert any("dr.rao" in line for line in lines)
