"""Rule engine: tracked road users in, accident events out.

Pure Python (standard library only).  Feed it one frame at a time::

    engine = AccidentRuleEngine()
    for t, observations in frames:
        for event in engine.update(t, observations):
            ...

Units and normalisation
-----------------------
Pixel speeds depend on camera zoom, so every speed threshold is expressed in
*box widths per second* ("sizes/s").  A car at 50 km/h crosses roughly 7.7 of
its own widths per second.  Closing speed is the relative velocity of two
boxes projected onto the line joining their centres, divided by the mean box
width.

What this is *not*: the engine has no ego-motion compensation.  With a moving
dashcam every pixel speed is relative to the camera, so thresholds need
calibrating on real footage (see README).  Nothing here has been validated on
real crashes.

Events
------
``collision``     boxes touch after a fast approach, then at least one of them
                  loses >60 % of its speed within ~1 s (or stops).  Touching
                  alone (overtaking, queues) never fires.
``fallen_rider``  a two-wheeler plus nearby person flips from upright to wide
                  within ~1.5 s and then stays still for ``hold_s``.  A person
                  box that flips from upright to wide next to a two-wheeler
                  and stays still counts too.
``sudden_stop``   a fast vehicle loses >80 % of its speed within 1 s without
                  touching anything.  Advisory; does not escalate.

Confidence
----------
Each event kind has a ``ConfidenceModel``: a base score for the core
conditions plus a fixed weight per extra criterion that was met, capped at 1.
The tables are the module constants ``COLLISION_CONFIDENCE`` etc.; there is no
learned component.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Iterable, Mapping, Optional

from .types import API_VEHICLE_KIND, Box, DetectedEvent, Observation

TWO_WHEELERS = frozenset({"motorcycle", "bicycle"})
VEHICLES = frozenset({"car", "bus", "truck", "motorcycle", "bicycle", "auto_rickshaw"})
ROAD_USERS = VEHICLES | {"person"}
ENCLOSED_VEHICLES = frozenset({"car", "bus", "truck", "auto_rickshaw"})

_NEVER = -math.inf


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
def _default_real_widths() -> dict[str, float]:
    return {
        "person": 0.5,
        "bicycle": 0.6,
        "motorcycle": 0.8,
        "auto_rickshaw": 1.4,
        "car": 1.8,
        "bus": 2.5,
        "truck": 2.5,
    }


@dataclass(frozen=True)
class RuleConfig:
    """All thresholds.  Speeds are in box widths per second unless noted."""

    # -- tracking / bookkeeping
    history_s: float = 6.0            # how much box history is kept per track
    track_ttl_s: float = 1.5          # unseen tracks are dropped after this
    velocity_window_s: float = 0.3    # window for speed estimates
    stationary_window_s: float = 0.5  # longer window for "is it standing still"
    stationary_speed: float = 0.2     # at or below this = standing still
    moving_speed: float = 0.5         # must be above this to count as "was moving"
    cooldown_s: float = 30.0          # same (kind, track) cannot fire again within this
    event_ttl_s: float = 120.0        # how long refresh()/motionless_seconds() work

    # -- contact: boxes touch when the gap between them is at most this
    # fraction of the smaller box's size (sqrt of area).  Overlapping boxes
    # have a gap of 0, so any overlap counts as contact.
    contact_gap_frac: float = 0.05

    # -- collision
    min_pre_s: float = 0.3            # pair must be seen apart this long before contact
    max_pre_gap_s: float = 0.5        # ... and not longer than this since last apart frame
    closing_speed: float = 1.5        # approach speed needed before contact
    post_delay_s: float = 0.4         # start judging deceleration this long after contact
    post_window_s: float = 1.2        # stop judging this long after contact
    decel_drop: float = 0.6           # a track must lose more than this share of its speed

    # -- fallen rider (aspect = height / width)
    flip_window_s: float = 1.5        # upright -> wide must happen within this
    upright_aspect: float = 1.0       # rider + bike combined box, upright
    wide_aspect: float = 0.8          # ... and fallen
    deep_flip_factor: float = 0.5     # aspect below factor*wide_aspect counts as a deep flip
    person_upright_aspect: float = 1.5  # lone person box, upright (height / width)
    person_wide_ratio: float = 1.2    # lone person box, fallen (width / height)
    rider_gap_frac: float = 0.3       # person within this * bike width = its rider
    person_near_frac: float = 1.0     # lone fallen person must be this * bike width from a bike
    hold_s: float = 2.0               # must stay still this long after the flip
    collision_context_s: float = 10.0  # a collision this recent corroborates a fall

    # -- sudden stop
    stop_pre_speed: float = 2.0       # vehicle must have been at least this fast
    stop_drop: float = 0.8            # ... and lose this share within stop_window_s
    stop_window_s: float = 1.0

    # -- overturned vehicle (rough aspect heuristic, see README)
    overturn_ratio: float = 2.0       # recent max aspect / current aspect
    overturn_wide_aspect: float = 0.6  # current aspect must be at most this

    # -- impact speed estimate
    real_widths_m: Mapping[str, float] = field(default_factory=_default_real_widths)
    metres_per_pixel: Optional[float] = None  # overrides real_widths_m when set


# --------------------------------------------------------------------------- #
# Confidence
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ConfidenceModel:
    """confidence = min(1, base + sum(weight of each criterion that was met))."""

    base: float
    weights: Mapping[str, float]

    def score(self, met: Iterable[str]) -> float:
        total = self.base + sum(self.weights[name] for name in set(met))
        return round(min(1.0, total), 4)


COLLISION_CONFIDENCE = ConfidenceModel(
    base=0.45,  # touch after a fast approach AND a sharp deceleration
    weights={
        "strong_approach": 0.15,    # closing speed >= 2x the threshold
        "both_decelerated": 0.15,   # both tracks lost speed, not just one
        "stopped_after": 0.25,      # a decelerating track is standing still
    },
)
FALLEN_RIDER_CONFIDENCE = ConfidenceModel(
    base=0.45,  # upright -> wide flip followed by the hold time
    weights={
        "rider_associated": 0.15,   # flip seen on a rider+bike box (not a lone person)
        "deep_flip": 0.15,          # aspect fell below deep_flip_factor * wide_aspect
        "collision_context": 0.25,  # a collision involving these tracks fired recently
    },
)
SUDDEN_STOP_CONFIDENCE = ConfidenceModel(
    base=0.20,
    weights={
        "very_fast_before": 0.10,   # pre-stop speed >= 2x the threshold
        "full_stop": 0.15,          # now standing still
    },
)


# --------------------------------------------------------------------------- #
# Geometry
# --------------------------------------------------------------------------- #
def _w(b: Box) -> float:
    return b[2] - b[0]


def _h(b: Box) -> float:
    return b[3] - b[1]


def _centre(b: Box) -> tuple[float, float]:
    return (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0


def _size(b: Box) -> float:
    return math.sqrt(max(_w(b) * _h(b), 1e-9))


def _gap(a: Box, b: Box) -> float:
    """Euclidean distance between two boxes; 0 if they overlap."""
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return math.hypot(dx, dy)


def _union(boxes: Iterable[Box]) -> Box:
    bs = list(boxes)
    return (min(b[0] for b in bs), min(b[1] for b in bs),
            max(b[2] for b in bs), max(b[3] for b in bs))


# --------------------------------------------------------------------------- #
# Internal state
# --------------------------------------------------------------------------- #
class _Track:
    def __init__(self, track_id: int, cls: str) -> None:
        self.id = track_id
        self.cls = cls
        self.samples: deque[tuple[float, Box]] = deque()
        self.last_t = _NEVER

    def add(self, t: float, box: Box, history_s: float) -> None:
        self.samples.append((t, box))
        self.last_t = t
        while self.samples and self.samples[0][0] < t - history_s:
            self.samples.popleft()

    @property
    def box(self) -> Box:
        return self.samples[-1][1]

    def sample_at(self, t_ref: float) -> Optional[tuple[float, Box]]:
        for s in reversed(self.samples):
            if s[0] <= t_ref:
                return s
        return None

    def _window(self, t_ref: float, window: float) -> list[tuple[float, Box]]:
        out: list[tuple[float, Box]] = []
        for s in reversed(self.samples):
            if s[0] > t_ref:
                continue
            if s[0] < t_ref - window:
                break
            out.append(s)
        out.reverse()
        return out

    def velocity(self, t_ref: float, window: float) -> Optional[tuple[float, float]]:
        """Centre velocity in px/s over the window ending at ``t_ref``."""
        s = self._window(t_ref, window)
        if len(s) < 2:
            return None
        dt = s[-1][0] - s[0][0]
        if dt < 0.5 * window:
            return None
        (x0, y0), (x1, y1) = _centre(s[0][1]), _centre(s[-1][1])
        return (x1 - x0) / dt, (y1 - y0) / dt

    def speed(self, t_ref: float, window: float) -> Optional[float]:
        """Speed in box widths per second, or None with too little history."""
        v = self.velocity(t_ref, window)
        if v is None:
            return None
        s = self._window(t_ref, window)
        return math.hypot(*v) / max(_w(s[-1][1]), 1e-9)

    def recent_aspects(self, t: float, window: float) -> list[float]:
        return [_h(b) / _w(b) for ts, b in self.samples if ts >= t - window]


@dataclass
class _Pre:
    """Pre-contact measurements for a candidate collision."""

    closing_norm: float
    closing_px: float
    mean_width_px: float
    speeds: dict[int, float]


@dataclass
class _Pair:
    apart_since: Optional[float] = None
    last_apart: Optional[float] = None
    touching: bool = False
    contact_t: float = 0.0
    pre: Optional[_Pre] = None


class _FlipState:
    """Tracks an upright -> wide aspect flip followed by stillness."""

    def __init__(self) -> None:
        self.hist: deque[tuple[float, float]] = deque()
        self.flip_t: Optional[float] = None
        self.min_aspect = math.inf
        self.still_since: Optional[float] = None
        self.rider_associated = False
        self.fired = False  # one event per flip, regardless of cooldown

    def step(self, t: float, aspect: float, upright_min: float, wide_max: float,
             window: float, rider_associated: bool) -> None:
        while self.hist and self.hist[0][0] < t - window:
            self.hist.popleft()
        if aspect >= upright_min:
            self.flip_t = None
            self.still_since = None
            self.min_aspect = math.inf
            self.fired = False
        elif aspect < wide_max and self.flip_t is None \
                and any(a >= upright_min for _, a in self.hist):
            self.flip_t = t
            self.rider_associated = rider_associated
        if self.flip_t is not None:
            self.min_aspect = min(self.min_aspect, aspect)
        self.hist.append((t, aspect))


@dataclass
class _Record:
    event: DetectedEvent
    still_since: Optional[float]
    overturned: bool = False


# --------------------------------------------------------------------------- #
# Engine
# --------------------------------------------------------------------------- #
class AccidentRuleEngine:
    """Deterministic, single-threaded, no global state."""

    def __init__(self, config: Optional[RuleConfig] = None) -> None:
        self.cfg = config or RuleConfig()
        self._now = _NEVER
        self._counter = 0
        self._tracks: dict[int, _Track] = {}
        self._pairs: dict[tuple[int, int], _Pair] = {}
        self._riders: dict[int, _FlipState] = {}     # keyed by two-wheeler track id
        self._persons: dict[int, _FlipState] = {}    # keyed by person track id
        self._rider_pairs: set[tuple[int, int]] = set()
        self._riders_of: dict[int, list[_Track]] = {}  # bike id -> its riders this frame
        self._last_touch: dict[int, float] = {}
        self._last_fired: dict[tuple[str, int], float] = {}
        self._collided: dict[int, float] = {}
        self._fallen: dict[int, float] = {}
        self._records: dict[str, _Record] = {}

    # ---- public API ------------------------------------------------------- #
    @property
    def track_count(self) -> int:
        return len(self._tracks)

    def update(self, t: float, observations: Iterable[Observation]) -> list[DetectedEvent]:
        """Process one frame.  ``t`` (seconds) must not go backwards.

        Returns the events that fired on this frame (usually none).
        """
        if t < self._now:
            raise ValueError(f"time went backwards: {t} < {self._now}")
        self._now = t
        self._ingest(t, observations)
        self._garbage_collect(t)
        live = [tr for tr in self._tracks.values() if tr.last_t == t]
        self._associate_riders(live)

        events: list[DetectedEvent] = []
        events += self._collisions(live, t)
        events += self._fallen_riders(live, t)
        events += self._fallen_persons(live, t)
        events += self._sudden_stops(live, t)
        self._update_records(live, t)
        return [e for e in events if e is not None]

    def motionless_seconds(self, event_id: str) -> float:
        """Seconds the event's tracks have currently been standing still.

        Resets to 0 if any of them moves again.  Raises KeyError for unknown
        or expired events (older than ``event_ttl_s``).
        """
        rec = self._record(event_id)
        return 0.0 if rec.still_since is None else max(0.0, self._now - rec.still_since)

    def refresh(self, event: DetectedEvent) -> DetectedEvent:
        """Copy of ``event`` with estimates updated to the latest frame."""
        rec = self._record(event.event_id)
        est = dict(event.estimates)
        est["motionless_seconds"] = round(self.motionless_seconds(event.event_id), 2)
        est["vehicle_overturned"] = bool(est.get("vehicle_overturned")) or rec.overturned
        est["rider_down"] = bool(est.get("rider_down")) or any(
            i in self._fallen for i in event.track_ids)
        return replace(event, estimates=est)

    # ---- bookkeeping ------------------------------------------------------ #
    def _record(self, event_id: str) -> _Record:
        try:
            return self._records[event_id]
        except KeyError:
            raise KeyError(f"unknown or expired event id {event_id!r}") from None

    def _ingest(self, t: float, observations: Iterable[Observation]) -> None:
        for ob in observations:
            if ob.cls not in ROAD_USERS or not (ob.box[2] > ob.box[0] and ob.box[3] > ob.box[1]):
                continue
            tr = self._tracks.get(ob.track_id)
            if tr is None or tr.cls != ob.cls:
                tr = self._tracks[ob.track_id] = _Track(ob.track_id, ob.cls)
            tr.add(t, ob.box, self.cfg.history_s)

    def _garbage_collect(self, t: float) -> None:
        gone = {i for i, tr in self._tracks.items() if t - tr.last_t > self.cfg.track_ttl_s}
        for i in gone:
            del self._tracks[i]
            self._riders.pop(i, None)
            self._persons.pop(i, None)
            self._last_touch.pop(i, None)
        for key in [k for k in self._pairs if k[0] not in self._tracks or k[1] not in self._tracks]:
            del self._pairs[key]
        horizon = t - self.cfg.cooldown_s
        self._last_fired = {k: v for k, v in self._last_fired.items() if v > horizon}
        ttl = t - self.cfg.event_ttl_s
        self._records = {k: r for k, r in self._records.items() if r.event.t > ttl}
        self._collided = {k: v for k, v in self._collided.items() if v > ttl}
        self._fallen = {k: v for k, v in self._fallen.items() if v > ttl}

    def _associate_riders(self, live: list[_Track]) -> None:
        """Pair each person with the nearest two-wheeler within ``rider_gap_frac``."""
        self._rider_pairs = set()
        self._riders_of = {}
        bikes = [tr for tr in live if tr.cls in TWO_WHEELERS]
        for p in (tr for tr in live if tr.cls == "person"):
            best: Optional[tuple[float, _Track]] = None
            for b in bikes:
                g = _gap(p.box, b.box)
                if g <= self.cfg.rider_gap_frac * _w(b.box) and (best is None or g < best[0]):
                    best = (g, b)
            if best is not None:
                b = best[1]
                self._riders_of.setdefault(b.id, []).append(p)
                self._rider_pairs.add((min(p.id, b.id), max(p.id, b.id)))

    def _is_still(self, tracks: list[_Track], t: float) -> Optional[bool]:
        """True/False if all/not-all tracks are standing still; None if unknown."""
        speeds = [tr.speed(t, self.cfg.stationary_window_s) for tr in tracks]
        if not speeds or any(s is None for s in speeds):
            return None
        return all(s <= self.cfg.stationary_speed for s in speeds)  # type: ignore[operator]

    def _emit(self, kind: str, t: float, model: ConfidenceModel, met: set[str],
              track_ids: tuple[int, ...], classes: Iterable[str], *,
              impact_speed_kmh: Optional[float] = None, rider_down: bool = False,
              still_since: Optional[float] = None) -> Optional[DetectedEvent]:
        if any(t - self._last_fired.get((kind, i), _NEVER) < self.cfg.cooldown_s
               for i in track_ids):
            return None
        for i in track_ids:
            self._last_fired[(kind, i)] = t
        self._counter += 1
        vehicles = list(dict.fromkeys(API_VEHICLE_KIND[c] for c in classes))
        event = DetectedEvent(
            kind=kind, t=t, confidence=model.score(met), track_ids=track_ids,
            vehicles=vehicles, event_id=f"{kind}-{self._counter}",
            estimates={
                "impact_speed_kmh": impact_speed_kmh,
                "rider_down": rider_down,
                "motionless_seconds": 0.0 if still_since is None else round(t - still_since, 2),
                "vehicle_overturned": False,
            },
        )
        self._records[event.event_id] = _Record(event, still_since)
        if kind == "collision":
            for i in track_ids:
                self._collided[i] = t
        elif kind == "fallen_rider":
            for i in track_ids:
                self._fallen[i] = t
        return event

    # ---- collision -------------------------------------------------------- #
    def _touching(self, a: Box, b: Box) -> bool:
        return _gap(a, b) <= self.cfg.contact_gap_frac * min(_size(a), _size(b))

    def _collisions(self, live: list[_Track], t: float) -> list[Optional[DetectedEvent]]:
        out: list[Optional[DetectedEvent]] = []
        for i, a in enumerate(live):
            for b in live[i + 1:]:
                if a.cls == "person" and b.cls == "person":
                    continue
                key = (min(a.id, b.id), max(a.id, b.id))
                if key in self._rider_pairs:
                    continue
                st = self._pairs.setdefault(key, _Pair())
                if self._touching(a.box, b.box):
                    self._last_touch[a.id] = self._last_touch[b.id] = t
                    if not st.touching:
                        st.pre = self._pre_contact(a, b, st, t)
                        st.contact_t = t
                    st.touching = True
                    st.apart_since = None
                else:
                    st.touching = False
                    if st.apart_since is None:
                        st.apart_since = t
                    st.last_apart = t
                if st.pre is not None:
                    out.append(self._judge_collision(a, b, st, t))
        return out

    def _pre_contact(self, a: _Track, b: _Track, st: _Pair, t: float) -> Optional[_Pre]:
        cfg = self.cfg
        if st.apart_since is None or st.last_apart is None:
            return None
        if t - st.last_apart > cfg.max_pre_gap_s or st.last_apart - st.apart_since < cfg.min_pre_s:
            return None
        ref = st.last_apart
        va, vb = a.velocity(ref, cfg.velocity_window_s), b.velocity(ref, cfg.velocity_window_s)
        sa, sb = a.sample_at(ref), b.sample_at(ref)
        if va is None or vb is None or sa is None or sb is None:
            return None
        (ax, ay), (bx, by) = _centre(sa[1]), _centre(sb[1])
        dx, dy = bx - ax, by - ay
        dist = math.hypot(dx, dy)
        if dist < 1e-6:
            return None
        closing_px = ((va[0] - vb[0]) * dx + (va[1] - vb[1]) * dy) / dist
        mean_w = (_w(sa[1]) + _w(sb[1])) / 2.0
        closing_norm = closing_px / mean_w
        if closing_norm < cfg.closing_speed:
            return None
        speeds = {a.id: math.hypot(*va) / _w(sa[1]), b.id: math.hypot(*vb) / _w(sb[1])}
        return _Pre(closing_norm, closing_px, mean_w, speeds)

    def _judge_collision(self, a: _Track, b: _Track, st: _Pair, t: float) -> Optional[DetectedEvent]:
        cfg = self.cfg
        pre = st.pre
        assert pre is not None
        since = t - st.contact_t
        if since > cfg.post_window_s:
            st.pre = None
            return None
        if since < cfg.post_delay_s:
            return None
        decelerated: list[tuple[_Track, float]] = []
        for tr in (a, b):
            now = tr.speed(t, cfg.velocity_window_s)
            before = pre.speeds[tr.id]
            if now is not None and before >= cfg.moving_speed \
                    and now <= max(cfg.stationary_speed, (1.0 - cfg.decel_drop) * before):
                decelerated.append((tr, now))
        if not decelerated:
            return None
        met = set()
        if pre.closing_norm >= 2 * cfg.closing_speed:
            met.add("strong_approach")
        if len(decelerated) == 2:
            met.add("both_decelerated")
        if any(now <= cfg.stationary_speed for _, now in decelerated):
            met.add("stopped_after")
        st.pre = None
        ids = tuple(sorted((a.id, b.id)))
        return self._emit(
            "collision", t, COLLISION_CONFIDENCE, met, ids, (a.cls, b.cls),
            impact_speed_kmh=self._impact_speed_kmh(pre, a.cls, b.cls),
            still_since=t if self._is_still([a, b], t) else None,
        )

    def _impact_speed_kmh(self, pre: _Pre, cls_a: str, cls_b: str) -> float:
        """Rough impact (closing) speed estimate in km/h.

        Converts the pre-contact closing speed to metres/s either with
        ``metres_per_pixel`` or by assuming the mean box width equals the mean
        real-world width of the two classes (``real_widths_m``).  Perspective,
        camera motion and tracker jitter make this good for an order of
        magnitude at best; it only feeds triage as a soft signal.
        """
        cfg = self.cfg
        if cfg.metres_per_pixel is not None:
            mps = pre.closing_px * cfg.metres_per_pixel
        else:
            widths = cfg.real_widths_m
            mps = pre.closing_norm * (widths[cls_a] + widths[cls_b]) / 2.0
        return round(min(max(mps * 3.6, 0.0), 300.0), 1)

    # ---- fallen rider ----------------------------------------------------- #
    def _fallen_riders(self, live: list[_Track], t: float) -> list[Optional[DetectedEvent]]:
        cfg = self.cfg
        out: list[Optional[DetectedEvent]] = []
        for bike in (tr for tr in live if tr.cls in TWO_WHEELERS):
            persons = self._riders_of.get(bike.id, [])
            st = self._riders.setdefault(bike.id, _FlipState())
            if persons:
                box = _union([bike.box] + [p.box for p in persons])
                st.step(t, _h(box) / _w(box), cfg.upright_aspect, cfg.wide_aspect,
                        cfg.flip_window_s, rider_associated=True)
            if st.flip_t is None:
                continue
            involved = [bike] + persons
            out.append(self._check_hold(st, t, involved, involved, cfg.wide_aspect,
                                        "rider_associated" if st.rider_associated else None,
                                        bike.cls))
        return out

    def _fallen_persons(self, live: list[_Track], t: float) -> list[Optional[DetectedEvent]]:
        cfg = self.cfg
        out: list[Optional[DetectedEvent]] = []
        bikes = [tr for tr in live if tr.cls in TWO_WHEELERS]
        wide_max = 1.0 / cfg.person_wide_ratio
        for p in (tr for tr in live if tr.cls == "person"):
            st = self._persons.setdefault(p.id, _FlipState())
            st.step(t, _h(p.box) / _w(p.box), cfg.person_upright_aspect, wide_max,
                    cfg.flip_window_s, rider_associated=False)
            if st.flip_t is None or not bikes:
                continue
            near = min(bikes, key=lambda b: _gap(p.box, b.box))
            if _gap(p.box, near.box) > cfg.person_near_frac * _w(near.box):
                continue
            out.append(self._check_hold(st, t, [p], [p, near], wide_max, None, near.cls))
        return out

    def _check_hold(self, st: _FlipState, t: float, still_tracks: list[_Track],
                    involved: list[_Track], wide_max: float, extra: Optional[str],
                    bike_cls: str) -> Optional[DetectedEvent]:
        """Fire once the flipped subject has stayed still for ``hold_s``."""
        cfg = self.cfg
        still = self._is_still(still_tracks, t)
        if still is False:
            st.still_since = None
        elif still and st.still_since is None:
            st.still_since = t
        if st.fired or st.still_since is None or t - st.still_since < cfg.hold_s:
            return None
        st.fired = True
        ids = tuple(tr.id for tr in involved)
        met = set()
        if extra:
            met.add(extra)
        if st.min_aspect <= cfg.deep_flip_factor * wide_max:
            met.add("deep_flip")
        if any(t - self._collided.get(i, _NEVER) <= cfg.collision_context_s for i in ids):
            met.add("collision_context")
        return self._emit("fallen_rider", t, FALLEN_RIDER_CONFIDENCE, met, ids, (bike_cls,),
                          rider_down=True, still_since=st.still_since)

    # ---- sudden stop ------------------------------------------------------ #
    def _sudden_stops(self, live: list[_Track], t: float) -> list[Optional[DetectedEvent]]:
        cfg = self.cfg
        out: list[Optional[DetectedEvent]] = []
        quiet = cfg.stop_window_s + 0.5
        for tr in (tr for tr in live if tr.cls in VEHICLES):
            if t - self._last_touch.get(tr.id, _NEVER) <= quiet:
                continue
            before = tr.speed(t - cfg.stop_window_s, cfg.velocity_window_s)
            now = tr.speed(t, cfg.velocity_window_s)
            if before is None or now is None or before < cfg.stop_pre_speed:
                continue
            if now > (1.0 - cfg.stop_drop) * before:
                continue
            met = set()
            if before >= 2 * cfg.stop_pre_speed:
                met.add("very_fast_before")
            if now <= cfg.stationary_speed:
                met.add("full_stop")
            out.append(self._emit("sudden_stop", t, SUDDEN_STOP_CONFIDENCE, met,
                                  (tr.id,), (tr.cls,),
                                  still_since=t if now <= cfg.stationary_speed else None))
        return out

    # ---- follow-up on fired events ---------------------------------------- #
    def _update_records(self, live: list[_Track], t: float) -> None:
        present = {tr.id: tr for tr in live}
        for rec in self._records.values():
            tracks = [present[i] for i in rec.event.track_ids if i in present]
            if not tracks:
                continue  # nothing visible: keep the last known state
            still = self._is_still(tracks, t)
            if still is False:
                rec.still_since = None
            elif still and rec.still_since is None:
                rec.still_since = t
            if not rec.overturned and any(self._overturned(tr, t) for tr in tracks):
                rec.overturned = True

    def _overturned(self, tr: _Track, t: float) -> bool:
        if tr.cls not in ENCLOSED_VEHICLES:
            return False
        aspects = tr.recent_aspects(t, self.cfg.flip_window_s)
        now = aspects[-1]
        return now <= self.cfg.overturn_wide_aspect and max(aspects) / now >= self.cfg.overturn_ratio
