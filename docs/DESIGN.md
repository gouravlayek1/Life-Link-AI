# Design notes

## Principles

1. **A person decides.** Nothing is dispatched until a dispatcher approves. The one automatic mode (`Auto-approve (demo)`) is off by default, is labelled as simulation, and records `autopilot (simulation)` as the actor in the audit log.
2. **Explainable beats clever.** Every severity point traces to a named factor shown in the UI. Every planner choice says why a closer unit was not used. A dispatcher who can see the reasoning can disagree with it.
3. **Prefer the safer error.** When evidence is thin the score errs toward more urgency, and low-confidence reports are flagged for verification rather than silently trusted.
4. **Do not let the phone be a single point of failure.** After a crash the phone may be destroyed. The cancel window runs on the *server*, so an unanswered alert still escalates.

## Severity scoring (`backend/app/triage.py`)

An additive points model over: unprotected road users, impact energy (speed or peak g, whichever is larger, plus a small share of the other so the two are not double counted), person down, time motionless, rollover, fire or smoke, airbag, number of vehicles and people, heavy vehicles, highway, night. The total is capped at 100 and mapped to Critical ≥ 70, High ≥ 45, Moderate ≥ 25, otherwise Low.

It also recommends: ALS or BLS crew, minimum hospital trauma tier, burn care, fire and rescue, an extra unit. When it is not told who is involved but the impact is hard, it adds an explicit "who is involved is unknown" premium. Detector confidence does **not** change the score; it only sets a "verify" flag, so a doubtful report is never quietly down-ranked.

The weights are judgement, not data. They are meant to be replaced by values calibrated against outcome data, and the tests pin behaviour (monotonic in speed, capped, explained) rather than exact numbers.

## Prioritisation (`backend/app/dispatch.py`)

Given the incidents awaiting review and the free units, the planner solves an **assignment problem**: choose the matching that minimises

```
Σ  weight(incident) × ETA(unit, incident)  +  capability and over-resourcing penalties
```

with the Hungarian algorithm (`scipy.optimize.linear_sum_assignment`). Each incident also has an "unassigned" option costing `weight × 60 min`, which is how the planner decides who waits when units run out.

- **Weight** grows with the square of the severity score (1 to about 12) and rises 4 % for every minute an incident has waited, so a low-priority incident cannot starve forever. It is scaled slightly down for low-confidence reports.
- **Capability:** sending BLS where ALS is recommended costs `weight × 10 min`, and sending ALS to a case that needs only BLS costs a small fixed amount, so advanced crews are kept for those who need them.
- **Hospitals** are chosen after units, in priority order, with beds promised along the way. The hospital score is drive time plus penalties for a trauma-tier shortfall, missing burn care, diversion, and no or one remaining bed. Five patients are not all sent to a hospital with one free bed.
- **Baseline:** the plan is compared to oldest-incident-first, nearest-unit-each. The comparison uses the planner's own cost function, so it shows the optimiser doing its job, not a proven real-world benefit. The tests assert the optimised cost is never higher than the baseline.

Known simplifications: one unit per incident (an extra unit is advised in text, not planned), no unit that is already en route is ever re-routed, straight-line travel times, and the plan is recomputed from scratch each time with no memory of previous recommendations.

## Incident lifecycle

```
pending_confirmation ─(user cancels)────────────► cancelled
        │ (window ends / user asks for help / second report)
        ▼
awaiting_review ─(operator: false alarm)────────► cancelled
        │ (operator approves)
        ▼
dispatched ─► on_scene ─► transporting ─► at_hospital ─► closed
   │
   └─(operator stands down)──────────────────────► cancelled
```

A reporter pressing "I'm OK" **after** a unit has been dispatched is recorded as information, but does not stand the unit down. An operator must verify first. A second report within 150 m and 10 minutes is merged into the first, which corroborates and can raise the severity, instead of creating a duplicate that would compete for the same ambulance.

## Detector (`detector/`)

Detection is split so the part that matters is testable without a GPU. The rule engine takes `(time, tracked boxes)` and returns events. Speeds are measured in box widths per second, so a camera's zoom does not matter. A collision needs a fast approach, contact, **and** a sharp deceleration afterwards, so overtaking and queues do not fire it. The YOLO backend is a thin adapter around the `ultralytics` tracker and was not run in the build environment, since it needs model weights that were not available there.

## Phone crash heuristic (`frontend/src/lib/crashDetector.ts`)

A spike alone is not a crash (dropped phones are common). It needs a large impact *and* recent GPS speed at vehicle level, or a much larger spike if speed is unknown. Always followed by the 20-second "are you OK" window.

## Path to a real deployment

1. **Data and validation.** Collect labelled crashes and outcomes, tune weights and thresholds, report false-alarm and miss rates, and have clinicians review the severity factors.
2. **Authorisation.** Agree with the local emergency-service authority how alerts may be passed on. Replace the simulated dispatch with their approved interface; keep the human approval step.
3. **Security and privacy.** Add authentication and roles, TLS, encryption at rest, retention limits for locations and frames, and consent for contact messaging.
4. **Infrastructure.** Persistent storage, real routing with live traffic, real fleet and hospital capacity feeds, monitoring, and a tested fallback for when this system is down.
