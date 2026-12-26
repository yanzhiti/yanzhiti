import { describe, expect, it } from "bun:test";
import {
  DEFAULT_FIRE_THRESHOLD,
  DEFAULT_REFRACTORY_MS,
  getMemoryCrystallizeParams,
} from "./memory-crystallize-params-detector";

describe("memory-crystallize-params-detector", () => {
  it("默认值与原常量一致（向后兼容）", () => {
    expect(DEFAULT_FIRE_THRESHOLD).toBe(5);
    expect(DEFAULT_REFRACTORY_MS).toBe(3_600_000);
  });

  it("中等记忆库 → 默认参数", () => {
    const p = getMemoryCrystallizeParams(200, 5);
    expect(p.fireThreshold).toBe(DEFAULT_FIRE_THRESHOLD);
    expect(p.refractoryMs).toBe(DEFAULT_REFRACTORY_MS);
  });

  it("记忆多（>500）→ 高阈值 + 长不应期", () => {
    const p = getMemoryCrystallizeParams(800, 5);
    expect(p.fireThreshold).toBe(7);
    expect(p.refractoryMs).toBe(2 * 60 * 60 * 1000);
  });

  it("记忆少（<50）→ 低阈值 + 短不应期", () => {
    const p = getMemoryCrystallizeParams(30, 5);
    expect(p.fireThreshold).toBe(4);
    expect(p.refractoryMs).toBe(30 * 60 * 1000);
  });

  it("已固化多（>20）→ 提高阈值", () => {
    const p = getMemoryCrystallizeParams(200, 25);
    expect(p.fireThreshold).toBeGreaterThanOrEqual(6);
  });

  it("记忆多 + 已固化多 → 高阈值（叠加）", () => {
    const p = getMemoryCrystallizeParams(800, 25);
    expect(p.fireThreshold).toBe(7);
    expect(p.refractoryMs).toBe(2 * 60 * 60 * 1000);
  });

  it("所有参数在钳位区间内", () => {
    const cases: [number, number][] = [
      [0, 0],
      [1, 0],
      [100, 10],
      [1000, 50],
      [5000, 100],
    ];
    for (const [t, i] of cases) {
      const r = getMemoryCrystallizeParams(t, i);
      expect(r.fireThreshold).toBeGreaterThanOrEqual(3);
      expect(r.fireThreshold).toBeLessThanOrEqual(10);
      expect(r.refractoryMs).toBeGreaterThanOrEqual(15 * 60 * 1000);
      expect(r.refractoryMs).toBeLessThanOrEqual(6 * 60 * 60 * 1000);
      expect(Number.isInteger(r.fireThreshold)).toBe(true);
    }
  });
});
