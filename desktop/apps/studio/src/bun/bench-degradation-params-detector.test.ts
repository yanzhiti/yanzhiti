import { describe, expect, it } from "bun:test";
import { getBenchDegradationParams } from "./bench-degradation-params-detector";

describe("bench-degradation-params-detector", () => {
  it("极稳定(<2%)→阈值1", () => {
    const p = getBenchDegradationParams(0);
    expect(p.degradationThreshold).toBe(1);
    expect(p.maxConsecutiveDegradations).toBe(2);
  });

  it("小波动(2-5%)→默认阈值2", () => {
    const p = getBenchDegradationParams(3);
    expect(p.degradationThreshold).toBe(2);
    expect(p.maxConsecutiveDegradations).toBe(2);
  });

  it("中波动(5-10%)→阈值3", () => {
    const p = getBenchDegradationParams(7);
    expect(p.degradationThreshold).toBe(3);
    expect(p.maxConsecutiveDegradations).toBe(2);
  });

  it("大波动(>10%)→阈值4+连续3次", () => {
    const p = getBenchDegradationParams(15);
    expect(p.degradationThreshold).toBe(4);
    expect(p.maxConsecutiveDegradations).toBe(3);
  });

  it("边界: 2→阈值2", () => {
    const p = getBenchDegradationParams(2);
    expect(p.degradationThreshold).toBe(2);
  });

  it("边界: 5→阈值3", () => {
    const p = getBenchDegradationParams(5);
    expect(p.degradationThreshold).toBe(3);
  });

  it("边界: 10→阈值4", () => {
    const p = getBenchDegradationParams(10);
    expect(p.degradationThreshold).toBe(4);
  });
});
