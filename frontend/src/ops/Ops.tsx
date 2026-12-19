import { useState } from "react";
import { clock, minutes } from "../lib/format";
import { act, setState, useStore, type Tab } from "../lib/store";
import { Toast } from "../ui/bits";
import { MapView } from "../ui/MapView";
import { Detail } from "./Detail";
import { ActivityPanel, HospitalsPanel, PlanPanel, UnitsPanel } from "./Panels";
import { Queue } from "./Queue";

const TABS: { key: Tab; label: string }[] = [
  { key: "plan", label: "Plan" },
  { key: "units", label: "Units" },
  { key: "hospitals", label: "Hospitals" },
  { key: "activity", label: "Activity" },
];

function TopBar() {
  const snap = useStore((s) => s.snap);
  const config = useStore((s) => s.config);
  const connected = useStore((s) => s.connected);
  const [scenario, setScenario] = useState("rush-hour-five");
  const sim = snap?.sim;
  const st = snap?.stats;

  return (
    <header className="topbar">
      <div className="brand">
        <svg viewBox="0 0 32 32" width="28" height="28" aria-hidden="true">
          <rect width="32" height="32" rx="7" fill="#17212B" />
          <path d="M3 17h7l3-8 5 15 3-7h8" fill="none" stroke="#F1F2EE" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
          <circle cx="26" cy="9" r="2.6" fill="#E5483D" />
        </svg>
        <div>
          <b>Life-Link AI</b>
          <span>Dispatcher console</span>
        </div>
      </div>

      <div className="sim-badge" title="No real ambulance, hospital or phone number is contacted.">Simulated dispatch</div>

      <div className="controls">
        <label className="inline">
          <span className="sr">Scenario</span>
          <select value={scenario} onChange={(e) => setScenario(e.target.value)} aria-label="Scenario">
            {(config?.scenarios ?? []).map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
          </select>
        </label>
        <button className="btn primary" onClick={() => { setState({ selectedId: null }); act(`/api/sim/scenarios/${scenario}`); }}>Start scenario</button>
        <button className="btn" onClick={() => act("/api/sim/random-incident")}>Add random incident</button>
        <span className="sep" />
        <button className="btn" aria-pressed={sim?.paused} onClick={() => act("/api/sim/control", { paused: !sim?.paused })}>{sim?.paused ? "Resume" : "Pause"}</button>
        <label className="inline">
          <span className="sr">Simulation speed</span>
          <select value={sim?.speed ?? 8} onChange={(e) => act("/api/sim/control", { speed: Number(e.target.value) })} aria-label="Simulation speed">
            {[1, 4, 8, 20].map((v) => <option key={v} value={v}>{v}× speed</option>)}
          </select>
        </label>
        <label className="check" title="Approves the plan automatically 30 simulated seconds after each report. For unattended demos only.">
          <input type="checkbox" checked={!!sim?.autopilot} onChange={(e) => act("/api/sim/autopilot", { enabled: e.target.checked })} />
          Auto-approve (demo)
        </label>
        <button className="btn" onClick={() => { setState({ selectedId: null }); act("/api/sim/reset"); }}>Reset</button>
      </div>

      <dl className="stats">
        <div><dt>Clock</dt><dd className="mono">{clock(sim?.t ?? 0)}</dd></div>
        <div><dt>Need review</dt><dd>{st?.awaiting_review ?? 0}</dd></div>
        <div><dt>Units free</dt><dd>{st ? `${st.units_available}/${st.units_total}` : "–"}</dd></div>
        <div><dt>Critical arrival (median)</dt><dd>{minutes(st?.median_critical_response_min)}</dd></div>
        <div><dt>On diversion</dt><dd>{st?.hospitals_on_diversion ?? 0}</dd></div>
      </dl>
      <span className={`conn ${connected ? "on" : ""}`} role="status">{connected ? "Live" : "Reconnecting"}</span>
    </header>
  );
}

export default function Ops() {
  const snap = useStore((s) => s.snap);
  const tab = useStore((s) => s.tab);
  const selectedId = useStore((s) => s.selectedId);
  const selected = snap?.incidents.find((i) => i.id === selectedId);

  return (
    <div className="ops">
      <TopBar />
      <div className="workspace">
        <Queue />
        <main className="center"><MapView /></main>
        <aside className="side" aria-label={selected ? "Incident details" : "Planning panels"}>
          {snap && selected ? (
            <Detail inc={selected} />
          ) : (
            <>
              <div className="tabs" role="tablist">
                {TABS.map((t) => (
                  <button key={t.key} role="tab" aria-selected={tab === t.key} className={tab === t.key ? "on" : ""} onClick={() => setState({ tab: t.key })}>{t.label}</button>
                ))}
              </div>
              <div className="tab-body" role="tabpanel">
                {!snap ? <p className="muted pad">Connecting…</p>
                  : tab === "plan" ? <PlanPanel snap={snap} />
                  : tab === "units" ? <UnitsPanel snap={snap} />
                  : tab === "hospitals" ? <HospitalsPanel snap={snap} />
                  : <ActivityPanel snap={snap} />}
              </div>
            </>
          )}
        </aside>
      </div>
      <Toast />
    </div>
  );
}
