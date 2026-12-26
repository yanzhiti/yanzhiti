import { describe, expect, test } from "bun:test";

import { applyPolicy, DEFAULT_THRESHOLDS } from "./types";
import { ruleFallbackAnswer } from "./backends";
import { registerJudgmentPoint, getPointConfig, setPointMode, isPointEnabled } from "./kernel";
import type {
  NoulQuestion,
  ChoiceQuestion,
  ScoreQuestion,
  NoulAnswer,
  ChoiceAnswer,
  ScoreAnswer,
} from "./types";

// ── types.ts 纯函数 ──────────────────────────────────────────────────

describe("applyPolicy", () => {
  test("shadow 模式永远返回 pass（只记不拦）", () => {
    const action = applyPolicy(0.99, DEFAULT_THRESHOLDS.trivial, "shadow");
    expect(action).toBe("pass");
  });

  test("enforce 模式高置信 → allow", () => {
    const action = applyPolicy(0.97, DEFAULT_THRESHOLDS.severe, "enforce");
    // severe.autoAllow = 0.85
    expect(action).toBe("allow");
  });

  test("enforce 模式低置信 → pass", () => {
    const action = applyPolicy(0.2, DEFAULT_THRESHOLDS.severe, "enforce");
    // severe.reviewFloor = 0.5
    expect(action).toBe("pass");
  });

  test("enforce 模式中间置信 → review", () => {
    const action = applyPolicy(0.6, DEFAULT_THRESHOLDS.severe, "enforce");
    // 0.5 < 0.6 < 0.85 → review
    expect(action).toBe("review");
  });

  test("catastrophic 后果要求极高置信才 allow", () => {
    expect(applyPolicy(0.94, DEFAULT_THRESHOLDS.catastrophic, "enforce")).toBe("review");
    expect(applyPolicy(0.96, DEFAULT_THRESHOLDS.catastrophic, "enforce")).toBe("allow");
  });

  test("trivial 后果低置信即可 allow", () => {
    expect(applyPolicy(0.61, DEFAULT_THRESHOLDS.trivial, "enforce")).toBe("allow");
    expect(applyPolicy(0.59, DEFAULT_THRESHOLDS.trivial, "enforce")).toBe("review");
  });
});

// ── backends.ts 规则回退 ─────────────────────────────────────────────

describe("ruleFallbackAnswer", () => {
  test("noul → 概率 0.5 + 置信度 0（保守默认）", () => {
    const q: NoulQuestion = { id: "q1", type: "noul", proposition: "test" };
    const a = ruleFallbackAnswer(q) as NoulAnswer;
    expect(a.type).toBe("noul");
    expect(a.probability).toBe(0.5);
    expect(a.confidence).toBe(0);
  });

  test("choice → 均匀分布 + 置信度 0", () => {
    const q: ChoiceQuestion = {
      id: "q2",
      type: "choice",
      prompt: "pick one",
      candidates: [
        { id: "a", text: "A" },
        { id: "b", text: "B" },
      ],
    };
    const a = ruleFallbackAnswer(q) as ChoiceAnswer;
    expect(a.type).toBe("choice");
    expect(a.distribution.a).toBe(0.5);
    expect(a.distribution.b).toBe(0.5);
    expect(a.confidence).toBe(0);
  });

  test("score → 最低分 + 置信度 0", () => {
    const q: ScoreQuestion = {
      id: "q3",
      type: "score",
      target: "quality",
      scale: [
        { value: 1, description: "bad" },
        { value: 5, description: "good" },
      ],
    };
    const a = ruleFallbackAnswer(q) as ScoreAnswer;
    expect(a.type).toBe("score");
    expect(a.value).toBe(1);
    expect(a.confidence).toBe(0);
  });
});

// ── kernel.ts 判断点注册 ─────────────────────────────────────────────

describe("判断点注册", () => {
  test("注册后可以查到", () => {
    registerJudgmentPoint({
      point: "test_point",
      label: "测试判断点",
      consequence: "trivial",
      mode: "shadow",
    });
    const config = getPointConfig("test_point");
    expect(config).not.toBeNull();
    expect(config!.point).toBe("test_point");
    expect(config!.consequence).toBe("trivial");
  });

  test("未注册的判断点查不到", () => {
    const config = getPointConfig("nonexistent_point");
    expect(config).toBeNull();
  });

  test("切换模式 shadow → enforce", () => {
    registerJudgmentPoint({
      point: "test_switch",
      label: "模式切换测试",
      consequence: "moderate",
      mode: "shadow",
    });
    expect(getPointConfig("test_switch")!.mode).toBe("shadow");
    setPointMode("test_switch", "enforce");
    expect(getPointConfig("test_switch")!.mode).toBe("enforce");
  });

  test("内置判断点已注册", () => {
    // registerBuiltinPoints 在模块加载时已调用
    expect(getPointConfig("tool_risk_gate")).not.toBeNull();
    expect(getPointConfig("compaction_relevance")).not.toBeNull();
    expect(getPointConfig("rag_sufficiency")).not.toBeNull();
    expect(getPointConfig("rag_verification")).not.toBeNull();
    expect(getPointConfig("memory_worth")).not.toBeNull();
    expect(getPointConfig("turn_completion")).not.toBeNull();
  });

  test("enabled=false 时不启用", () => {
    registerJudgmentPoint({
      point: "test_disabled",
      label: "已禁用",
      consequence: "trivial",
      mode: "shadow",
      enabled: false,
    });
    expect(isPointEnabled("test_disabled")).toBe(false);
  });
});
