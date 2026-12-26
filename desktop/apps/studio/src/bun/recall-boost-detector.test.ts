import { describe, expect, it } from "bun:test";
import { detectRecallBoost } from "./recall-boost-detector";

describe("detectRecallBoost", () => {
  it("少量命中（≤2）返回 1.15（强强化）", () => {
    expect(detectRecallBoost(1)).toBe(1.15);
    expect(detectRecallBoost(2)).toBe(1.15);
  });

  it("默认区间（3-8）返回 1.1", () => {
    expect(detectRecallBoost(3)).toBe(1.1);
    expect(detectRecallBoost(5)).toBe(1.1);
    expect(detectRecallBoost(8)).toBe(1.1);
  });

  it("较多命中（9-15）返回 1.08", () => {
    expect(detectRecallBoost(9)).toBe(1.08);
    expect(detectRecallBoost(12)).toBe(1.08);
    expect(detectRecallBoost(15)).toBe(1.08);
  });

  it("大量命中（>15）返回 1.05（弱强化）", () => {
    expect(detectRecallBoost(16)).toBe(1.05);
    expect(detectRecallBoost(30)).toBe(1.05);
    expect(detectRecallBoost(50)).toBe(1.05);
  });

  it("始终大于 1（永远强化，永不削弱）", () => {
    for (const n of [1, 2, 5, 10, 20, 50, 100]) {
      expect(detectRecallBoost(n)).toBeGreaterThan(1);
    }
  });
});
