import type { Incident, IncidentStatus, Severity, UnitStatus } from "../types";

/** 125 -> "2:05"; 3725 -> "1:02:05". */
export function clock(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const mm = h ? String(m).padStart(2, "0") : String(m);
  return `${h ? h + ":" : ""}${mm}:${String(sec).padStart(2, "0")}`;
}

export function minutes(m: number | null | undefined): string {
  if (m == null) return "–";
  return m < 1 ? "<1 min" : `${Math.round(m)} min`;
}

export const SEVERITY_LABEL: Record<Severity, string> = {
  critical: "Critical", high: "High", moderate: "Moderate", low: "Low",
};

export const STATUS_LABEL: Record<IncidentStatus, string> = {
  pending_confirmation: "Waiting for the driver",
  awaiting_review: "Needs review",
  dispatched: "Unit on the way",
  on_scene: "Unit on scene",
  transporting: "Taking patient to hospital",
  at_hospital: "At hospital",
  closed: "Closed",
  cancelled: "Cancelled",
};

export const UNIT_STATUS_LABEL: Record<UnitStatus, string> = {
  available: "Available",
  en_route: "En route",
  on_scene: "On scene",
  transporting: "Transporting",
  at_hospital: "At hospital",
  returning: "Returning",
};

export const IN_PROGRESS: IncidentStatus[] = ["dispatched", "on_scene", "transporting", "at_hospital"];

export function waitingSeconds(inc: Incident, simT: number): number {
  return simT - inc.detected_sim_t;
}

export function responseMinutes(inc: Incident): number | null {
  return inc.arrived_sim_t == null ? null : (inc.arrived_sim_t - inc.detected_sim_t) / 60;
}

export function mapLink(lat: number, lon: number): string {
  return `https://www.openstreetmap.org/?mlat=${lat.toFixed(5)}&mlon=${lon.toFixed(5)}#map=17/${lat.toFixed(5)}/${lon.toFixed(5)}`;
}
