import { describe, expect, it } from "bun:test";
import { detectTokenCalibrationMaxSamples } from "./token-calibration-samples-detector";

describe("detectTokenCalibrationMaxSamples", () => {
  it("少量模型（≤2）返回 20", () => {
    expect(detectTokenCalibrationMaxSamples(1)).toBe(20);
    expect(detectTokenCalibrationMaxSamples(2)).toBe(20);
  });

  it("中等数量（3-5）返回 25", () => {
    expect(detectTokenCalibrationMaxSamples(3)).toBe(25);
    expect(detectTokenCalibrationMaxSamples(4)).toBe(25);
    expect(detectTokenCalibrationMaxSamples(5)).toBe(25);
  });

  it("很多模型（≥6）返回 30", () => {
    expect(detectTokenCalibrationMaxSamples(6)).toBe(30);
    expect(detectTokenCalibrationMaxSamples(10)).toBe(30);
  });

  it("永不低于默认 20", () => {
    for (const n of [1, 3, 6, 10]) {
      expect(detectTokenCalibrationMaxSamples(n)).toBeGreaterThanOrEqual(20);
    }
  });
});
