import { describe, expect, it } from "vitest";
import { clock, minutes } from "./format";

describe("clock", () => {
  it("formats minutes and seconds", () => {
    expect(clock(0)).toBe("0:00");
    expect(clock(125)).toBe("2:05");
  });
  it("adds hours when needed", () => {
    expect(clock(3725)).toBe("1:02:05");
  });
  it("never goes negative", () => {
    expect(clock(-4)).toBe("0:00");
  });
});

describe("minutes", () => {
  it("handles missing and tiny values", () => {
    expect(minutes(null)).toBe("–");
    expect(minutes(0.4)).toBe("<1 min");
    expect(minutes(12.6)).toBe("13 min");
  });
});
