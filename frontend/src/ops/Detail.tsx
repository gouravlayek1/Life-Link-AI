import { useEffect, useState } from "react";
import { haversineKm } from "../lib/geo";
import { STATUS_LABEL, clock, mapLink, minutes } from "../lib/format";
import { act, setState, useStore } from "../lib/store";
import type { Incident, Snapshot } from "../types";
import { Section, SeverityTag } from "../ui/bits";

const VEHICLE: Record<string, string> = {
  two_wheeler: "Two-wheeler", bicycle: "Bicycle", pedestrian: "Pedestrian", auto_rickshaw: "Auto-rickshaw",
  car: "Car", van: "Van", bus: "Bus", truck: "Truck",
};

export function Detail({ inc }: { inc: Incident }) {
  const snap = useStore((s) => s.snap) as Snapshot;
  const [unitSel, setUnitSel] = useState<string | null>(null);
  const [hospSel, setHospSel] = useState<string | null>(null);
  const [note, setNote] = useState("");
  useEffect(() => { setUnitSel(null); setHospSel(null); setNote(""); }, [inc.id]);

  const { plan } = snap;
  const rec = plan.assignments.find((a) => a.incident_id === inc.id);
  const waitingUnit = plan.unassigned.find((u) => u.incident_id === inc.id);
  const opts = plan.hospital_options[inc.id] ?? [];
  const freeUnits = snap.ambulances.filter((u) => u.status === "available" || u.status === "returning");
  const unitId = unitSel ?? rec?.ambulance_id ?? freeUnits[0]?.id ?? "";
  const hospId = hospSel ?? rec?.hospital_id ?? opts[0]?.hospital_id ?? "";
  const unit = snap.ambulances.find((u) => u.id === (inc.assigned_unit_id ?? ""));
  const hospital = snap.hospitals.find((h) => h.id === (inc.hospital_id ?? ""));
  const s = inc.signals;
  const t = inc.triage;
  const review = inc.status === "awaiting_review";
  const overridden = review && ((unitSel && rec && unitSel !== rec.ambulance_id) || (hospSel && rec && hospSel !== rec.hospital_id));
  const base = `/api/incidents/${inc.id}`;

  const dispatch = () => act(`${base}/dispatch`, { ambulance_id: unitId || null, hospital_id: hospId || null, operator: "operator" });

  return (
    <div className="detail">
      <header className="detail-head">
        <div>
          <p className="muted id">{inc.id}</p>
          <h2>{inc.title}</h2>
          <p className="status-line">{STATUS_LABEL[inc.status]}{unit ? `, ${unit.callsign}` : ""}</p>
        </div>
        <button className="icon-btn" onClick={() => setState({ selectedId: null })} aria-label="Close details">×</button>
      </header>

      <div className="triage-card">
        <div className="triage-top">
          <SeverityTag level={t.level} score={t.score} />
          <span className="muted">score out of 100</span>
        </div>
        <p>{t.summary}</p>
        {t.needs_verification && <p className="warn">Low confidence in this report. Confirm with the reporter before relying on the score.</p>}
        <ul className="advice">
          <li>Recommended: {t.ambulance_type === "als" ? "advanced life support (ALS)" : "basic life support (BLS)"} unit</li>
          <li>Hospital needs: trauma tier {t.min_trauma_tier} or better{t.needs_burn_care ? ", burn care" : ""}</li>
          {t.additional_unit_advised && <li>Additional unit advised</li>}
          {t.fire_rescue_advised && <li>Fire and rescue advised</li>}
        </ul>
        <p className="disclaimer">{t.disclaimer}</p>
      </div>

      <Section title="Why this score">
        <ul className="factors">
          {t.factors.map((f) => (
            <li key={f.key}>
              <div className="factor-row"><span>{f.label}</span><b>+{f.points}</b></div>
              <div className="bar" aria-hidden="true"><i style={{ width: `${Math.min(100, (f.points / 36) * 100)}%` }} /></div>
              <p className="muted">{f.detail}</p>
            </li>
          ))}
          {t.factors.length === 0 && <li className="muted">No severity evidence was reported.</li>}
        </ul>
      </Section>

      <Section title="Evidence">
        {inc.snapshot_url && <img className="snapshot" src={inc.snapshot_url} alt="Frame from the camera at the moment the accident was detected" />}
        <dl className="kv">
          <dt>Reported by</dt><dd>{s.source}, confidence {Math.round(s.detector_confidence * 100)}%</dd>
          {s.vehicles.length > 0 && (<><dt>Involved</dt><dd>{s.vehicles.map((v) => VEHICLE[v] ?? v).join(", ")}</dd></>)}
          {s.impact_speed_kmh != null && (<><dt>Impact speed</dt><dd>about {Math.round(s.impact_speed_kmh)} km/h</dd></>)}
          {s.peak_g != null && (<><dt>Peak force</dt><dd>{s.peak_g} g</dd></>)}
          {s.motionless_seconds != null && (<><dt>Motionless</dt><dd>{Math.round(s.motionless_seconds)} s</dd></>)}
          <dt>Location</dt>
          <dd><a href={mapLink(inc.lat, inc.lon)} target="_blank" rel="noreferrer">{inc.lat.toFixed(4)}, {inc.lon.toFixed(4)}</a></dd>
        </dl>
        <p className="chips">
          {s.rider_down && <span className="chip">Person down</span>}
          {s.fire_or_smoke && <span className="chip chip-alert">Fire or smoke</span>}
          {s.vehicle_overturned && <span className="chip">Overturned</span>}
          {s.airbag_deployed && <span className="chip">Airbag deployed</span>}
          {s.night && <span className="chip">Night</span>}
          {s.road_type === "highway" && <span className="chip">Highway</span>}
        </p>
      </Section>

      {review && (
        <Section title="Dispatch (simulated)">
          {waitingUnit && <p className="warn">{waitingUnit.reason}. You can still choose a unit manually.</p>}
          <label className="field">
            <span>Ambulance</span>
            <select value={unitId} onChange={(e) => setUnitSel(e.target.value)}>
              {freeUnits.length === 0 && <option value="">No unit free</option>}
              {freeUnits.map((u) => {
                const km = haversineKm(u.lat, u.lon, inc.lat, inc.lon);
                return <option key={u.id} value={u.id}>{u.callsign}, {u.type.toUpperCase()}, {km.toFixed(1)} km away{u.id === rec?.ambulance_id ? " (recommended)" : ""}</option>;
              })}
            </select>
          </label>
          {rec && <ul className="why">{rec.rationale.map((r) => <li key={r}>{r}</li>)}{rec.cautions.map((c) => <li key={c} className="warn-li">{c}</li>)}</ul>}

          <fieldset className="field">
            <legend>Destination hospital</legend>
            {opts.map((o, n) => (
              <label key={o.hospital_id} className={`opt${hospId === o.hospital_id ? " is-on" : ""}`}>
                <input type="radio" name={`h-${inc.id}`} checked={hospId === o.hospital_id} onChange={() => setHospSel(o.hospital_id)} />
                <span>
                  <b>{o.name}</b>{n === 0 ? " (recommended)" : ""}
                  <span className="muted"> {minutes(o.eta_min)} from the scene</span>
                  <span className="opt-notes">{o.reasons.slice(1).join(", ")}</span>
                  {o.cautions.length > 0 && <span className="opt-notes warn-text">{o.cautions.join(", ")}</span>}
                </span>
              </label>
            ))}
          </fieldset>

          <div className="actions">
            <button className="btn primary" onClick={dispatch} disabled={!unitId || !hospId}>
              {overridden ? "Approve with my changes" : "Approve dispatch"}
            </button>
            <button className="btn" onClick={() => act(`${base}/cancel`, { by: "operator", reason: "false alarm" })}>Mark as false alarm</button>
          </div>
          <p className="muted small">Nothing is sent to a real ambulance. Approving starts a simulated response and queues a message to the reporter's contacts.</p>
        </Section>
      )}

      {inc.status === "pending_confirmation" && (
        <Section title="Waiting for the driver">
          <p>The phone asked the user to confirm. If they do not answer, the alert reaches the queue automatically.</p>
          <div className="actions">
            <button className="btn primary" onClick={() => act(`${base}/confirm`)}>Treat as real now</button>
            <button className="btn" onClick={() => act(`${base}/cancel`, { by: "operator", reason: "false alarm" })}>Mark as false alarm</button>
          </div>
        </Section>
      )}

      {unit && hospital && inc.status !== "closed" && inc.status !== "cancelled" && (
        <Section title="Response">
          <dl className="kv">
            <dt>Unit</dt><dd>{unit.callsign}, {unit.type.toUpperCase()}</dd>
            <dt>Hospital</dt><dd>{hospital.name}</dd>
            <dt>{inc.status === "dispatched" ? "Arrives in" : inc.status === "transporting" ? "Hospital in" : "Status"}</dt>
            <dd>{inc.status === "dispatched" || inc.status === "transporting" ? minutes(unit.eta_min) : STATUS_LABEL[inc.status]}</dd>
            {inc.response_eta_min != null && (<><dt>First estimate</dt><dd>{minutes(inc.response_eta_min)}</dd></>)}
          </dl>
          {inc.status === "dispatched" && (
            <div className="actions"><button className="btn" onClick={() => act(`${base}/cancel`, { by: "operator", reason: "verified false alarm" })}>Stand unit down</button></div>
          )}
        </Section>
      )}

      <Section title="Timeline">
        <ol className="timeline">
          {inc.timeline.map((e, n) => (
            <li key={n}><time>{clock(e.sim_t)}</time><span><b>{e.actor}</b> {e.text}</span></li>
          ))}
        </ol>
        {inc.notes.length > 0 && <ul className="notes">{inc.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>}
        <form className="note-form" onSubmit={(e) => { e.preventDefault(); if (note.trim()) { act(`${base}/notes`, { text: note.trim(), by: "operator" }); setNote(""); } }}>
          <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Add a note for the log" aria-label="Add a note" maxLength={500} />
          <button className="btn" type="submit" disabled={!note.trim()}>Add note</button>
        </form>
      </Section>
    </div>
  );
}
