// Mirrors backend/app/models.py. Keep the two in sync.

export type Severity = "critical" | "high" | "moderate" | "low";
export type IncidentStatus =
  | "pending_confirmation" | "awaiting_review" | "dispatched" | "on_scene"
  | "transporting" | "at_hospital" | "closed" | "cancelled";
export type UnitType = "als" | "bls";
export type UnitStatus = "available" | "en_route" | "on_scene" | "transporting" | "at_hospital" | "returning";
export type VehicleKind =
  | "two_wheeler" | "bicycle" | "pedestrian" | "auto_rickshaw" | "car" | "van" | "bus" | "truck";

export interface Signals {
  source: "dashcam" | "phone" | "bystander" | "operator" | "simulator";
  vehicles: VehicleKind[];
  impact_speed_kmh: number | null;
  peak_g: number | null;
  rider_down: boolean;
  motionless_seconds: number | null;
  vehicle_overturned: boolean;
  fire_or_smoke: boolean;
  airbag_deployed: boolean | null;
  occupants_estimate: number | null;
  road_type: "urban" | "highway" | "rural";
  night: boolean;
  detector_confidence: number;
}

export interface Factor { key: string; label: string; points: number; detail: string }

export interface Triage {
  score: number;
  level: Severity;
  factors: Factor[];
  ambulance_type: UnitType;
  min_trauma_tier: number;
  needs_burn_care: boolean;
  fire_rescue_advised: boolean;
  additional_unit_advised: boolean;
  needs_verification: boolean;
  summary: string;
  disclaimer: string;
}

export interface TimelineEntry { sim_t: number; wall: string; actor: string; text: string }
export interface Contact { name: string; phone: string }

export interface Incident {
  id: string;
  status: IncidentStatus;
  title: string;
  lat: number;
  lon: number;
  source: Signals["source"];
  signals: Signals;
  triage: Triage;
  detected_sim_t: number;
  created_wall: string;
  snapshot_url: string | null;
  notes: string[];
  contacts: Contact[];
  reporter_id: string | null;
  confirm_deadline_wall: number | null;
  assigned_unit_id: string | null;
  hospital_id: string | null;
  dispatched_sim_t: number | null;
  arrived_sim_t: number | null;
  response_eta_min: number | null;
  timeline: TimelineEntry[];
}

export interface Hospital {
  id: string; name: string; lat: number; lon: number; trauma_tier: number;
  er_beds_total: number; er_beds_free: number; specialties: string[]; diversion: boolean; inbound: number;
}

export interface Ambulance {
  id: string; callsign: string; type: UnitType; status: UnitStatus;
  lat: number; lon: number; base_lat: number; base_lon: number; heading: number;
  incident_id: string | null; hospital_id: string | null; eta_min: number | null;
}

export interface HospitalOption {
  hospital_id: string; name: string; eta_min: number; score: number; reasons: string[]; cautions: string[];
}

export interface Assignment {
  incident_id: string; ambulance_id: string; callsign: string; eta_min: number;
  hospital_id: string | null; hospital_name: string | null; hospital_eta_min: number | null;
  rank: number; rationale: string[]; cautions: string[];
}

export interface PlanMetrics {
  incidents: number; units_available: number; weighted_response_min: number;
  baseline_weighted_response_min: number; improvement_pct: number; worst_case_eta_min: number;
  baseline_critical_eta_min: number | null; optimised_critical_eta_min: number | null;
}

export interface Plan {
  generated_sim_t: number;
  assignments: Assignment[];
  unassigned: { incident_id: string; rank: number; reason: string }[];
  metrics: PlanMetrics | null;
  hospital_options: Record<string, HospitalOption[]>;
}

export interface OutboxMessage {
  id: string; sim_t: number; wall: string; to_name: string; to_phone: string;
  incident_id: string; body: string; delivered: boolean;
}

export interface Stats {
  active_incidents: number; awaiting_review: number; units_available: number; units_total: number;
  avg_response_min: number | null; median_critical_response_min: number | null;
  hospitals_on_diversion: number; closed_today: number;
}

export interface SimInfo {
  t: number; speed: number; paused: boolean; autopilot: boolean; scenario: string | null; city: string;
}

export interface Snapshot {
  sim: SimInfo; incidents: Incident[]; ambulances: Ambulance[]; hospitals: Hospital[];
  plan: Plan; stats: Stats; outbox: OutboxMessage[]; log: TimelineEntry[];
}

export interface Config {
  city: { key: string; label: string; lat: number; lon: number; zoom: number };
  cities: string[];
  scenarios: { key: string; label: string; description: string }[];
  simulated_dispatch: boolean;
}
