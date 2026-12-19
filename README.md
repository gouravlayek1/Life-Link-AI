# Life-Link AI

Accident detection and emergency-response **decision support**, built as a working prototype of the whole chain:

```
dashcam video ─┐                                     ┌─► dispatcher console (map, priority queue, plan)
               ├─► incident ─► severity ─► planner ──┤
phone sensors ─┘   (merged)    (explained)  (units +  └─► phone app (cancel window, live ETA)
                                            hospitals)
```

A camera or a phone reports a crash. The backend scores how urgent it is and shows why, then plans which ambulance should go to which incident and which hospital should receive each patient, across *all* open incidents at once. A human dispatcher approves every dispatch.

> **Dispatch is simulated.** No real ambulance, hospital, emergency number or phone is ever contacted, and "SMS" messages are only listed on screen. The severity score is an explainable rule set, not a clinically validated model. Read [Limits](#limits-read-this-before-showing-it-to-anyone) before presenting it as more than a prototype.

## Run it (2 minutes, Python only)

You need Python 3.10 or newer. The screens are already built, so Node is not required.

```bash
pip install -r backend/requirements.txt
python run.py
```

Open **http://localhost:8000** for the dispatcher console and **http://localhost:8000/m** for the phone app. Options: `--city hyderabad|kolkata|bengaluru|delhi`, `--port`, `--host 0.0.0.0` (see the phone section).

### A demo that shows what makes it different

1. In the console, choose **Five accidents, four free ambulances** and press **Start scenario**.
2. Watch the queue fill. Incidents are numbered by priority, and the **Plan** tab recommends a unit and hospital for each.
3. Notice the plan leaves the minor collision waiting. Four of eight ambulances are already busy, so the planner gives scarce units to the people who need them most. One hospital is on diversion and another has a single free bed, and the plan accounts for both.
4. Click any incident. **Why this score** lists every factor and its points. Change the ambulance or hospital and the console records your override.
5. Press **Approve all**, then watch units drive, reach the scene, take patients to hospital and free up again.

The **Plan** tab compares the plan against first-come-first-served nearest-unit dispatch using the planner's own cost measure. In the bundled scenario it is roughly 30% lower. That number comes from the model's assumptions, not from real outcomes.

### The phone-to-dispatcher loop

Open `/m` on a phone, add an emergency contact, press **Simulate a crash**. You get 20 seconds to press **I'm OK**. If you do nothing, the server escalates by itself (so it still works if the phone is destroyed in the crash), the alert reaches the dispatcher, and the phone then shows the unit's live ETA.

Real crash detection from the phone's motion sensor and GPS is built in (`frontend/src/lib/crashDetector.ts`), but browsers only expose those sensors on a secure page: `https://` or `localhost`. Over plain Wi-Fi (`--host 0.0.0.0`) the simulate button still works; for real sensors, put an HTTPS tunnel in front of port 8000.

### Detect accidents in video

```bash
cd detector
python tools/make_demo_video.py --all
python -m lifelink_detector --source demo/collision.mp4 --api http://localhost:8000 --lat 17.385 --lon 78.4867
```

The alert, with a snapshot of the frame, appears in the console. The bundled demo videos are synthetic coloured boxes and use a demo tracker. For real footage install `ultralytics` and use `--backend yolo`. See [detector/README.md](detector/README.md).

## What is in the box

| Folder | What it is |
|---|---|
| `backend/` | FastAPI service: severity scoring, hospital matching, the dispatch planner, the simulation engine, WebSocket live feed. |
| `frontend/` | React + TypeScript. Dispatcher console at `/`, phone app at `/m`. Prebuilt in `frontend/dist`. |
| `detector/` | Python package: rule engine over object tracks, YOLO and demo backends, video pipeline, API client. |
| `docs/DESIGN.md` | How scoring and planning work, design decisions, and the road to a real deployment. |
| `run.py` | One-command launcher. |

## Tests

```bash
cd backend  && pip install -r requirements-dev.txt && python -m pytest     # 36 tests
cd detector && python -m pytest                                            # 41 tests
cd frontend && npm install && npm test                                     # 13 tests
```

Backend tests cover scoring, hospital matching, the planner (including that it never costs more than the nearest-unit baseline), the full incident lifecycle, the cancel window, duplicate-report merging, snapshot validation and the audit log. Detector tests run the rules on hand-built tracks and on generated videos, and check the payload against the backend's own schema.

Developing the screens: `cd frontend && npm install && npm run dev` (port 5173, proxies to the backend on 8000).

## What is real and what is simulated

| Real | Simulated |
|---|---|
| Severity scoring, hospital matching, prioritisation and bed accounting | Ambulances, hospitals and bed counts (all invented) |
| Cancel window and auto-escalation, duplicate-report merging | Road travel times (straight line × 1.35 at 36 km/h) |
| Rule-based collision and fallen-rider detection on tracked objects | The video demo (coloured boxes, not real traffic) |
| Phone impact-plus-speed crash heuristic | Dispatch, SMS and everything that would reach a real person |
| Audit log of every approval and cancellation (`backend/data/audit.jsonl`) | Hospital diversion changes (set by scenario, not by hospitals) |

## Limits (read this before showing it to anyone)

- **Not validated.** Thresholds and weights are reasoned starting points. No real crash data was used to tune or test them, so the project makes no accuracy claims. A real deployment needs labelled data and clinician review.
- **No authentication.** Anyone who can reach the port can read incidents and approve dispatches. Run it locally or on a trusted network only.
- **Privacy.** Incidents store location, contacts and camera frames in `backend/data/`. That is real personal data if you ever point real devices at it.
- **Detection is rule-based on tracked boxes.** A moving dashcam, night footage, occlusion and unusual vehicles will all cause misses and false alarms. A hard brake right after overlapping another vehicle can look like a crash.
- **Real dispatch needs authorisation.** Connecting to actual ambulance services requires agreements, integrations and approval from the emergency-service authority. This prototype is built so that step is replaceable (see `docs/DESIGN.md`) but it does not do it.
- **Map tiles** come from OpenStreetMap and need internet access.

## Replacing the simulated parts

- **Routing:** implement `travel_minutes()` from `backend/app/geo.py` with Google Maps Distance Matrix, OSRM or Valhalla.
- **Fleet and hospitals:** replace `backend/app/data.py` with feeds from the real systems.
- **Storage:** state is in memory. Move incidents to PostgreSQL or Firebase before running anything that must survive a restart.
- **SMS:** `World._notify()` is the single place messages are queued. Send them there with a provider, after you have consent handling in place.
