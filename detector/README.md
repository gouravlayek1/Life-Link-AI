# lifelink_detector

Turns dashcam video into incident reports for the LIFE-LINK AI backend.
It is **decision support for a prototype**: it raises a flag for a human
operator; it does not dispatch anything and has **not been validated on real
crashes**.

```
video -> backend (tracks) -> AccidentRuleEngine (events) -> snapshot -> POST /api/incidents
```

* `rules.py` – pure-Python rule engine (no cv2/numpy), unit-tested on hand-built tracks.
* `backends.py` – `YoloTracker` (ultralytics + ByteTrack) and `BlobTracker` (demo only).
* `pipeline.py`, `client.py`, `gps.py`, `cli.py` – thin glue.

## Run

```bash
cd detector
python tools/make_demo_video.py --all                 # writes demo/{collision,fallen_rider,normal}.mp4
python -m lifelink_detector --source demo/collision.mp4 --lat 17.385 --lon 78.4867 --dry-run -v
python -m lifelink_detector --source demo/fallen_rider.mp4 --api http://localhost:8000 \
       --lat 17.385 --lon 78.4867                      # POSTs to a running backend
python -m pytest                                       # or: python3 -I -m pytest
```

Real footage (needs `pip install ultralytics`): `--backend yolo --weights yolov8n.pt`.
Sources can be files, stream URLs or a camera index (`--source 0`). Other options:
`--gps-csv t,lat,lon`, `--confirm-seconds 4`, `--cooldown 30`, `--realtime`, `--show`,
`--metres-per-pixel`, `--device-id`.

After the first escalating event the pipeline waits `--confirm-seconds` of video time
(merging any further escalating events), then posts **one** incident whose
`motionless_seconds` reflects how long the involved tracks have stayed still. Posting
failures are retried 3 times with backoff; 4xx responses are not retried.

## Rules (all thresholds in `RuleConfig`)

Speeds are in box widths per second so they do not depend on camera zoom.

| Event | Fires when | Escalates |
|---|---|---|
| `collision` | boxes touch after a closing speed > 1.5 widths/s, and within 0.4–1.2 s one track loses > 60 % of its speed or stops | yes |
| `fallen_rider` | two-wheeler + nearby person flips from aspect (h/w) ≥ 1.0 to < 0.8 within 1.5 s, then stays still ≥ 2 s; or a lone person box flips upright → wide next to a two-wheeler and stays still | yes |
| `sudden_stop` | a vehicle at ≥ 2 widths/s loses > 80 % of its speed within 1 s without touching anything | no |

Overlap alone (overtaking, queues) never fires. Per `(kind, track)` cooldown (default 30 s);
tracks unseen for 1.5 s are dropped.

**Confidence** = `min(1, base + Σ weights of criteria met)`; tables are in `rules.py`
(collision: 0.45 + 0.15 strong approach + 0.15 both decelerated + 0.25 stopped after;
fallen rider: 0.45 + 0.15 rider associated + 0.15 deep flip + 0.25 recent collision;
sudden stop: 0.20 + 0.10 + 0.15). It is a count of rule criteria, **not a calibrated probability**.

**Estimates.** `impact_speed_kmh` = pre-contact closing speed × assumed real width (person 0.5 m,
motorcycle 0.8, car 1.8, truck/bus 2.5 …) – rough, order-of-magnitude. Set `--metres-per-pixel`
if you can calibrate. `motionless_seconds` keeps updating: use `engine.motionless_seconds(id)`
or `engine.refresh(event)`. `vehicle_overturned` is a crude aspect-flip heuristic.

## Backends

* **`BlobTracker`** finds saturated coloured rectangles (red car, orange auto-rickshaw,
  yellow rider, green motorcycle, blue truck, magenta bus, cyan bicycle). It exists only so the
  synthetic videos run end to end without weights. It is a demo backend, **not** an accident or
  vehicle detector.
* **`YoloTracker`** follows the documented `model.track(persist=True, tracker="bytetrack.yaml")`
  API and maps classes by name (so custom weights with `auto_rickshaw` work). **Not run here:**
  ultralytics is not installed in CI/sandbox; only its result-parsing is tested, with a stub.

## Limitations

* Rule thresholds were tuned on the toy videos and hand-built tracks only. Expect to retune on real data.
* No ego-motion compensation: with a moving dashcam all speeds are relative to the camera, and
  perspective (vehicles ahead shrinking/growing) distorts closing speed and aspect ratios.
  Slam-braking by the *camera* vehicle looks like everything else accelerating.
* Quality depends on the detector/tracker: ID switches, occlusion, missed detections and box jitter
  (which affects the stillness thresholds) all matter. Rear-view vs side-view changes box aspect.
* Aspect-flip fall detection assumes a roughly side-on view; a lone person lying down who was
  never seen upright is not detected.
* Hard braking that causes a touch-and-slow (e.g. nose-to-tail at low closing speed) can be missed
  by design; a vehicle braking hard right after an overlap can be a false positive.
* Night, rain, flames/smoke, airbag, occupants are not detected.

## Calibrating / fine-tuning

1. Record clips (crashes, near-misses, ordinary traffic). Run with `-v` to see every event and its time.
2. Label which events are right; compute precision/recall *per kind* before changing anything.
3. Tune `RuleConfig` (`closing_speed`, `decel_drop`, `stationary_speed`, `hold_s`, aspect thresholds)
   on one set and check on another. Raise `stationary_speed` if your tracker's boxes jitter.
4. Fine-tune detector weights on local classes (auto-rickshaw, two-wheeler with pillion, pedestrians)
   with ultralytics (`yolo train data=... model=yolov8n.pt`), keep the class name `auto_rickshaw`,
   and pass the result via `--weights`.
5. Calibrate `--metres-per-pixel` per camera mount if speeds matter.
