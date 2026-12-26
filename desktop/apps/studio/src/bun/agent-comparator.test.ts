import { describe, expect, test } from "bun:test";
import {
  ComparatorState,
  buildComparatorResult,
  comparatorPrompt,
  shouldIntervene,
  type ComparatorResult,
} from "./agent-comparator";
import type { JudgeResult } from "./judgment/kernel";

function makeJudgment(opts: {
  evidence: number;
  coverage: number;
  noAssumptions: number;
  fallback?: boolean;
  confidence?: number;
}): JudgeResult {
  const conf = opts.confidence ?? 0.8;
  return {
    answers: [
      { id: "completion_evidence", type: "noul", probability: opts.evidence, confidence: conf },
      { id: "request_coverage", type: "noul", probability: opts.coverage, confidence: conf },
      {
        id: "no_unverified_assumptions",
        type: "noul",
        probability: opts.noAssumptions,
        confidence: conf,
      },
    ],
    backend: "local_model",
    judgeVersion: "test",
    latencyMs: 0,
    fallback: opts.fallback ?? false,
    policies: ["allow", "allow", "allow"],
  };
}

function result(opts: Parameters<typeof makeJudgment>[0]): ComparatorResult {
  return buildComparatorResult(makeJudgment(opts));
}

describe("agent-comparator — comparator run 同一性门", () => {
  test("三问全通过 → identityHolds=true，不拦", () => {
    const r = result({ evidence: 0.9, coverage: 0.85, noAssumptions: 0.8 });
    expect(r.identityHolds).toBe(true);
    expect(r.isEvidenceSufficient).toBe(true);
    expect(r.isFullyCovered).toBe(true);
    expect(r.hasUnverifiedAssumptions).toBe(false);
    expect(shouldIntervene(r)).toBe(false);
  });

  test("证据不足 → 拦（编译通过但没实际验证）", () => {
    const r = result({ evidence: 0.2, coverage: 0.9, noAssumptions: 0.9 });
    expect(r.isEvidenceSufficient).toBe(false);
    expect(shouldIntervene(r)).toBe(true);
  });

  test("要点未覆盖 → 拦（只修了 A 没修 B）", () => {
    const r = result({ evidence: 0.9, coverage: 0.3, noAssumptions: 0.9 });
    expect(r.isFullyCovered).toBe(false);
    expect(shouldIntervene(r)).toBe(true);
  });

  test("有未验证假设 → 拦", () => {
    const r = result({ evidence: 0.9, coverage: 0.9, noAssumptions: 0.3 });
    expect(r.hasUnverifiedAssumptions).toBe(true);
    expect(shouldIntervene(r)).toBe(true);
  });

  test("fallback=true → 一律不拦（保守，维持原流程）", () => {
    const r = result({ evidence: 0.1, coverage: 0.1, noAssumptions: 0.1, fallback: true });
    expect(r.identityHolds).toBe(false);
    expect(shouldIntervene(r)).toBe(false);
  });

  test("概率恰好 0.5 → 判不通过（边界严格）", () => {
    const r = result({ evidence: 0.5, coverage: 0.5, noAssumptions: 0.5 });
    expect(r.isEvidenceSufficient).toBe(false);
    expect(r.isFullyCovered).toBe(false);
    expect(r.hasUnverifiedAssumptions).toBe(true);
    expect(shouldIntervene(r)).toBe(true);
  });

  test("置信度为三问平均", () => {
    const r = buildComparatorResult(
      makeJudgment({
        evidence: 0.9,
        coverage: 0.8,
        noAssumptions: 0.7,
        confidence: 0.6,
      }),
    );
    expect(r.overallConfidence).toBeCloseTo(0.6, 5);
  });

  test("缺答案时按 0.5 兜底，不崩溃", () => {
    const partial: JudgeResult = {
      answers: [{ id: "completion_evidence", type: "noul", probability: 0.9, confidence: 0.8 }],
      backend: "rule_fallback",
      judgeVersion: "test",
      latencyMs: 0,
      fallback: false,
      policies: ["allow"],
    };
    const r = buildComparatorResult(partial);
    expect(r.answers).toHaveLength(1);
    expect(r.isEvidenceSufficient).toBe(true);
    expect(r.isFullyCovered).toBe(false);
    expect(r.answers[0]?.id).toBe("completion_evidence");
  });
});

describe("ComparatorState — 防循环", () => {
  const mismatch = result({ evidence: 0.1, coverage: 0.9, noAssumptions: 0.9 });

  test("on 模式下同一性不成立 → 拦，达上限后放行", () => {
    const state = new ComparatorState(1, 2);
    expect(state.decide(mismatch, "on")).toBe(true);
    expect(state.decide(mismatch, "on")).toBe(true);
    expect(state.decide(mismatch, "on")).toBe(false);
    expect(state.snapshot().bypassed).toBe(true);
    expect(state.snapshot().intervenedCount).toBe(2);
  });

  test("shadow 模式只记不拦", () => {
    const state = new ComparatorState(1, 2);
    expect(state.decide(mismatch, "shadow")).toBe(false);
    expect(state.snapshot().checkedCount).toBe(1);
    expect(state.snapshot().intervenedCount).toBe(0);
  });

  test("off 模式不拦", () => {
    const state = new ComparatorState(1, 2);
    expect(state.decide(mismatch, "off")).toBe(false);
  });

  test("用户新消息 reset 后重新可拦，统计不清零", () => {
    const state = new ComparatorState(1, 1);
    expect(state.decide(mismatch, "on")).toBe(true);
    expect(state.decide(mismatch, "on")).toBe(false);
    state.reset();
    expect(state.decide(mismatch, "on")).toBe(true);
    expect(state.snapshot().intervenedCount).toBe(2);
  });

  test("fallback 结果不拦", () => {
    const fb = result({ evidence: 0.1, coverage: 0.1, noAssumptions: 0.1, fallback: true });
    const state = new ComparatorState(1, 2);
    expect(state.decide(fb, "on")).toBe(false);
    expect(state.snapshot().intervenedCount).toBe(0);
  });
});

describe("comparatorPrompt — steer 指令", () => {
  test("列出具体缺口", () => {
    const r = result({ evidence: 0.2, coverage: 0.3, noAssumptions: 0.4 });
    const p = comparatorPrompt(r, 1);
    expect(p).toContain("同一性");
    expect(p).toContain("缺少关键证据");
    expect(p).toContain("遗漏");
    expect(p).toContain("未经验证的假设");
    expect(p).toContain("第 1 次提醒");
  });
});
