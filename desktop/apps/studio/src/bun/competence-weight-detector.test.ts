import { describe, expect, test } from "bun:test";
import { predictCompetenceWeights } from "./competence-weight-detector";

describe("competence-weight-detector", () => {
  test("全正常 → 接近默认权重", () => {
    const w = predictCompetenceWeights({
      toolFailRate: 0,
      userNegativeRate: 0,
      compactionLossRate: 0,
      fallbackRate: 0,
      selfHealRate: 0,
    });
    expect(w.toolSuccess).toBeCloseTo(0.25, 1);
    expect(w.userSatisfaction).toBeCloseTo(0.25, 1);
    expect(w.selfHeal).toBeCloseTo(0.15, 1);
    expect(w.compactionRobustness).toBeCloseTo(0.15, 1);
    expect(w.independence).toBeCloseTo(0.2, 1);
  });

  test("工具失败率高 → toolSuccess 权重加大", () => {
    const w = predictCompetenceWeights({
      toolFailRate: 0.5,
      userNegativeRate: 0,
      compactionLossRate: 0,
      fallbackRate: 0,
      selfHealRate: 0,
    });
    expect(w.toolSuccess).toBeGreaterThan(0.27);
    expect(w.toolSuccess).toBeGreaterThan(w.userSatisfaction);
  });

  test("用户负反馈多 → userSatisfaction 权重加大", () => {
    const w = predictCompetenceWeights({
      toolFailRate: 0,
      userNegativeRate: 0.5,
      compactionLossRate: 0,
      fallbackRate: 0,
      selfHealRate: 0,
    });
    expect(w.userSatisfaction).toBeGreaterThan(0.27);
    expect(w.userSatisfaction).toBeGreaterThan(w.toolSuccess);
  });

  test("压缩丢失多 → compactionRobustness 权重加大", () => {
    const w = predictCompetenceWeights({
      toolFailRate: 0,
      userNegativeRate: 0,
      compactionLossRate: 0.5,
      fallbackRate: 0,
      selfHealRate: 0,
    });
    expect(w.compactionRobustness).toBeGreaterThan(0.18);
  });

  test("兜底率高 → independence 权重加大", () => {
    const w = predictCompetenceWeights({
      toolFailRate: 0,
      userNegativeRate: 0,
      compactionLossRate: 0,
      fallbackRate: 0.5,
      selfHealRate: 0,
    });
    expect(w.independence).toBeGreaterThan(0.22);
  });

  test("自愈率高 → selfHeal 权重加大", () => {
    const w = predictCompetenceWeights({
      toolFailRate: 0,
      userNegativeRate: 0,
      compactionLossRate: 0,
      fallbackRate: 0,
      selfHealRate: 0.5,
    });
    expect(w.selfHeal).toBeGreaterThan(0.17);
  });

  test("权重总和为 1", () => {
    const w = predictCompetenceWeights({
      toolFailRate: 0.3,
      userNegativeRate: 0.2,
      compactionLossRate: 0.1,
      fallbackRate: 0.4,
      selfHealRate: 0.5,
    });
    const sum =
      w.toolSuccess + w.userSatisfaction + w.selfHeal + w.compactionRobustness + w.independence;
    expect(sum).toBeCloseTo(1.0, 5);
  });

  test("所有权重在 [0, 1] 范围内", () => {
    for (const r of [0, 0.3, 0.5, 0.7, 1.0]) {
      const w = predictCompetenceWeights({
        toolFailRate: r,
        userNegativeRate: r,
        compactionLossRate: r,
        fallbackRate: r,
        selfHealRate: r,
      });
      expect(w.toolSuccess).toBeGreaterThan(0);
      expect(w.toolSuccess).toBeLessThan(1);
      expect(w.userSatisfaction).toBeGreaterThan(0);
      expect(w.userSatisfaction).toBeLessThan(1);
      expect(w.selfHeal).toBeGreaterThan(0);
      expect(w.selfHeal).toBeLessThan(1);
      expect(w.compactionRobustness).toBeGreaterThan(0);
      expect(w.compactionRobustness).toBeLessThan(1);
      expect(w.independence).toBeGreaterThan(0);
      expect(w.independence).toBeLessThan(1);
    }
  });
});
