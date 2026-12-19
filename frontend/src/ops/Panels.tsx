import { UNIT_STATUS_LABEL, clock, minutes } from "../lib/format";
import { act, setState } from "../lib/store";
import type { Snapshot } from "../types";
import { Empty, SeverityTag } from "../ui/bits";

export function PlanPanel({ snap }: { snap: Snapshot }) {
  const { plan } = snap;
  const incidents = new Map(snap.incidents.map((i) => [i.id, i]));
  const m = plan.metrics;
  if (!m) {
    return (
      <Empty title="Nothing waiting for review">
        When incidents arrive, this tab recommends which ambulance goes where and in what order. You approve each one.
      </Empty>
    );
  }
  const saved = m.baseline_weighted_response_min - m.weighted_response_min;
  return (
    <div className="plan">
      <div className="plan-summary">
        <p className="lead">
          {m.incidents} incident{m.incidents === 1 ? "" : "s"}, {m.units_available} unit{m.units_available === 1 ? "" : "s"} free.
          {plan.unassigned.length > 0 && ` ${plan.unassigned.length} will wait for a unit.`}
        </p>
        <dl className="compare">
          <div><dt>Urgency-weighted wait, nearest-unit-first</dt><dd>{m.baseline_weighted_response_min.toFixed(0)}</dd></div>
          <div><dt>Urgency-weighted wait, this plan</dt><dd>{m.weighted_response_min.toFixed(0)}</dd></div>
          <div><dt>Difference</dt><dd>{saved > 0.5 ? `${m.improvement_pct.toFixed(0)}% lower` : "No change"}</dd></div>
          {m.optimised_critical_eta_min != null && (
            <div><dt>Critical incidents, average arrival</dt><dd>{minutes(m.optimised_critical_eta_min)}{m.baseline_critical_eta_min != null && m.baseline_critical_eta_min !== m.optimised_critical_eta_min ? ` (was ${minutes(m.baseline_critical_eta_min)})` : ""}</dd></div>
          )}
        </dl>
        <p className="muted small">
          The wait figure is the planner's own estimate: each incident's minutes of delay multiplied by its urgency. It is not a measured patient outcome.
        </p>
      </div>

      <ol className="assign-list">
        {plan.assignments.map((a) => {
          const inc = incidents.get(a.incident_id);
          if (!inc) return null;
          return (
            <li key={a.incident_id} className="assign">
              <button className="assign-main" onClick={() => setState({ selectedId: a.incident_id })}>
                <span className="qi-rank">{a.rank}</span>
                <span>
                  <b>{inc.title}</b>
                  <span className="assign-line"><SeverityTag level={inc.triage.level} /> {a.callsign} arrives in {minutes(a.eta_min)}</span>
                  <span className="assign-line muted">Then {a.hospital_name ?? "no hospital"}{a.hospital_eta_min != null ? `, ${minutes(a.hospital_eta_min)} drive` : ""}</span>
                  {a.rationale.slice(1).map((r) => <span key={r} className="assign-line muted">{r}</span>)}
                  {a.cautions.map((c) => <span key={c} className="assign-line warn-text">{c}</span>)}
                </span>
              </button>
              <button className="btn small-btn" onClick={() => act(`/api/incidents/${a.incident_id}/dispatch`, { operator: "operator" })}>Approve</button>
            </li>
          );
        })}
        {plan.unassigned.map((u) => {
          const inc = incidents.get(u.incident_id);
          if (!inc) return null;
          return (
            <li key={u.incident_id} className="assign is-waiting">
              <button className="assign-main" onClick={() => setState({ selectedId: u.incident_id })}>
                <span className="qi-rank">{u.rank}</span>
                <span>
                  <b>{inc.title}</b>
                  <span className="assign-line"><SeverityTag level={inc.triage.level} /> No unit recommended</span>
                  <span className="assign-line muted">{u.reason}</span>
                </span>
              </button>
            </li>
          );
        })}
      </ol>

      {plan.assignments.length > 1 && (
        <button className="btn primary wide" onClick={() => act("/api/dispatch/approve-plan", { operator: "operator" })}>
          Approve all {plan.assignments.length} recommendations
        </button>
      )}
      <p className="muted small">Recommendations update as units move and new reports arrive. Dispatch here is simulated.</p>
    </div>
  );
}

export function UnitsPanel({ snap }: { snap: Snapshot }) {
  const inc = new Map(snap.incidents.map((i) => [i.id, i]));
  return (
    <table className="grid">
      <thead><tr><th>Unit</th><th>Status</th><th>Task</th><th className="num">ETA</th></tr></thead>
      <tbody>
        {snap.ambulances.map((u) => (
          <tr key={u.id} className={u.status === "available" ? "" : "busy"}>
            <td><b>{u.callsign}</b> <span className="muted">{u.type.toUpperCase()}</span></td>
            <td>{UNIT_STATUS_LABEL[u.status]}</td>
            <td>{u.incident_id ? <button className="link" onClick={() => setState({ selectedId: u.incident_id })}>{inc.get(u.incident_id)?.title ?? u.incident_id}</button> : <span className="muted">None</span>}</td>
            <td className="num">{u.eta_min != null && u.eta_min > 0 ? minutes(u.eta_min) : ""}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function HospitalsPanel({ snap }: { snap: Snapshot }) {
  return (
    <ul className="hospitals">
      {snap.hospitals.map((h) => {
        const taken = h.er_beds_total - h.er_beds_free;
        return (
          <li key={h.id} className={h.diversion ? "is-diverting" : ""}>
            <div className="h-top"><b>{h.name}</b><span className="muted">Tier {h.trauma_tier}</span></div>
            <div className="beds" role="img" aria-label={`${h.er_beds_free} of ${h.er_beds_total} ER beds free`}>
              {Array.from({ length: h.er_beds_total }, (_, n) => <i key={n} className={n < taken ? "on" : ""} />)}
            </div>
            <p className="small">
              {h.er_beds_free} of {h.er_beds_total} ER beds free{h.inbound > 0 ? `, ${h.inbound} patient${h.inbound === 1 ? "" : "s"} on the way` : ""}
              {h.diversion && <b className="warn-text"> On diversion</b>}
            </p>
            <p className="muted small">{h.specialties.length ? h.specialties.join(", ") : "General emergency care"}</p>
          </li>
        );
      })}
    </ul>
  );
}

export function ActivityPanel({ snap }: { snap: Snapshot }) {
  const log = [...snap.log].reverse();
  const out = [...snap.outbox].reverse();
  return (
    <div className="activity">
      <h3 className="sub">Messages to emergency contacts</h3>
      {out.length === 0 ? <p className="muted small">None yet. A phone alert with saved contacts will queue messages here.</p> : (
        <ul className="sms">
          {out.map((m) => (
            <li key={m.id}>
              <p className="small muted">To {m.to_name} ({m.to_phone}) at {clock(m.sim_t)}</p>
              <p>{m.body}</p>
              <p className="small muted">Prototype: not sent</p>
            </li>
          ))}
        </ul>
      )}
      <h3 className="sub">Event log</h3>
      {log.length === 0 ? <p className="muted small">No events yet.</p> : (
        <ol className="timeline">
          {log.map((e, n) => <li key={n}><time>{clock(e.sim_t)}</time><span>{e.text}</span></li>)}
        </ol>
      )}
    </div>
  );
}
