import { rankMap, sortIncidents } from "../lib/derive";
import { STATUS_LABEL, clock, waitingSeconds } from "../lib/format";
import { setState, useStore } from "../lib/store";
import { Empty, SeverityTag } from "../ui/bits";

export function Queue() {
  const snap = useStore((s) => s.snap);
  const selectedId = useStore((s) => s.selectedId);
  if (!snap) return <aside className="queue"><Empty title="Connecting to the server" /></aside>;

  const ranks = rankMap(snap.plan);
  const list = sortIncidents(snap.incidents, ranks);
  const unitFor = (id: string | null) => snap.ambulances.find((u) => u.id === id)?.callsign;

  return (
    <aside className="queue" aria-label="Incident queue">
      <header className="panel-head">
        <h2>Incidents</h2>
        <span className="muted">{snap.stats.awaiting_review} need review</span>
      </header>
      {list.length === 0 ? (
        <Empty title="No incidents yet">
          Start a scenario from the bar above, or run the detector on a video to send a real alert.
        </Empty>
      ) : (
        <ol className="queue-list">
          {list.map((i) => {
            const waiting = i.status === "awaiting_review";
            const rank = ranks[i.id];
            return (
              <li key={i.id}>
                <button
                  className={`qi sev-edge-${i.triage.level}${selectedId === i.id ? " is-selected" : ""}${i.status === "closed" || i.status === "cancelled" ? " is-done" : ""}`}
                  onClick={() => setState({ selectedId: selectedId === i.id ? null : i.id })}
                  aria-pressed={selectedId === i.id}
                >
                  <span className="qi-rank" aria-label={waiting && rank ? `Priority ${rank}` : undefined}>
                    {waiting && rank ? rank : ""}
                  </span>
                  <span className="qi-body">
                    <span className="qi-title">{i.title}</span>
                    <span className="qi-meta">
                      <SeverityTag level={i.triage.level} score={i.triage.score} />
                      <span>{STATUS_LABEL[i.status]}{i.assigned_unit_id ? `, ${unitFor(i.assigned_unit_id)}` : ""}</span>
                    </span>
                    {i.triage.needs_verification && <span className="qi-flag">Low confidence, verify with reporter</span>}
                  </span>
                  <span className="qi-time" title="Time since detection">
                    {waiting || i.status === "pending_confirmation" || i.status === "dispatched"
                      ? clock(waitingSeconds(i, snap.sim.t))
                      : ""}
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      )}
    </aside>
  );
}
