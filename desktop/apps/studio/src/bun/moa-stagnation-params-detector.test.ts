import { describe, expect, it } from "bun:test";
import {
  DEFAULT_STAGNATION_EPSILON,
  DEFAULT_TRAJECTORY_WINDOW,
  DEFAULT_ADVICE_MAX_CHARS,
  getMoaStagnationParams,
} from "./moa-stagnation-params-detector";

describe("moa-stagnation-params-detector", () => {
  it("默认值与原常量一致（向后兼容）", () => {
    expect(DEFAULT_STAGNATION_EPSILON).toBe(0.01);
    expect(DEFAULT_TRAJECTORY_WINDOW).toBe(10);
    expect(DEFAULT_ADVICE_MAX_CHARS).toBe(600);
  });

  it("中等步数 + 中等预算 → 默认参数", () => {
    const p = getMoaStagnationParams(15, 1, 3);
    expect(p.stagnationEpsilon).toBe(DEFAULT_STAGNATION_EPSILON);
    expect(p.trajectoryWindow).toBe(DEFAULT_TRAJECTORY_WINDOW);
    expect(p.adviceMaxChars).toBe(DEFAULT_ADVICE_MAX_CHARS);
  });

  it("步数多（>20）→ 容差大", () => {
    const p = getMoaStagnationParams(25, 0, 3);
    expect(p.stagnationEpsilon).toBe(0.02);
  });

  it("步数少（<5）→ 容差小", () => {
    const p = getMoaStagnationParams(3, 0, 3);
    expect(p.stagnationEpsilon).toBe(0.005);
  });

  it("参考调用已用多（>2）→ 容差大", () => {
    const p = getMoaStagnationParams(15, 3, 5);
    expect(p.stagnationEpsilon).toBeGreaterThanOrEqual(0.02);
  });

  it("步数多（>30）→ 轨迹窗口大", () => {
    const p = getMoaStagnationParams(35, 0, 3);
    expect(p.trajectoryWindow).toBe(15);
  });

  it("步数少（<10）→ 轨迹窗口小", () => {
    const p = getMoaStagnationParams(5, 0, 3);
    expect(p.trajectoryWindow).toBe(5);
  });

  it("参考调用剩余少（<=1）→ 建议截断短", () => {
    const p = getMoaStagnationParams(15, 2, 3);
    expect(p.adviceMaxChars).toBe(400);
  });

  it("参考调用剩余多（>=3）→ 建议截断长", () => {
    const p = getMoaStagnationParams(15, 0, 5);
    expect(p.adviceMaxChars).toBe(800);
  });

  it("所有参数在钳位区间内", () => {
    const cases: [number, number, number][] = [
      [0, 0, 0],
      [1, 0, 1],
      [10, 1, 3],
      [50, 5, 10],
      [100, 10, 10],
    ];
    for (const [s, u, m] of cases) {
      const r = getMoaStagnationParams(s, u, m);
      expect(r.stagnationEpsilon).toBeGreaterThanOrEqual(0.001);
      expect(r.stagnationEpsilon).toBeLessThanOrEqual(0.05);
      expect(r.trajectoryWindow).toBeGreaterThanOrEqual(3);
      expect(r.trajectoryWindow).toBeLessThanOrEqual(20);
      expect(r.adviceMaxChars).toBeGreaterThanOrEqual(200);
      expect(r.adviceMaxChars).toBeLessThanOrEqual(1200);
      expect(Number.isInteger(r.trajectoryWindow)).toBe(true);
      expect(Number.isInteger(r.adviceMaxChars)).toBe(true);
    }
  });
});
