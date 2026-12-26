import { describe, expect, test } from "bun:test";
import { predictEvolutionTrigger } from "./evolution-trigger-detector";

describe("evolution-trigger-detector", () => {
  test("兜底数据≥50 触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 50,
      lowConfidenceStreak: 0,
      toolFailures: 0,
      competenceScore: 0.8,
      competenceDeclining: false,
      hoursSinceLastEvolve: 0,
    });
    expect(r.triggered).toBe(true);
    expect(r.reason).toContain("兜底");
  });

  test("连续低置信≥5 触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 0,
      lowConfidenceStreak: 5,
      toolFailures: 0,
      competenceScore: 0.8,
      competenceDeclining: false,
      hoursSinceLastEvolve: 0,
    });
    expect(r.triggered).toBe(true);
  });

  test("工具失败≥5 触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 0,
      lowConfidenceStreak: 0,
      toolFailures: 5,
      competenceScore: 0.8,
      competenceDeclining: false,
      hoursSinceLastEvolve: 0,
    });
    expect(r.triggered).toBe(true);
  });

  test("能力下降且<0.4 触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 0,
      lowConfidenceStreak: 0,
      toolFailures: 0,
      competenceScore: 0.3,
      competenceDeclining: true,
      hoursSinceLastEvolve: 0,
    });
    expect(r.triggered).toBe(true);
  });

  test("能力下降+兜底≥35 交互触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 35,
      lowConfidenceStreak: 0,
      toolFailures: 0,
      competenceScore: 0.5,
      competenceDeclining: true,
      hoursSinceLastEvolve: 0,
    });
    expect(r.triggered).toBe(true);
  });

  test("streak≥4+failures≥4 交互触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 0,
      lowConfidenceStreak: 4,
      toolFailures: 4,
      competenceScore: 0.8,
      competenceDeclining: false,
      hoursSinceLastEvolve: 0,
    });
    expect(r.triggered).toBe(true);
  });

  test("能力极低<0.15 触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 0,
      lowConfidenceStreak: 0,
      toolFailures: 0,
      competenceScore: 0.1,
      competenceDeclining: false,
      hoursSinceLastEvolve: 0,
    });
    expect(r.triggered).toBe(true);
  });

  test("36h+兜底≥30 时间交互触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 30,
      lowConfidenceStreak: 0,
      toolFailures: 0,
      competenceScore: 0.8,
      competenceDeclining: false,
      hoursSinceLastEvolve: 36,
    });
    expect(r.triggered).toBe(true);
  });

  test("弱信号不触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 10,
      lowConfidenceStreak: 2,
      toolFailures: 2,
      competenceScore: 0.7,
      competenceDeclining: false,
      hoursSinceLastEvolve: 6,
    });
    expect(r.triggered).toBe(false);
  });

  test("全正常不触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 0,
      lowConfidenceStreak: 0,
      toolFailures: 0,
      competenceScore: 0.9,
      competenceDeclining: false,
      hoursSinceLastEvolve: 0,
    });
    expect(r.triggered).toBe(false);
  });

  test("中等信号不触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 40,
      lowConfidenceStreak: 4,
      toolFailures: 0,
      competenceScore: 0.6,
      competenceDeclining: false,
      hoursSinceLastEvolve: 12,
    });
    expect(r.triggered).toBe(false);
  });

  test("兜底45不触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 45,
      lowConfidenceStreak: 0,
      toolFailures: 0,
      competenceScore: 0.8,
      competenceDeclining: false,
      hoursSinceLastEvolve: 0,
    });
    expect(r.triggered).toBe(false);
  });

  test("streak3+fail3 不触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 0,
      lowConfidenceStreak: 3,
      toolFailures: 3,
      competenceScore: 0.8,
      competenceDeclining: false,
      hoursSinceLastEvolve: 0,
    });
    expect(r.triggered).toBe(false);
  });

  test("24h+兜底20 不触发", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 20,
      lowConfidenceStreak: 0,
      toolFailures: 0,
      competenceScore: 0.8,
      competenceDeclining: false,
      hoursSinceLastEvolve: 24,
    });
    expect(r.triggered).toBe(false);
  });

  test("reason 包含触发原因", () => {
    const r = predictEvolutionTrigger({
      fallbackPairs: 60,
      lowConfidenceStreak: 0,
      toolFailures: 0,
      competenceScore: 0.8,
      competenceDeclining: false,
      hoursSinceLastEvolve: 0,
    });
    expect(r.triggered).toBe(true);
    expect(r.reason.length).toBeGreaterThan(0);
  });
});
