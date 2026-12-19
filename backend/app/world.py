"""The simulated world: incidents, units, hospitals, a clock, and the rules
that move them.  All state transitions live here so they can be unit-tested
without HTTP.

Everything an operator does is an explicit method call (`dispatch`, `cancel`,
...).  The only automatic dispatch is the optional *simulation autopilot*,
which exists to run unattended demos and is off by default.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, median
from typing import Optional

from .data import CITIES, DEFAULT_CITY, City, build_ambulances, build_hospitals
from .dispatch import build_plan, unit_eta
from .geo import StraightLineRouting, bearing_deg, haversine_km, interpolate
from .matching import rank_hospitals
from .models import (
    Ambulance, CancelRequest, Contact, DispatchRequest, Hospital, Incident, IncidentCreate,
    IncidentStatus, OutboxMessage, Plan, Severity, Signals, SimInfo, Snapshot, Stats,
    TimelineEntry, UnitStatus,
)
from .scenarios import SCENARIOS, Scenario, random_mix
from .triage import assess, describe

ACTIVE = {IncidentStatus.PENDING_CONFIRMATION, IncidentStatus.AWAITING_REVIEW, IncidentStatus.DISPATCHED,
          IncidentStatus.ON_SCENE, IncidentStatus.TRANSPORTING, IncidentStatus.AT_HOSPITAL}
MERGEABLE = {IncidentStatus.PENDING_CONFIRMATION, IncidentStatus.AWAITING_REVIEW,
             IncidentStatus.DISPATCHED, IncidentStatus.ON_SCENE}
MERGE_RADIUS_KM = 0.15
MERGE_WINDOW_S = 600
SCENE_MINUTES = {Severity.CRITICAL: 9, Severity.HIGH: 7, Severity.MODERATE: 5, Severity.LOW: 4}
HANDOVER_S = 6 * 60
BED_RECOVERY_S = 25 * 60
AUTOPILOT_DELAY_S = 30
MAX_SNAPSHOT_BYTES = 2_000_000


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class _Runtime:
    phase: str = "idle"          # idle | to_scene | on_scene | to_hospital | handover | returning | busy
    dwell_left: float = 0.0


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class World:
    def __init__(self, city_key: str = DEFAULT_CITY, data_dir: Optional[Path] = None, seed: int = 7) -> None:
        self.city: City = CITIES.get(city_key, CITIES[DEFAULT_CITY])
        self.data_dir = Path(data_dir or os.environ.get("LIFELINK_DATA_DIR") or
                             Path(__file__).resolve().parent.parent / "data")
        (self.data_dir / "snapshots").mkdir(parents=True, exist_ok=True)
        self.routing = StraightLineRouting()
        self.seed = seed
        self.reset()

    # ------------------------------------------------------------------ setup
    def reset(self) -> None:
        self.t = 0.0
        self.speed = 8.0
        self.paused = False
        self.autopilot = False
        self.scenario_key: Optional[str] = None
        self.hospitals: list[Hospital] = build_hospitals(self.city)
        self.units: list[Ambulance] = build_ambulances(self.city)
        self.incidents: dict[str, Incident] = {}
        self.outbox: list[OutboxMessage] = []
        self.log: list[TimelineEntry] = []
        self._counter = 0
        self._msg_counter = 0
        self._rt: dict[str, _Runtime] = {u.id: _Runtime() for u in self.units}
        self._bed_releases: list[tuple[float, str]] = []
        self._spawns: list[tuple[float, IncidentCreate]] = []
        self.rng = random.Random(self.seed)

    # ---------------------------------------------------------------- helpers
    def hospital(self, hid: str) -> Hospital:
        for h in self.hospitals:
            if h.id == hid:
                return h
        raise ApiError(404, f"Unknown hospital {hid}")

    def unit(self, uid: str) -> Ambulance:
        for u in self.units:
            if u.id == uid:
                return u
        raise ApiError(404, f"Unknown ambulance {uid}")

    def get(self, iid: str) -> Incident:
        inc = self.incidents.get(iid)
        if not inc:
            raise ApiError(404, f"Unknown incident {iid}")
        return inc

    def _tl(self, inc: Optional[Incident], actor: str, text: str) -> None:
        entry = TimelineEntry(sim_t=round(self.t, 1), wall=_iso(), actor=actor, text=text)
        if inc is not None:
            inc.timeline.append(entry)
            self.log.append(entry.model_copy(update={"text": f"{inc.id} · {text}"}))
        else:
            self.log.append(entry)
        del self.log[:-200]
        self._audit({"incident": inc.id if inc else None, "actor": actor, "text": text, "sim_t": entry.sim_t})

    def _audit(self, record: dict) -> None:
        """Append-only audit trail: who approved or cancelled what, and when."""
        try:
            with open(self.data_dir / "audit.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"wall": _iso(), **record}) + "\n")
        except OSError:
            pass

    def _notify(self, inc: Incident, body: str) -> None:
        """Queue an SMS to the reporter's emergency contacts.  Prototype only:
        messages are shown in the Outbox tab and never sent."""
        for c in inc.contacts:
            self._msg_counter += 1
            self.outbox.append(OutboxMessage(
                id=f"MSG-{self._msg_counter:04d}", sim_t=round(self.t, 1), wall=_iso(),
                to_name=c.name, to_phone=c.phone, incident_id=inc.id, body=body))
        del self.outbox[:-60]

    def _map_link(self, inc: Incident) -> str:
        return f"https://www.openstreetmap.org/?mlat={inc.lat:.5f}&mlon={inc.lon:.5f}#map=17/{inc.lat:.5f}/{inc.lon:.5f}"

    def _save_snapshot(self, iid: str, b64: str) -> Optional[str]:
        try:
            raw = base64.b64decode(b64.split(",", 1)[-1], validate=False)
        except (binascii.Error, ValueError):
            raise ApiError(422, "snapshot_b64 is not valid base64")
        if len(raw) > MAX_SNAPSHOT_BYTES:
            raise ApiError(413, "snapshot larger than 2 MB")
        if raw[:3] == b"\xff\xd8\xff":
            ext = "jpg"
        elif raw[:8] == b"\x89PNG\r\n\x1a\n":
            ext = "png"
        else:
            raise ApiError(422, "snapshot must be a JPEG or PNG image")
        (self.data_dir / "snapshots" / f"{iid}.{ext}").write_bytes(raw)
        return f"/snapshots/{iid}.{ext}"

    # -------------------------------------------------------------- incidents
    def create_incident(self, req: IncidentCreate) -> Incident:
        dup = self._find_duplicate(req)
        if dup:
            return self._merge(dup, req)

        self._counter += 1
        iid = f"INC-{self._counter:04d}"
        triage = assess(req.signals)
        pending = req.confirmation_window_s > 0
        inc = Incident(
            id=iid,
            status=IncidentStatus.PENDING_CONFIRMATION if pending else IncidentStatus.AWAITING_REVIEW,
            title=req.title or describe(req.signals), lat=req.lat, lon=req.lon,
            source=req.signals.source, signals=req.signals, triage=triage,
            detected_sim_t=round(self.t, 1), created_wall=_iso(),
            contacts=list(req.contacts), reporter_id=req.reporter_id,
            notes=[req.notes] if req.notes else [],
            confirm_deadline_wall=time.time() + req.confirmation_window_s if pending else None,
        )
        if req.snapshot_b64:
            inc.snapshot_url = self._save_snapshot(iid, req.snapshot_b64)
        self.incidents[iid] = inc
        self._tl(inc, "reporter", f"Detected via {req.signals.source} · severity {triage.level.value} ({triage.score:.0f}/100)")
        if pending:
            self._tl(inc, "system", f"Waiting {req.confirmation_window_s}s for the user to cancel before alerting operators")
        else:
            self._announce(inc)
        return inc

    def _announce(self, inc: Incident) -> None:
        self._tl(inc, "system", "Alert placed in the operator queue")
        self._notify(inc, (f"LIFE-LINK: a possible road accident was detected. Emergency services have been "
                           f"alerted and an operator is reviewing it. Location: {self._map_link(inc)}"))

    def _find_duplicate(self, req: IncidentCreate) -> Optional[Incident]:
        for inc in self.incidents.values():
            if inc.status in MERGEABLE and self.t - inc.detected_sim_t <= MERGE_WINDOW_S and \
                    haversine_km(inc.lat, inc.lon, req.lat, req.lon) <= MERGE_RADIUS_KM:
                return inc
        return None

    def _merge(self, inc: Incident, req: IncidentCreate) -> Incident:
        """A second report of the same crash corroborates the first rather than
        creating a duplicate that would compete for the same ambulance."""
        old, new = inc.signals, req.signals
        merged = old.model_copy(update=dict(
            vehicles=list(dict.fromkeys(old.vehicles + new.vehicles)),
            impact_speed_kmh=max(filter(None, [old.impact_speed_kmh, new.impact_speed_kmh]), default=None),
            peak_g=max(filter(None, [old.peak_g, new.peak_g]), default=None),
            rider_down=old.rider_down or new.rider_down,
            motionless_seconds=max(filter(None, [old.motionless_seconds, new.motionless_seconds]), default=None),
            vehicle_overturned=old.vehicle_overturned or new.vehicle_overturned,
            fire_or_smoke=old.fire_or_smoke or new.fire_or_smoke,
            occupants_estimate=max(filter(None, [old.occupants_estimate, new.occupants_estimate]), default=None),
            detector_confidence=min(1.0, max(old.detector_confidence, new.detector_confidence) + 0.08),
        ))
        before = inc.triage.level
        inc.signals = merged
        inc.triage = assess(merged)
        inc.contacts += [c for c in req.contacts if c.phone not in {x.phone for x in inc.contacts}]
        if req.snapshot_b64 and not inc.snapshot_url:
            inc.snapshot_url = self._save_snapshot(inc.id, req.snapshot_b64)
        self._tl(inc, "reporter", f"Corroborating report via {new.source} (confidence now {merged.detector_confidence:.2f})")
        if inc.triage.level != before:
            self._tl(inc, "system", f"Severity updated: {before.value} → {inc.triage.level.value}")
        if inc.status == IncidentStatus.PENDING_CONFIRMATION and new.source != "phone":
            self._escalate(inc, "second independent report received")
        return inc

    def _escalate(self, inc: Incident, why: str) -> None:
        if inc.status != IncidentStatus.PENDING_CONFIRMATION:
            return
        inc.status = IncidentStatus.AWAITING_REVIEW
        inc.confirm_deadline_wall = None
        self._tl(inc, "system", f"Escalated: {why}")
        self._announce(inc)

    def confirm(self, iid: str, by: str = "reporter") -> Incident:
        inc = self.get(iid)
        if inc.status != IncidentStatus.PENDING_CONFIRMATION:
            return inc
        self._escalate(inc, f"{by} asked for help now")
        return inc

    def cancel(self, iid: str, req: CancelRequest) -> Incident:
        inc = self.get(iid)
        by_reporter = req.by.startswith("reporter")
        if inc.status in (IncidentStatus.PENDING_CONFIRMATION, IncidentStatus.AWAITING_REVIEW):
            inc.status = IncidentStatus.CANCELLED
            inc.confirm_deadline_wall = None
            self._tl(inc, "reporter" if by_reporter else "operator", f"Cancelled ({req.reason})")
            self._notify(inc, "LIFE-LINK: this alert was cancelled. No emergency response is needed.")
        elif inc.status == IncidentStatus.DISPATCHED:
            if by_reporter:
                # A reporter saying "I'm fine" after a unit is rolling is information, not a stand-down order.
                self._tl(inc, "reporter", "Reporter says they are OK - operator to verify before standing down")
                return inc
            self._stand_down(inc, req)
        else:
            raise ApiError(409, f"Incident is {inc.status.value}; it can no longer be cancelled")
        return inc

    def _stand_down(self, inc: Incident, req: CancelRequest) -> None:
        unit = self.unit(inc.assigned_unit_id) if inc.assigned_unit_id else None
        if unit:
            unit.status, unit.incident_id, unit.hospital_id, unit.eta_min = UnitStatus.RETURNING, None, None, None
            self._rt[unit.id].phase = "returning"
        if inc.hospital_id:
            self.hospital(inc.hospital_id).inbound = max(0, self.hospital(inc.hospital_id).inbound - 1)
        inc.status = IncidentStatus.CANCELLED
        self._tl(inc, "operator", f"Unit stood down ({req.reason})")

    def add_note(self, iid: str, text: str, by: str) -> Incident:
        inc = self.get(iid)
        inc.notes.append(text)
        self._tl(inc, by, f"Note: {text}")
        return inc

    # --------------------------------------------------------------- dispatch
    def plan(self) -> Plan:
        queue = [i for i in self.incidents.values() if i.status == IncidentStatus.AWAITING_REVIEW]
        return build_plan(queue, self.units, self.hospitals, self.routing, self.t)

    def dispatch(self, iid: str, req: DispatchRequest) -> Incident:
        inc = self.get(iid)
        if inc.status != IncidentStatus.AWAITING_REVIEW:
            raise ApiError(409, f"Incident is {inc.status.value}, not awaiting review")
        plan = self.plan()
        rec = next((a for a in plan.assignments if a.incident_id == iid), None)

        unit_id = req.ambulance_id or (rec.ambulance_id if rec else None)
        if not unit_id:
            raise ApiError(409, "No unit is available for this incident")
        unit = self.unit(unit_id)
        if unit.status not in (UnitStatus.AVAILABLE, UnitStatus.RETURNING):
            raise ApiError(409, f"{unit.callsign} is {unit.status.value}")

        hosp_id = req.hospital_id or (rec.hospital_id if rec and rec.ambulance_id == unit_id else None)
        if not hosp_id:
            opts = plan.hospital_options.get(iid) or rank_hospitals(inc.lat, inc.lon, inc.triage,
                                                                    self.hospitals, self.routing)
            hosp_id = opts[0].hospital_id if opts else None
        if not hosp_id:
            raise ApiError(409, "No hospital available")
        hospital = self.hospital(hosp_id)

        eta = unit_eta(unit, inc, self.routing)
        unit.status, unit.incident_id, unit.hospital_id, unit.eta_min = UnitStatus.EN_ROUTE, inc.id, hospital.id, round(eta, 1)
        self._rt[unit.id] = _Runtime(phase="to_scene")
        hospital.inbound += 1
        inc.status = IncidentStatus.DISPATCHED
        inc.assigned_unit_id, inc.hospital_id = unit.id, hospital.id
        inc.dispatched_sim_t, inc.response_eta_min = round(self.t, 1), round(eta, 1)

        overridden = (req.ambulance_id and rec and req.ambulance_id != rec.ambulance_id) or \
                     (req.hospital_id and rec and req.hospital_id != rec.hospital_id)
        self._tl(inc, req.operator,
                 f"Approved {unit.callsign} (ETA {eta:.0f} min) → {hospital.name}" + (" · operator override" if overridden else ""))
        self._notify(inc, (f"LIFE-LINK: an ambulance ({unit.callsign}) is on the way, ETA about {eta:.0f} min. "
                           f"Location: {self._map_link(inc)}"))
        return inc

    def approve_plan(self, operator: str = "operator") -> list[Incident]:
        out = []
        for a in self.plan().assignments:
            try:
                out.append(self.dispatch(a.incident_id, DispatchRequest(operator=operator)))
            except ApiError:
                continue
        return out

    # -------------------------------------------------------------- simulation
    def tick(self, wall_dt: float) -> None:
        now = time.time()
        for inc in list(self.incidents.values()):
            if inc.status == IncidentStatus.PENDING_CONFIRMATION and inc.confirm_deadline_wall and now >= inc.confirm_deadline_wall:
                self._escalate(inc, "no response from the user within the confirmation window")
        if self.paused:
            return
        dt = wall_dt * self.speed
        self.t += dt

        for spawn_t, req in list(self._spawns):
            if self.t >= spawn_t:
                self._spawns.remove((spawn_t, req))
                self.create_incident(req)

        for release_t, hid in list(self._bed_releases):
            if self.t >= release_t:
                self._bed_releases.remove((release_t, hid))
                h = self.hospital(hid)
                h.er_beds_free = min(h.er_beds_total, h.er_beds_free + 1)

        for u in self.units:
            self._advance(u, dt)

        if self.autopilot:
            for a in self.plan().assignments:
                inc = self.incidents[a.incident_id]
                if self.t - inc.detected_sim_t >= AUTOPILOT_DELAY_S:
                    try:
                        self.dispatch(inc.id, DispatchRequest(operator="autopilot (simulation)"))
                    except ApiError:
                        pass

    def _move(self, u: Ambulance, lat: float, lon: float, dt: float) -> bool:
        road_km = haversine_km(u.lat, u.lon, lat, lon) * self.routing.detour_factor
        step = self.routing.avg_speed_kmh * dt / 3600.0
        if step >= road_km:
            u.lat, u.lon, u.eta_min = lat, lon, 0.0
            return True
        u.heading = round(bearing_deg(u.lat, u.lon, lat, lon), 1)
        u.lat, u.lon = interpolate(u.lat, u.lon, lat, lon, step / road_km)
        u.eta_min = round((road_km - step) / self.routing.avg_speed_kmh * 60.0, 1)
        return False

    def _advance(self, u: Ambulance, dt: float) -> None:
        rt = self._rt[u.id]
        inc = self.incidents.get(u.incident_id) if u.incident_id else None

        if rt.phase == "to_scene" and inc:
            if self._move(u, inc.lat, inc.lon, dt):
                u.status, rt.phase = UnitStatus.ON_SCENE, "on_scene"
                rt.dwell_left = SCENE_MINUTES[inc.triage.level] * 60
                inc.status, inc.arrived_sim_t = IncidentStatus.ON_SCENE, round(self.t, 1)
                mins = (self.t - inc.detected_sim_t) / 60
                self._tl(inc, "unit", f"{u.callsign} on scene · {mins:.1f} min after detection")
                self._notify(inc, f"LIFE-LINK: {u.callsign} has reached the scene.")
        elif rt.phase == "on_scene" and inc:
            rt.dwell_left -= dt
            if rt.dwell_left <= 0:
                hosp = self.hospital(inc.hospital_id)
                u.status, rt.phase = UnitStatus.TRANSPORTING, "to_hospital"
                inc.status = IncidentStatus.TRANSPORTING
                self._tl(inc, "unit", f"{u.callsign} leaving scene for {hosp.name}")
        elif rt.phase == "to_hospital" and inc:
            hosp = self.hospital(inc.hospital_id)
            if self._move(u, hosp.lat, hosp.lon, dt):
                u.status, rt.phase, rt.dwell_left = UnitStatus.AT_HOSPITAL, "handover", HANDOVER_S
                inc.status = IncidentStatus.AT_HOSPITAL
                hosp.inbound = max(0, hosp.inbound - 1)
                hosp.er_beds_free = max(0, hosp.er_beds_free - 1)
                self._bed_releases.append((self.t + BED_RECOVERY_S, hosp.id))
                self._tl(inc, "unit", f"Arrived at {hosp.name} · handover started")
                self._notify(inc, f"LIFE-LINK: the patient has arrived at {hosp.name}.")
        elif rt.phase == "handover" and inc:
            rt.dwell_left -= dt
            if rt.dwell_left <= 0:
                inc.status = IncidentStatus.CLOSED
                self._tl(inc, "unit", "Handover complete · incident closed")
                u.status, rt.phase = UnitStatus.RETURNING, "returning"
                u.incident_id = u.hospital_id = None
        elif rt.phase == "busy":
            rt.dwell_left -= dt
            if rt.dwell_left <= 0:
                u.status, rt.phase = UnitStatus.RETURNING, "returning"
        elif rt.phase == "returning":
            if self._move(u, u.base_lat, u.base_lon, dt):
                u.status, rt.phase, u.eta_min = UnitStatus.AVAILABLE, "idle", None

    # ---------------------------------------------------------------- scenarios
    def run_scenario(self, key: str) -> Scenario:
        if key not in SCENARIOS:
            raise ApiError(404, f"Unknown scenario {key}")
        self.reset()
        sc = SCENARIOS[key](self.city)
        self.scenario_key = sc.key
        for uid, secs in sc.busy_units.items():
            u = self.unit(uid)
            u.status = UnitStatus.AT_HOSPITAL
            self._rt[uid] = _Runtime(phase="busy", dwell_left=secs)
        for hid in sc.diversion:
            self.hospital(hid).diversion = True
        for hid, free in sc.beds.items():
            self.hospital(hid).er_beds_free = free
        self._spawns = [(s.delay_s, s.request) for s in sc.spawns]
        self._tl(None, "system", f"Scenario started: {sc.label}")
        self.tick(0.0)
        return sc

    def random_incident(self) -> Incident:
        sc = random_mix(self.city, seed=self.rng.randrange(10_000), count=1)
        return self.create_incident(sc.spawns[0].request)

    # ---------------------------------------------------------------- snapshot
    def stats(self) -> Stats:
        incs = list(self.incidents.values())
        responded = [(i.arrived_sim_t - i.detected_sim_t) / 60 for i in incs if i.arrived_sim_t is not None]
        crit = [(i.arrived_sim_t - i.detected_sim_t) / 60 for i in incs
                if i.arrived_sim_t is not None and i.triage.level == Severity.CRITICAL]
        return Stats(
            active_incidents=sum(1 for i in incs if i.status in ACTIVE),
            awaiting_review=sum(1 for i in incs if i.status == IncidentStatus.AWAITING_REVIEW),
            units_available=sum(1 for u in self.units if u.status == UnitStatus.AVAILABLE),
            units_total=len(self.units),
            avg_response_min=round(mean(responded), 1) if responded else None,
            median_critical_response_min=round(median(crit), 1) if crit else None,
            hospitals_on_diversion=sum(1 for h in self.hospitals if h.diversion),
            closed_today=sum(1 for i in incs if i.status == IncidentStatus.CLOSED),
        )

    def snapshot(self) -> Snapshot:
        incs = sorted(self.incidents.values(), key=lambda i: i.detected_sim_t)
        done = [i for i in incs if i.status in (IncidentStatus.CLOSED, IncidentStatus.CANCELLED)][-12:]
        shown = [i for i in incs if i.status in ACTIVE] + done
        return Snapshot(
            sim=SimInfo(t=round(self.t, 1), speed=self.speed, paused=self.paused, autopilot=self.autopilot,
                        scenario=self.scenario_key, city=self.city.key),
            incidents=shown, ambulances=self.units, hospitals=self.hospitals, plan=self.plan(),
            stats=self.stats(), outbox=self.outbox[-30:], log=self.log[-80:],
        )
