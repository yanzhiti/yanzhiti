import { describe, expect, it } from "bun:test";
import {
  DEFAULT_FRESHNESS_HALF_LIFE_DAYS,
  DEFAULT_FAILURE_RATE_ALERT,
  getSkillEvolutionParams,
} from "./skill-evolution-params-detector";

describe("skill-evolution-params-detector", () => {
  it("默认值与原常量一致（向后兼容）", () => {
    expect(DEFAULT_FRESHNESS_HALF_LIFE_DAYS).toBe(90);
    expect(DEFAULT_FAILURE_RATE_ALERT).toBe(0.34);
  });

  it("中等技能库 + 中等使用 → 默认参数", () => {
    const p = getSkillEvolutionParams(10, 5, 0.7);
    expect(p.freshnessHalfLifeDays).toBe(DEFAULT_FRESHNESS_HALF_LIFE_DAYS);
    expect(p.failureRateAlert).toBe(DEFAULT_FAILURE_RATE_ALERT);
  });

  it("技能多 + 使用频繁 → 短半衰期", () => {
    const p = getSkillEvolutionParams(30, 15, 0.7);
    expect(p.freshnessHalfLifeDays).toBe(45);
  });

  it("技能少 → 长半衰期", () => {
    const p = getSkillEvolutionParams(3, 5, 0.7);
    expect(p.freshnessHalfLifeDays).toBe(120);
  });

  it("平均使用次数高 → 半衰期不超过60", () => {
    const p = getSkillEvolutionParams(10, 20, 0.7);
    expect(p.freshnessHalfLifeDays).toBeLessThanOrEqual(60);
  });

  it("平均成功率低 → 长半衰期 + 低告警阈值", () => {
    const p = getSkillEvolutionParams(10, 5, 0.3);
    expect(p.freshnessHalfLifeDays).toBe(120);
    expect(p.failureRateAlert).toBe(0.25);
  });

  it("样本多 → 高告警阈值", () => {
    const p = getSkillEvolutionParams(10, 20, 0.7);
    expect(p.failureRateAlert).toBe(0.4);
  });

  it("样本少 → 低告警阈值", () => {
    const p = getSkillEvolutionParams(10, 2, 0.7);
    expect(p.failureRateAlert).toBe(0.25);
  });

  it("平均成功率高 → 高告警阈值", () => {
    const p = getSkillEvolutionParams(10, 5, 0.9);
    expect(p.failureRateAlert).toBe(0.4);
  });

  it("技能多+使用频繁+成功率高 → 短半衰期+高告警", () => {
    const p = getSkillEvolutionParams(30, 20, 0.9);
    expect(p.freshnessHalfLifeDays).toBe(45);
    expect(p.failureRateAlert).toBe(0.4);
  });

  it("所有参数在钳位区间内", () => {
    const cases: [number, number, number][] = [
      [0, 0, 0],
      [1, 1, 0.1],
      [10, 5, 0.5],
      [50, 30, 0.9],
      [100, 100, 1.0],
    ];
    for (const [t, u, s] of cases) {
      const r = getSkillEvolutionParams(t, u, s);
      expect(r.freshnessHalfLifeDays).toBeGreaterThanOrEqual(30);
      expect(r.freshnessHalfLifeDays).toBeLessThanOrEqual(180);
      expect(r.failureRateAlert).toBeGreaterThanOrEqual(0.15);
      expect(r.failureRateAlert).toBeLessThanOrEqual(0.5);
    }
  });
});
