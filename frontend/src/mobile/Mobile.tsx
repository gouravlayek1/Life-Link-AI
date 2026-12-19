import { useCallback, useEffect, useRef, useState } from "react";
import { CrashDetector, magnitudeG, type CrashEvent } from "../lib/crashDetector";
import { STATUS_LABEL, minutes } from "../lib/format";
import { api, toast, useStore } from "../lib/store";
import type { Contact, Incident } from "../types";
import { Toast } from "../ui/bits";

const CONFIRM_SECONDS = 20;
const STORE_KEY = "lifelink.contacts";

function loadContacts(): Contact[] {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.slice(0, 3) : [];
  } catch { return []; }
}
function saveContacts(c: Contact[]): void {
  try { localStorage.setItem(STORE_KEY, JSON.stringify(c)); } catch { /* private mode */ }
}

type Phase = "idle" | "countdown" | "tracking";

interface Fix { lat: number; lon: number; speedKmh: number | null; real: boolean }

export default function Mobile() {
  const snap = useStore((s) => s.snap);
  const config = useStore((s) => s.config);
  const [monitoring, setMonitoring] = useState(false);
  const [phase, setPhase] = useState<Phase>("idle");
  const [incidentId, setIncidentId] = useState<string | null>(null);
  const [secondsLeft, setSecondsLeft] = useState(CONFIRM_SECONDS);
  const [contacts, setContacts] = useState<Contact[]>(() => { const c = loadContacts(); return c.length ? c : [{ name: "", phone: "" }]; });
  const [sensor, setSensor] = useState<{ g: number; kmh: number | null; gps: boolean; motion: boolean }>({ g: 1, kmh: null, gps: false, motion: false });

  const detector = useRef(new CrashDetector());
  const fix = useRef<Fix | null>(null);
  const deadline = useRef(0);
  const wake = useRef<WakeLockSentinel | null>(null);

  const incident: Incident | undefined = snap?.incidents.find((i) => i.id === incidentId);

  const currentFix = useCallback((): Fix => {
    if (fix.current) return fix.current;
    return { lat: config?.city.lat ?? 17.385, lon: config?.city.lon ?? 78.4867, speedKmh: null, real: false };
  }, [config]);

  const report = useCallback(async (ev: CrashEvent) => {
    const f = currentFix();
    const valid = contacts.filter((c) => c.name.trim() && c.phone.trim());
    try {
      const inc = await api<Incident>("/api/incidents", "POST", {
        lat: f.lat, lon: f.lon,
        title: "Phone crash alert",
        reporter_id: "phone-demo",
        confirmation_window_s: CONFIRM_SECONDS,
        contacts: valid,
        signals: {
          source: "phone",
          peak_g: ev.peakG,
          impact_speed_kmh: ev.speedKmh,
          detector_confidence: ev.reason === "impact_at_speed" ? 0.8 : 0.65,
        },
      });
      setIncidentId(inc.id);
      deadline.current = Date.now() + CONFIRM_SECONDS * 1000;
      setSecondsLeft(CONFIRM_SECONDS);
      setPhase("countdown");
      try { navigator.vibrate?.([400, 200, 400, 200, 400]); } catch { /* unsupported */ }
    } catch (e) {
      toast(`Could not reach the server: ${(e as Error).message}`, "error");
    }
  }, [contacts, currentFix]);

  // Sensors: only while monitoring and idle.
  useEffect(() => {
    if (!monitoring) return;
    const det = detector.current;
    det.reset();
    let gpsId: number | undefined;
    const onMotion = (e: DeviceMotionEvent) => {
      const a = e.accelerationIncludingGravity;
      if (!a || a.x == null || a.y == null || a.z == null) return;
      const g = magnitudeG(a.x, a.y, a.z);
      setSensor((s) => ({ ...s, g, motion: true }));
      const ev = det.pushAcceleration(Date.now(), g);
      if (ev && phase === "idle") void report(ev);
    };
    window.addEventListener("devicemotion", onMotion);
    if ("geolocation" in navigator) {
      gpsId = navigator.geolocation.watchPosition(
        (p) => {
          const kmh = p.coords.speed != null ? p.coords.speed * 3.6 : null;
          fix.current = { lat: p.coords.latitude, lon: p.coords.longitude, speedKmh: kmh, real: true };
          if (kmh != null) det.pushSpeed(Date.now(), kmh);
          setSensor((s) => ({ ...s, kmh, gps: true }));
        },
        () => setSensor((s) => ({ ...s, gps: false })),
        { enableHighAccuracy: true, maximumAge: 2000 },
      );
    }
    (async () => { try { wake.current = (await navigator.wakeLock?.request("screen")) ?? null; } catch { /* optional */ } })();
    return () => {
      window.removeEventListener("devicemotion", onMotion);
      if (gpsId !== undefined) navigator.geolocation.clearWatch(gpsId);
      void wake.current?.release().catch(() => {});
      wake.current = null;
    };
  }, [monitoring, phase, report]);

  // Countdown display. The server escalates on its own clock even if this tab is closed.
  useEffect(() => {
    if (phase !== "countdown") return;
    const id = setInterval(() => setSecondsLeft(Math.max(0, Math.ceil((deadline.current - Date.now()) / 1000))), 250);
    return () => clearInterval(id);
  }, [phase]);

  // Move on once the server has escalated or the user cancelled.
  useEffect(() => {
    if (!incident) return;
    if (phase === "countdown" && incident.status !== "pending_confirmation") setPhase("tracking");
  }, [incident, phase]);

  const start = async () => {
    const DM = DeviceMotionEvent as unknown as { requestPermission?: () => Promise<string> };
    try {
      if (typeof DM.requestPermission === "function") {
        const res = await DM.requestPermission();
        if (res !== "granted") { toast("Motion access was denied, so crashes cannot be detected. You can still use the demo button.", "error"); }
      }
    } catch { /* not iOS */ }
    setMonitoring(true);
  };

  const simulate = () => {
    void report({ t: Date.now(), peakG: 7.4, speedKmh: 52, reason: "impact_at_speed" });
  };

  const respond = async (kind: "ok" | "help") => {
    if (!incidentId) return;
    try {
      if (kind === "ok") await api(`/api/incidents/${incidentId}/cancel`, "POST", { by: "reporter", reason: "user says they are OK" });
      else await api(`/api/incidents/${incidentId}/confirm`, "POST", {});
      setPhase(kind === "ok" ? "idle" : "tracking");
      if (kind === "ok") setIncidentId(null);
    } catch (e) { toast((e as Error).message, "error"); }
  };

  const updateContact = (n: number, patch: Partial<Contact>) => {
    const next = contacts.map((c, i) => (i === n ? { ...c, ...patch } : c));
    setContacts(next);
    saveContacts(next);
  };

  // ------------------------------------------------------------------ views
  if (phase === "countdown") {
    return (
      <div className="m-screen m-alert">
        <h1>Crash detected</h1>
        <p className="m-lead">Are you OK? If you do not answer, we will alert emergency responders.</p>
        <div className="m-count" role="timer" aria-live="polite">{secondsLeft}</div>
        <button className="m-btn m-ok" onClick={() => respond("ok")}>I'm OK</button>
        <button className="m-btn m-help" onClick={() => respond("help")}>Send help now</button>
        <p className="m-fine">This is a prototype. No real emergency service is contacted.</p>
        <Toast />
      </div>
    );
  }

  if (phase === "tracking" && incident) {
    const unit = snap?.ambulances.find((u) => u.id === incident.assigned_unit_id);
    const hospital = snap?.hospitals.find((h) => h.id === incident.hospital_id);
    const last = incident.timeline[incident.timeline.length - 1];
    const cancelled = incident.status === "cancelled";
    return (
      <div className="m-screen">
        <h1>{cancelled ? "Alert cancelled" : "Help is being arranged"}</h1>
        <div className="m-card">
          <p className="m-status">{STATUS_LABEL[incident.status]}</p>
          {unit && (incident.status === "dispatched" || incident.status === "transporting") && (
            <p className="m-eta">{unit.callsign} arrives in <b>{minutes(unit.eta_min)}</b></p>
          )}
          {hospital && incident.status !== "awaiting_review" && !cancelled && <p>Destination: {hospital.name}</p>}
          {incident.status === "awaiting_review" && <p>An operator is reviewing your alert now.</p>}
          {last && <p className="m-fine">Latest: {last.text}</p>}
        </div>
        <p className="m-fine">Emergency contacts you saved have been messaged (shown in the dispatcher's Activity tab, not actually sent).</p>
        <button className="m-btn m-quiet" onClick={() => { setPhase("idle"); setIncidentId(null); }}>Done</button>
        <Toast />
      </div>
    );
  }

  return (
    <div className="m-screen">
      <h1>Life-Link</h1>
      <p className="m-lead">Watches for a crash while you drive. If one is detected, you get 20 seconds to say you are OK before help is alerted.</p>

      <div className={`m-card m-monitor${monitoring ? " on" : ""}`}>
        <p className="m-status">{monitoring ? "Monitoring is on" : "Monitoring is off"}</p>
        {monitoring ? (
          <dl className="m-sensors">
            <div><dt>Motion sensor</dt><dd>{sensor.motion ? `${sensor.g.toFixed(1)} g` : "No data"}</dd></div>
            <div><dt>Speed</dt><dd>{sensor.kmh != null ? `${Math.round(sensor.kmh)} km/h` : sensor.gps ? "Unknown" : "No GPS"}</dd></div>
          </dl>
        ) : <p className="m-fine">Keep the screen on and the phone mounted or in a pocket.</p>}
        <button className={`m-btn ${monitoring ? "m-quiet" : ""}`} onClick={() => (monitoring ? setMonitoring(false) : void start())}>
          {monitoring ? "Stop monitoring" : "Start monitoring"}
        </button>
        {monitoring && !sensor.motion && (
          <p className="m-fine">No motion data yet. Phone sensors need a secure page (https or localhost), so over plain Wi-Fi use the demo button below.</p>
        )}
      </div>

      <div className="m-card">
        <p className="m-status">Emergency contact</p>
        <p className="m-fine">Messaged when an alert reaches responders. Saved on this phone only.</p>
        {contacts.map((c, n) => (
          <div className="m-contact" key={n}>
            <label>Name<input value={c.name} onChange={(e) => updateContact(n, { name: e.target.value })} autoComplete="name" maxLength={80} /></label>
            <label>Phone<input value={c.phone} onChange={(e) => updateContact(n, { phone: e.target.value })} inputMode="tel" autoComplete="tel" maxLength={32} /></label>
          </div>
        ))}
      </div>

      <div className="m-card">
        <p className="m-status">Try it without crashing</p>
        <p className="m-fine">Sends a simulated impact of 7.4 g at 52 km/h from {fix.current?.real ? "your location" : "the demo city"}.</p>
        <button className="m-btn m-demo" onClick={simulate}>Simulate a crash</button>
      </div>
      <Toast />
    </div>
  );
}
