import { describe, expect, test } from "bun:test";

import {
  classifyEvolutionPhase,
  recordEvolutionOutcome,
  consecutiveInfraFailures,
  isEvolutionPaused,
  resumeEvolution,
} from "./agent-evolution-governance";

describe("classifyEvolutionPhase（失败四分层）", () => {
  test("error → infrastructure（唯一计入连续失败的类别）", () => {
    expect(classifyEvolutionPhase("error")).toBe("infrastructure");
  });

  test("skipped 家族 → skipped（正常流程，无信号）", () => {
    for (const phase of [
      "skipped-disabled",
      "skipped-busy",
      "skipped-nothing",
      "skipped-rate-limited",
      "skipped-running",
    ]) {
      expect(classifyEvolutionPhase(phase)).toBe("skipped");
    }
  });

  test("rule-only / reflected → neutral（有推进无采纳，不重置也不累加）", () => {
    expect(classifyEvolutionPhase("rule-only")).toBe("neutral");
    expect(classifyEvolutionPhase("reflected")).toBe("neutral");
  });

  test("adopted → success", () => {
    expect(classifyEvolutionPhase("adopted")).toBe("success");
  });

  test("未知 phase → fail-closed 归 infrastructure", () => {
    expect(classifyEvolutionPhase("some-future-phase")).toBe("infrastructure");
  });

  test("预留类别 parse / validation 可被显式归类", () => {
    expect(classifyEvolutionPhase("parse")).toBe("parse");
    expect(classifyEvolutionPhase("validation")).toBe("validation");
  });
});

describe("recordEvolutionOutcome（连续基础设施失败熔断）", () => {
  test("连续 3 轮 error → 自动暂停；success 后重置", () => {
    resumeEvolution(); // 测试隔离：确保起点未暂停
    expect(recordEvolutionOutcome("adopted").consecutiveInfraFailures).toBe(0);

    const r1 = recordEvolutionOutcome("error");
    expect(r1.category).toBe("infrastructure");
    expect(r1.autoPaused).toBe(false);

    const r2 = recordEvolutionOutcome("error");
    expect(r2.autoPaused).toBe(false);

    const r3 = recordEvolutionOutcome("error");
    expect(r3.consecutiveInfraFailures).toBe(3);
    expect(r3.autoPaused).toBe(true);
    expect(isEvolutionPaused()).toBe(true);

    // 幂等：已暂停时第 4 轮 error 不再重复触发暂停
    const r4 = recordEvolutionOutcome("error");
    expect(r4.autoPaused).toBe(false);
    expect(r4.consecutiveInfraFailures).toBe(4);

    // 恢复后一轮 success → 计数清零
    resumeEvolution();
    const r5 = recordEvolutionOutcome("adopted");
    expect(r5.consecutiveInfraFailures).toBe(0);
    expect(r5.autoPaused).toBe(false);
    expect(isEvolutionPaused()).toBe(false);
  });

  test("skipped / neutral / validation 不累加也不重置计数", () => {
    resumeEvolution();
    recordEvolutionOutcome("adopted"); // 清零起点
    expect(recordEvolutionOutcome("error").consecutiveInfraFailures).toBe(1);

    // skipped 与 validation：无信号——计数保持 1
    expect(recordEvolutionOutcome("skipped-busy").consecutiveInfraFailures).toBe(1);
    expect(recordEvolutionOutcome("skipped-nothing").consecutiveInfraFailures).toBe(1);
    expect(recordEvolutionOutcome("validation").consecutiveInfraFailures).toBe(1);
    expect(isEvolutionPaused()).toBe(false);

    // neutral（模型不可用降级 rule-only）：有推进但不重置——
    // 环境未恢复时下一轮 error 会继续累加
    expect(recordEvolutionOutcome("rule-only").consecutiveInfraFailures).toBe(1);
    expect(recordEvolutionOutcome("error").consecutiveInfraFailures).toBe(2);
    expect(isEvolutionPaused()).toBe(false);

    // 清场：避免影响同文件其他测试
    resumeEvolution();
    recordEvolutionOutcome("adopted");
    expect(consecutiveInfraFailures()).toBe(0);
  });
});
