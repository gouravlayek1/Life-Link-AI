"""Domain models and the public API contract for LIFE-LINK AI.

Everything the detector, the phone app and the dashboard exchange with the
backend is defined here.  The system is *decision support*: nothing in this
module represents an autonomous medical or dispatch decision.
"""
from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------- #
# Enumerations
# --------------------------------------------------------------------------- #
class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MODERATE = "moderate"
    LOW = "low"


class IncidentStatus(str, Enum):
    PENDING_CONFIRMATION = "pending_confirmation"  # phone user can still cancel
    AWAITING_REVIEW = "awaiting_review"            # in the operator queue
    DISPATCHED = "dispatched"                      # unit approved and en route
    ON_SCENE = "on_scene"
    TRANSPORTING = "transporting"
    AT_HOSPITAL = "at_hospital"
    CLOSED = "closed"
    CANCELLED = "cancelled"                        # false alarm / user is fine


class UnitType(str, Enum):
    ALS = "als"  # advanced life support
    BLS = "bls"  # basic life support


class UnitStatus(str, Enum):
    AVAILABLE = "available"
    EN_ROUTE = "en_route"
    ON_SCENE = "on_scene"
    TRANSPORTING = "transporting"
    AT_HOSPITAL = "at_hospital"
    RETURNING = "returning"


VehicleKind = Literal[
    "two_wheeler", "bicycle", "pedestrian", "auto_rickshaw",
    "car", "van", "bus", "truck",
]
Source = Literal["dashcam", "phone", "bystander", "operator", "simulator"]
RoadType = Literal["urban", "highway", "rural"]


# --------------------------------------------------------------------------- #
# Evidence sent by a reporter (detector, phone, bystander, operator)
# --------------------------------------------------------------------------- #
class Signals(BaseModel):
    """Everything we know about an accident, as reported.  All optional except
    the detector confidence; unknown values simply do not contribute."""

    source: Source = "operator"
    vehicles: list[VehicleKind] = Field(default_factory=list)
    impact_speed_kmh: Optional[float] = Field(None, ge=0, le=300)
    peak_g: Optional[float] = Field(None, ge=0, le=200)
    rider_down: bool = False
    motionless_seconds: Optional[float] = Field(None, ge=0)
    vehicle_overturned: bool = False
    fire_or_smoke: bool = False
    airbag_deployed: Optional[bool] = None
    occupants_estimate: Optional[int] = Field(None, ge=0, le=100)
    road_type: RoadType = "urban"
    night: bool = False
    detector_confidence: float = Field(0.75, ge=0, le=1)


class Contact(BaseModel):
    name: str = Field(..., max_length=80)
    phone: str = Field(..., max_length=32)


class IncidentCreate(BaseModel):
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    signals: Signals = Field(default_factory=Signals)
    title: Optional[str] = Field(None, max_length=140)
    notes: Optional[str] = Field(None, max_length=1000)
    snapshot_b64: Optional[str] = Field(
        None, description="Base64 JPEG/PNG of the frame that triggered detection (<= 2 MB)"
    )
    contacts: list[Contact] = Field(default_factory=list, max_length=5)
    reporter_id: Optional[str] = Field(None, max_length=64)
    # Phone flow: create the incident immediately but give the user a window to
    # say "I'm OK".  If the window elapses it is escalated automatically, which
    # still works if the phone is destroyed in the crash.
    confirmation_window_s: int = Field(0, ge=0, le=120)


class CancelRequest(BaseModel):
    by: str = Field("operator", max_length=64)
    reason: str = Field("false_alarm", max_length=200)


class DispatchRequest(BaseModel):
    """Operator approval.  Leave ids empty to accept the recommendation."""
    ambulance_id: Optional[str] = None
    hospital_id: Optional[str] = None
    operator: str = Field("operator", max_length=64)


class NoteRequest(BaseModel):
    text: str = Field(..., max_length=500)
    by: str = Field("operator", max_length=64)


class SimControl(BaseModel):
    speed: Optional[float] = Field(None, ge=0.5, le=60)
    paused: Optional[bool] = None


class AutopilotRequest(BaseModel):
    enabled: bool


# --------------------------------------------------------------------------- #
# Derived / stored objects
# --------------------------------------------------------------------------- #
class Factor(BaseModel):
    key: str
    label: str
    points: float
    detail: str


