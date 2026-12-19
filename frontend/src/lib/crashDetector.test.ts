import { describe, expect, it } from "vitest";
import { CrashDetector, magnitudeG } from "./crashDetector";

describe("magnitudeG", () => {
  it("is ~1 g at rest", () => {
    expect(magnitudeG(0, 0, 9.80665)).toBeCloseTo(1, 5);
  });
  it("combines axes", () => {
    expect(magnitudeG(3 * 9.80665, 4 * 9.80665, 0)).toBeCloseTo(5, 5);
  });
});

describe("CrashDetector", () => {
  it("ignores everyday motion", () => {
    const d = new CrashDetector();
    d.pushSpeed(0, 40);
    expect(d.pushAcceleration(100, 1.1)).toBeNull();
    expect(d.pushAcceleration(200, 2.8)).toBeNull();
  });

  it("fires on a hard impact while moving at vehicle speed", () => {
    const d = new CrashDetector();
    d.pushSpeed(1000, 48);
    const e = d.pushAcceleration(2000, 6.2);
    expect(e).toEqual({ t: 2000, peakG: 6.2, speedKmh: 48, reason: "impact_at_speed" });
  });

  it("does not fire for a phone dropped while walking", () => {
    const d = new CrashDetector();
    d.pushSpeed(1000, 4);
    expect(d.pushAcceleration(2000, 7.5)).toBeNull();
  });

  it("needs a much bigger spike when speed is unknown", () => {
    const d = new CrashDetector();
    expect(d.pushAcceleration(1000, 6.0)).toBeNull();
    expect(d.pushAcceleration(2000, 11.0)?.reason).toBe("severe_impact");
  });

  it("forgets stale speed readings", () => {
    const d = new CrashDetector();
    d.pushSpeed(0, 60);
    expect(d.pushAcceleration(40_000, 6.0)).toBeNull();
  });

  it("remembers the speed from just before the impact even if the car already stopped", () => {
    const d = new CrashDetector();
    d.pushSpeed(1000, 55);
    d.pushSpeed(2000, 0);
    expect(d.pushAcceleration(2100, 6.0)?.speedKmh).toBe(55);
  });

  it("fires once, then stays quiet during the cooldown", () => {
    const d = new CrashDetector();
    d.pushSpeed(0, 50);
    expect(d.pushAcceleration(1000, 7)).not.toBeNull();
    expect(d.pushAcceleration(1100, 8)).toBeNull();
    expect(d.pushAcceleration(70_000, 7)).toBeNull(); // speed reading is stale by now
    d.pushSpeed(70_000, 50);
    expect(d.pushAcceleration(70_500, 7)).not.toBeNull();
  });
});
