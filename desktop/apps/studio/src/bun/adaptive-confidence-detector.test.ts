import { test, expect, describe } from "bun:test";
import { estimateConfidenceML } from "./adaptive-confidence-detector";

describe("adaptive-confidence-detector", () => {
  test("高成功率+低失败密度→local", () => {
    const result = estimateConfidenceML(0.9, 0.9, 0.05, 50);
    expect(result.shouldUseLocal).toBe(true);
    expect(result.score).toBeGreaterThan(0.8);
  });

  test("低成功率+高失败密度→fallback", () => {
    const result = estimateConfidenceML(0.2, 0.2, 0.8, 30);
    expect(result.shouldUseLocal).toBe(false);
    expect(result.fallbackProbability).toBeGreaterThan(0.5);
  });

  test("完美表现→local", () => {
    const result = estimateConfidenceML(0.95, 0.95, 0.0, 100);
    expect(result.shouldUseLocal).toBe(true);
    expect(result.score).toBeGreaterThan(0.9);
  });

  test("极差表现→fallback", () => {
    const result = estimateConfidenceML(0.1, 0.1, 0.9, 50);
    expect(result.shouldUseLocal).toBe(false);
  });

  test("样本不足→中性", () => {
    const result = estimateConfidenceML(0.5, 0.5, 0.0, 3);
    expect(result.shouldUseLocal).toBe(true);
    expect(result.score).toBeGreaterThan(0.4);
    expect(result.score).toBeLessThan(0.6);
  });

  test("高成功率但高失败密度→交互", () => {
    const result = estimateConfidenceML(0.8, 0.8, 0.8, 50);
    expect(result.shouldUseLocal).toBe(true);
  });

  test("score + fallbackProbability = 1", () => {
    for (const [ts, ur, fd, n] of [
      [0.5, 0.5, 0.3, 20],
      [0.9, 0.1, 0.5, 50],
      [0.3, 0.9, 0.1, 10],
    ] as const) {
      const result = estimateConfidenceML(ts, ur, fd, n);
      expect(result.score + result.fallbackProbability).toBeCloseTo(1.0, 5);
    }
  });

  test("概率值在 [0,1] 范围内", () => {
    for (let ts = 0; ts <= 1; ts += 0.2) {
      for (let fd = 0; fd <= 1; fd += 0.2) {
        const result = estimateConfidenceML(ts, ts, fd, 30);
        expect(result.score).toBeGreaterThanOrEqual(0);
        expect(result.score).toBeLessThanOrEqual(1);
      }
    }
  });
});
