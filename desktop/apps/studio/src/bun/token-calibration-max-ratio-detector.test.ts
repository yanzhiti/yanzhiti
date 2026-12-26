import { describe, it, expect } from "bun:test";
import { detectTokenCalibrationMaxRatio } from "./token-calibration-max-ratio-detector";

describe("detectTokenCalibrationMaxRatio", () => {
  it("returns 4 for few models", () => {
    expect(detectTokenCalibrationMaxRatio(0)).toBe(4);
    expect(detectTokenCalibrationMaxRatio(1)).toBe(4);
    expect(detectTokenCalibrationMaxRatio(2)).toBe(4);
  });

  it("returns 5 when modelCount >= 3", () => {
    expect(detectTokenCalibrationMaxRatio(3)).toBe(5);
    expect(detectTokenCalibrationMaxRatio(5)).toBe(5);
    expect(detectTokenCalibrationMaxRatio(7)).toBe(5);
  });

  it("returns 6 when modelCount >= 8", () => {
    expect(detectTokenCalibrationMaxRatio(8)).toBe(6);
    expect(detectTokenCalibrationMaxRatio(10)).toBe(6);
    expect(detectTokenCalibrationMaxRatio(14)).toBe(6);
  });

  it("returns 8 hard cap when modelCount >= 15", () => {
    expect(detectTokenCalibrationMaxRatio(15)).toBe(8);
    expect(detectTokenCalibrationMaxRatio(30)).toBe(8);
    expect(detectTokenCalibrationMaxRatio(100)).toBe(8);
  });

  it("is monotonically non-decreasing", () => {
    let prev = 0;
    for (let i = 0; i <= 30; i++) {
      const v = detectTokenCalibrationMaxRatio(i);
      expect(v).toBeGreaterThanOrEqual(prev);
      prev = v;
    }
  });

  it("never goes below default 4", () => {
    for (let i = 0; i <= 100; i++) {
      expect(detectTokenCalibrationMaxRatio(i)).toBeGreaterThanOrEqual(4);
    }
  });
});
