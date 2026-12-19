/**
 * Crash heuristic for the phone app. Pure logic, no browser APIs, so it can be tested.
 *
 * A single acceleration spike is not a crash: phones are dropped, thrown on
 * seats and slammed in bags all day. A crash needs two things together:
 *   1. a large impact spike, and
 *   2. evidence the phone was travelling at vehicle speed just before it
 *      (GPS speed), or, with no speed available, a much larger spike.
 *
 * The thresholds are reasoned starting points and have NOT been validated on
 * real crash data. Treat any detection as "ask the user", never as a verdict.
 */

export interface DetectorConfig {
  /** Spike needed when GPS confirms vehicle speed (in g, gravity included). */
  impactG: number;
  /** Spike needed when no GPS speed is known. */
  impactGNoSpeed: number;
  /** Minimum speed in km/h in the lookback window to count as "in a vehicle". */
  minSpeedKmh: number;
  /** How far back a speed reading still counts, in ms. */
  speedWindowMs: number;
  /** Ignore further triggers for this long after one fires, in ms. */
  cooldownMs: number;
}

export const DEFAULT_CONFIG: DetectorConfig = {
  impactG: 4.5,
  impactGNoSpeed: 9,
  minSpeedKmh: 20,
  speedWindowMs: 15_000,
  cooldownMs: 60_000,
};

export interface CrashEvent {
  t: number;
  peakG: number;
  speedKmh: number | null;
  reason: "impact_at_speed" | "severe_impact";
}

const G = 9.80665;

/** Magnitude of an acceleration-including-gravity sample (m/s^2) in g. */
export function magnitudeG(ax: number, ay: number, az: number): number {
  return Math.sqrt(ax * ax + ay * ay + az * az) / G;
}

export class CrashDetector {
  private lastSpeed: { t: number; kmh: number } | null = null;
  private maxSpeed: { t: number; kmh: number } | null = null;
  private lastFire = -Infinity;

  constructor(private cfg: DetectorConfig = DEFAULT_CONFIG) {}

  /** Feed a GPS speed reading (km/h) at time t (ms). */
  pushSpeed(t: number, kmh: number): void {
    this.lastSpeed = { t, kmh };
    if (!this.maxSpeed || kmh >= this.maxSpeed.kmh || t - this.maxSpeed.t > this.cfg.speedWindowMs) {
      this.maxSpeed = { t, kmh };
    }
  }

  /** Recent top speed within the lookback window, or null if unknown or stale. */
  recentSpeed(t: number): number | null {
    const m = this.maxSpeed;
    const l = this.lastSpeed;
    const fresh = [m, l].filter((x): x is { t: number; kmh: number } => !!x && t - x.t <= this.cfg.speedWindowMs);
    return fresh.length ? Math.max(...fresh.map((x) => x.kmh)) : null;
  }

  /** Feed an acceleration sample (g, gravity included). Returns an event when a crash is suspected. */
  pushAcceleration(t: number, g: number): CrashEvent | null {
    if (t - this.lastFire < this.cfg.cooldownMs) return null;
    const speed = this.recentSpeed(t);
    const atSpeed = speed !== null && speed >= this.cfg.minSpeedKmh;

    let reason: CrashEvent["reason"] | null = null;
    if (atSpeed && g >= this.cfg.impactG) reason = "impact_at_speed";
    else if (g >= this.cfg.impactGNoSpeed && (speed === null || speed >= this.cfg.minSpeedKmh)) reason = "severe_impact";
    if (!reason) return null;

    this.lastFire = t;
    return { t, peakG: Math.round(g * 10) / 10, speedKmh: speed === null ? null : Math.round(speed), reason };
  }

  reset(): void {
    this.lastSpeed = null;
    this.maxSpeed = null;
    this.lastFire = -Infinity;
  }
}
