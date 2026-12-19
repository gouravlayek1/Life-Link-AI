#!/usr/bin/env python3
"""Generate toy-road demo videos (640x360, 30 fps) for the colour-blob backend.

Scenarios: collision, fallen_rider, normal.  Colour convention (see
lifelink_detector/backends.py): red car, orange auto-rickshaw, yellow rider,
green motorcycle, blue truck, magenta bus.

    python tools/make_demo_video.py collision
    python tools/make_demo_video.py --all --out demo
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

W, H, FPS = 640, 360, 30
RED, ORANGE, YELLOW = (0, 0, 230), (0, 140, 255), (0, 230, 230)
GREEN, BLUE, MAGENTA = (0, 190, 0), (230, 40, 0), (200, 0, 200)

Rect = tuple[float, float, float, float, tuple[int, int, int]]  # cx, cy, w, h, colour


def background() -> np.ndarray:
    img = np.full((H, W, 3), (160, 185, 170), np.uint8)       # verge (low saturation)
    cv2.rectangle(img, (0, 120), (W, 260), (105, 105, 105), -1)  # road
    cv2.rectangle(img, (300, 0), (370, H), (105, 105, 105), -1)  # side road
    cv2.rectangle(img, (0, 120), (W, 124), (235, 235, 235), -1)
    cv2.rectangle(img, (0, 256), (W, 260), (235, 235, 235), -1)
    for x in range(0, W, 40):
        cv2.line(img, (x, 190), (x + 20, 190), (235, 235, 235), 2)
    return img


def render(rects: list[Rect]) -> np.ndarray:
    img = background()
    for cx, cy, w, h, colour in rects:
        cv2.rectangle(img, (round(cx - w / 2), round(cy - h / 2)),
                      (round(cx + w / 2) - 1, round(cy + h / 2) - 1), colour, -1)
    return img


def lerp(a: float, b: float, f: float) -> float:
    return a + (b - a) * min(max(f, 0.0), 1.0)


# --------------------------------------------------------------------------- #
# Scenarios: t -> list of rectangles.  Stateless, so every scene is a pure
# function of time (deterministic).
# --------------------------------------------------------------------------- #
def collision(t: float) -> list[Rect]:
    """Red car (right) and blue truck (down) meet at the junction and stop dead."""
    t_c = 2.0
    stop = min(t, t_c + 0.12)  # stops within ~4 frames of contact
    car_x = -150 + 220 * stop
    truck_y = 174 - 130 * (t_c - stop)
    return [(car_x, 218, 56, 28, RED), (335, truck_y, 34, 60, BLUE)]


def fallen_rider(t: float) -> list[Rect]:
    """Motorcycle + rider at 160 px/s tips over at t=3 and slides to a halt."""
    t_f = 3.0
    s = min(max((t - t_f) / 0.5, 0.0), 1.0)            # tipping progress
    slide = min(max(t - t_f, 0.0), 1.0)                  # friction stop over 1 s
    dist = 160 * (slide - slide ** 2 / 2) if t > t_f else 0.0
    x = -40 + 160 * min(t, t_f) + dist
    bike_h, bike_w = lerp(18, 10, s), 36
    bike = (x, 232 - bike_h / 2, bike_w, bike_h, GREEN)
    rw, rh = lerp(16, 30, s), lerp(28, 10, s)
    rider_x = x + lerp(0, 34, s)
    rider = (rider_x, 232 - rh / 2 - lerp(bike_h - 4, 0, s), rw, rh, YELLOW)
    return [bike, rider]


def normal(t: float) -> list[Rect]:
    """Fast overtake with overlapping boxes, lane-splitting bike, stop-and-go queue."""
    rects: list[Rect] = [(60 + 60 * t, 218, 80, 44, BLUE)]           # truck, lower lane
    if t >= 1.0:
        rects.append((-60 + 200 * (t - 1.0), 194, 56, 28, RED))      # overtaking car
    # queue in the upper lane: slow, stops 5-8 s, moves again
    d = _queue_distance(t)
    for x0, w, colour in ((560, 40, ORANGE), (450, 90, MAGENTA), (340, 40, ORANGE)):
        rects.append((x0 - d, 152, w, 28 if w == 40 else 32, colour))
    if t >= 5.5:                                                    # lane-splitting bike
        bx = 680 - 120 * (t - 5.5)
        rects.append((bx, 182, 36, 18, GREEN))
        rects.append((bx, 182 - 18, 16, 28, YELLOW))
    return rects


def _queue_distance(t: float) -> float:
    """Distance travelled: 30 px/s, ease to rest by 5 s, rest until 8 s, ease back up."""
    def v(tt: float) -> float:
        if tt < 4:
            return 30.0
        if tt < 5:
            return 30.0 * (5 - tt)
        if tt < 8:
            return 0.0
        return 30.0 * min(tt - 8, 1.0)
    steps = max(int(t / 0.01), 1)
    dt = t / steps
    return sum(v((i + 0.5) * dt) * dt for i in range(steps)) if t > 0 else 0.0


SCENARIOS: dict[str, tuple[Callable[[float], list[Rect]], float]] = {
    "collision": (collision, 8.0),
    "fallen_rider": (fallen_rider, 13.0),
    "normal": (normal, 14.0),
}


def _open_writer(path: Path) -> tuple[cv2.VideoWriter, Path]:
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    if writer.isOpened():
        return writer, path
    writer.release()
    path = path.with_suffix(".avi")
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), FPS, (W, H))
    if not writer.isOpened():
        raise RuntimeError("neither mp4v nor MJPG video writing is available in this OpenCV build")
    return writer, path


def make_video(name: str, out_dir: Path) -> Path:
    scene, duration = SCENARIOS[name]
    out_dir.mkdir(parents=True, exist_ok=True)
    writer, path = _open_writer(out_dir / f"{name}.mp4")
    frames = int(duration * FPS)
    for i in range(frames):
        writer.write(render(scene(i / FPS)))
    writer.release()
    cap = cv2.VideoCapture(str(path))
    ok = cap.isOpened() and int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) >= frames - 1
    cap.release()
    if not ok:
        raise RuntimeError(f"{path} was written but does not read back correctly")
    return path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("scenario", nargs="?", choices=sorted(SCENARIOS))
    p.add_argument("--all", action="store_true", help="generate every scenario")
    p.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "demo"))
    args = p.parse_args(argv)
    if not args.all and not args.scenario:
        p.error("give a scenario or --all")
    for name in sorted(SCENARIOS) if args.all else [args.scenario]:
        print(make_video(name, Path(args.out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