class Triage(BaseModel):
    score: float                       # 0-100
    level: Severity
    factors: list[Factor]              # explainable contributions
    ambulance_type: UnitType           # recommended capability
    min_trauma_tier: int               # 1 = comprehensive ... 3 = basic ER
    needs_burn_care: bool
    fire_rescue_advised: bool
    additional_unit_advised: bool
    needs_verification: bool           # low confidence / uncorroborated
    summary: str
    disclaimer: str = (
        "Automated estimate from limited evidence. Decision support only; "
        "final triage and dispatch decisions belong to trained personnel."
    )


class TimelineEntry(BaseModel):
    sim_t: float                       # simulated seconds since scenario start
    wall: str                          # ISO timestamp
    actor: str                         # system | operator | unit | reporter
    text: str


class Incident(BaseModel):
    id: str
    status: IncidentStatus
    title: str
    lat: float
    lon: float
    source: Source
    signals: Signals
    triage: Triage
    detected_sim_t: float
    created_wall: str
    snapshot_url: Optional[str] = None
    notes: list[str] = Field(default_factory=list)
    contacts: list[Contact] = Field(default_factory=list)
    reporter_id: Optional[str] = None
    confirm_deadline_wall: Optional[float] = None  # epoch seconds
    assigned_unit_id: Optional[str] = None
    hospital_id: Optional[str] = None
    dispatched_sim_t: Optional[float] = None
    arrived_sim_t: Optional[float] = None
    response_eta_min: Optional[float] = None       # ETA at time of approval
    timeline: list[TimelineEntry] = Field(default_factory=list)


class Hospital(BaseModel):
    id: str
    name: str
    lat: float
    lon: float
    trauma_tier: int                   # 1 comprehensive, 2 major, 3 basic
    er_beds_total: int
    er_beds_free: int
    specialties: list[str]
    diversion: bool = False
    inbound: int = 0                   # patients currently heading here


class Ambulance(BaseModel):
    id: str
    callsign: str
    type: UnitType
    status: UnitStatus
    lat: float
    lon: float
    base_lat: float
    base_lon: float
    heading: float = 0.0
    incident_id: Optional[str] = None
    hospital_id: Optional[str] = None
    eta_min: Optional[float] = None    # to current destination


class HospitalOption(BaseModel):
    hospital_id: str
    name: str
    eta_min: float
    score: float                       # lower is better (minutes-equivalent)
    reasons: list[str]
    cautions: list[str]


class Assignment(BaseModel):
    incident_id: str
    ambulance_id: str
    callsign: str
    eta_min: float
    hospital_id: Optional[str]
    hospital_name: Optional[str]
    hospital_eta_min: Optional[float]
    rank: int
    rationale: list[str]
    cautions: list[str] = Field(default_factory=list)


class Unassigned(BaseModel):
    incident_id: str
    rank: int
    reason: str


class PlanMetrics(BaseModel):
    incidents: int
    units_available: int
    weighted_response_min: float       # optimised plan
    baseline_weighted_response_min: float  # first-come-first-served nearest unit
    improvement_pct: float
    worst_case_eta_min: float
    baseline_critical_eta_min: Optional[float] = None
    optimised_critical_eta_min: Optional[float] = None


class Plan(BaseModel):
    generated_sim_t: float
    assignments: list[Assignment]
    unassigned: list[Unassigned]
    metrics: Optional[PlanMetrics] = None
    hospital_options: dict[str, list[HospitalOption]] = Field(default_factory=dict)


class OutboxMessage(BaseModel):
    id: str
    sim_t: float
    wall: str
    channel: Literal["sms"] = "sms"
    to_name: str
    to_phone: str
    incident_id: str
    body: str
    delivered: bool = False            # always False: prototype never sends


class Stats(BaseModel):
    active_incidents: int
    awaiting_review: int
    units_available: int
    units_total: int
    avg_response_min: Optional[float]
    median_critical_response_min: Optional[float]
    hospitals_on_diversion: int
    closed_today: int


class SimInfo(BaseModel):
    t: float
    speed: float
    paused: bool
    autopilot: bool
    scenario: Optional[str] = None
    city: str


class Snapshot(BaseModel):
    sim: SimInfo
    incidents: list[Incident]
    ambulances: list[Ambulance]
    hospitals: list[Hospital]
    plan: Plan
    stats: Stats
    outbox: list[OutboxMessage]
    log: list[TimelineEntry]
