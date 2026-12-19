"""Hand-built synthetic tracks for rule-engine tests (no video involved)."""
from dataclasses import dataclass

from lifelink_detector.types import Observation

FPS = 30


@dataclass
class Actor:
    track_id: int
    cls: str
    size: tuple[float, float]        # w, h
    keys: list[tuple[float, float, float]]  # (t, cx, cy) keyframes, linear between
    size_keys: list[tuple[float, float, float]] | None = None  # (t, w, h)

    def at(self, t):
        if t < self.keys[0][0] or t > self.keys[-1][0]:
            return None
        cx, cy = _interp(self.keys, t)
        w, h = _interp(self.size_keys, t) if self.size_keys else self.size
        return Observation(self.track_id, self.cls, (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2), t)


def _interp(keys, t):
    for (t0, *a), (t1, *b) in zip(keys, keys[1:]):
        if t0 <= t <= t1:
            f = (t - t0) / (t1 - t0) if t1 > t0 else 1.0
            return tuple(x + (y - x) * f for x, y in zip(a, b))
    return tuple(keys[-1][1:])


def run(engine, actors, duration, fps=FPS):
    events = []
    for i in range(int(duration * fps) + 1):
        t = i / fps
        events += engine.update(t, [o for a in actors if (o := a.at(t))])
    return events


def car(i, keys, cls="car", size=(56, 28)):
    return Actor(i, cls, size, keys)


def rider_scene(fall_t=2.0, still_until=10.0, bike_id=1, person_id=2):
    """Bike + upright rider at 150 px/s that tips at fall_t and stops by fall_t+0.8."""
    x_f = 150 * fall_t
    x_s = x_f + 60
    bike = Actor(bike_id, "motorcycle", (36, 18),
                 [(0, 0, 223), (fall_t, x_f, 223), (fall_t + 0.8, x_s, 227), (still_until, x_s, 227)],
                 size_keys=[(0, 36, 18), (fall_t, 36, 18), (fall_t + 0.5, 36, 10), (still_until, 36, 10)])
    person = Actor(person_id, "person", (16, 28),
                 [(0, 0, 204), (fall_t, x_f, 204), (fall_t + 0.8, x_s + 34, 227), (still_until, x_s + 34, 227)],
                 size_keys=[(0, 16, 28), (fall_t, 16, 28), (fall_t + 0.5, 30, 10), (still_until, 30, 10)])
    return [bike, person]
