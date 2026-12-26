import { describe, expect, test } from "bun:test";

import { getSkillEvolutionWeights } from "./skill-evolution-weights-detector";

describe("getSkillEvolutionWeights", () => {
  test("默认：技能少时回归基线 0.5/0.3/0.2", () => {
    const w = getSkillEvolutionWeights(3, 0.8, 5, 0.9);
    expect(w.effectiveness).toBeCloseTo(0.5, 5);
    expect(w.utilization).toBeCloseTo(0.3, 5);
    expect(w.freshness).toBeCloseTo(0.2, 5);
    expect(w.effectiveness + w.utilization + w.freshness).toBeCloseTo(1, 5);
  });

  test("技能多+使用频繁 → 强调有效性 0.6/0.25/0.15", () => {
    const w = getSkillEvolutionWeights(30, 0.8, 20, 0.9);
    expect(w.effectiveness).toBeCloseTo(0.6, 5);
    expect(w.utilization).toBeCloseTo(0.25, 5);
    expect(w.freshness).toBeCloseTo(0.15, 5);
  });

  test("成功率低 → 强调有效性 0.6/0.2/0.2", () => {
    const w = getSkillEvolutionWeights(10, 0.3, 5, 0.9);
    expect(w.effectiveness).toBeCloseTo(0.6, 5);
    expect(w.utilization).toBeCloseTo(0.2, 5);
    expect(w.freshness).toBeCloseTo(0.2, 5);
  });

  test("技能普遍陈旧 → 强调新鲜度 0.4/0.2/0.4", () => {
    const w = getSkillEvolutionWeights(10, 0.8, 5, 0.4);
    expect(w.effectiveness).toBeCloseTo(0.4, 5);
    expect(w.utilization).toBeCloseTo(0.2, 5);
    expect(w.freshness).toBeCloseTo(0.4, 5);
  });

  test("权重总和始终为 1", () => {
    const cases: Array<[number, number, number, number]> = [
      [0, 0, 0, 0],
      [100, 1, 100, 1],
      [5, 0.5, 5, 0.5],
      [50, 0.2, 50, 0.3],
    ];
    for (const [totalSkills, avgSuccessRate, avgUses, avgFreshness] of cases) {
      const w = getSkillEvolutionWeights(totalSkills, avgSuccessRate, avgUses, avgFreshness);
      expect(w.effectiveness + w.utilization + w.freshness).toBeCloseTo(1, 5);
    }
  });
});
