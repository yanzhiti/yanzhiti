import { describe, expect, test } from "bun:test";

import { predictHealthLevel } from "./health-level-detector";

describe("predictHealthLevel", () => {
  test("全高 → healthy", () => {
    const r = predictHealthLevel(80, 80, 80, 80);
    expect(r.level).toBe("healthy");
  });

  test("全满 → healthy", () => {
    const r = predictHealthLevel(100, 100, 100, 100);
    expect(r.level).toBe("healthy");
  });

  test("全65 → healthy", () => {
    const r = predictHealthLevel(65, 65, 65, 65);
    expect(r.level).toBe("healthy");
  });

  test("全40 → stagnant", () => {
    const r = predictHealthLevel(40, 40, 40, 40);
    expect(r.level).toBe("stagnant");
  });

  test("全零 → critical", () => {
    const r = predictHealthLevel(0, 0, 0, 0);
    expect(r.level).toBe("critical");
  });

  test("单一极低 → critical", () => {
    const r = predictHealthLevel(10, 90, 90, 90);
    expect(r.level).toBe("critical");
  });

  test("单一低+3高 → degraded", () => {
    const r = predictHealthLevel(80, 80, 80, 44);
    expect(r.level).toBe("degraded");
  });

  test("单一中 → degraded", () => {
    const r = predictHealthLevel(80, 80, 80, 59);
    expect(r.level).toBe("degraded");
  });

  test("接近healthy → healthy", () => {
    const r = predictHealthLevel(80, 80, 80, 69);
    expect(r.level).toBe("healthy");
  });

  test("返回 probs 和 score", () => {
    const r = predictHealthLevel(50, 60, 70, 80);
    expect(r.probs).toHaveLength(4);
    expect(r.probs.reduce((a, b) => a + b, 0)).toBeCloseTo(1, 5);
    expect(r.score).toBeGreaterThanOrEqual(0);
    expect(r.score).toBeLessThanOrEqual(100);
  });
});
