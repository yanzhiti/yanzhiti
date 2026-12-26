/**
 * JEV 校准评估器：校准管线（softmax / top 选择 / 温度）与评估入口的防护行为。
 *
 * 这里钉的行为如果不守，上层（浏览器操作决策器 / MoA 进度验证器）会在无感知的
 * 情况下拿到坏概率：softmax 数值溢出 → NaN 概率悄悄流向置信度判断；指纹缓存
 * 失效 → 同一状态反复烧 RM 前向；诊断码泄漏模型输出 → 排障日志带出用户内容。
 */
import { beforeEach, describe, expect, mock, test } from "bun:test";

import {
  evaluateChoices,
  resetJevEvaluatorCache,
  softmaxCalibrated,
  topIndex,
  type ChoiceQuestion,
} from "./agent-jev-evaluator";
import { updateSettings } from "./db/settings";

describe("softmaxCalibrated", () => {
  test("归一化：概率和为 1 且全为正", () => {
    const probs = softmaxCalibrated([1.2, -0.3, 0.5], 1.0);
    expect(probs).not.toBeNull();
    const sum = probs!.reduce((a, b) => a + b, 0);
    expect(Math.abs(sum - 1)).toBeLessThan(1e-9);
    for (const p of probs!) expect(p).toBeGreaterThan(0);
  });

  test("分数最高者概率最大", () => {
    const probs = softmaxCalibrated([3, 1, -1], 1.0)!;
    expect(topIndex(probs)).toBe(0);
  });

  test("高温趋平、低温趋尖", () => {
    const scores = [2, 0];
    const flat = softmaxCalibrated(scores, 100)!;
    const sharp = softmaxCalibrated(scores, 0.1)!;
    expect(flat[0]! - flat[1]!).toBeLessThan(sharp[0]! - sharp[1]!);
    expect(Math.abs(flat[0]! - 0.5)).toBeLessThan(0.01);
  });

  test("大分数数值稳定（无溢出）", () => {
    const probs = softmaxCalibrated([10000, 9999], 1.0);
    expect(probs).not.toBeNull();
    expect(Number.isFinite(probs![0])).toBe(true);
  });

  test("空数组 / 非有限分数 / 非法温度 → null", () => {
    expect(softmaxCalibrated([], 1.0)).toBeNull();
    expect(softmaxCalibrated([1, Number.NaN], 1.0)).toBeNull();
    expect(softmaxCalibrated([1, 2], 0)).toBeNull();
    expect(softmaxCalibrated([1, 2], Number.NaN)).toBeNull();
  });
});

describe("topIndex", () => {
  test("取最大者；并列取首个", () => {
    expect(topIndex([0.1, 0.7, 0.2])).toBe(1);
    expect(topIndex([0.5, 0.5])).toBe(0);
  });
});

// ---------------------------------------------------------------------------
// evaluateChoices：mock 掉 worker 层，专注评估器自身行为
// ---------------------------------------------------------------------------

const scoreMock = mock(async (_prompt: string, _candidates: string[]) => ({
  ok: true as const,
  scores: [2.0, 0.5, -1.0],
  seconds: 0.42,
}));

// mock-hygiene：替身必须覆盖被替换模块的全部运行时导出 —— 展开真实模块再覆盖
// 评分路径，其余导出保持真实实现（这些函数在单测里不会被真正调用）。
const realEngine = await import("./jev-engine");
mock.module("./jev-engine", () => ({
  ...realEngine,
  getJevActive: () => ({ modelRepo: "test" }),
  startJevWorker: async () => ({ ok: true }),
  jevScore: (...args: Parameters<typeof scoreMock>) => scoreMock(...args),
}));

const question = (): ChoiceQuestion => ({
  prompt: "Pick the next browser action.",
  candidates: [
    { id: "CLICK", text: "Click the submit button." },
    { id: "FILL", text: "Fill the search box." },
    { id: "HANDOFF", text: "Hand off to the LLM for reasoning." },
  ],
});

beforeEach(() => {
  resetJevEvaluatorCache();
  scoreMock.mockClear();
});

describe("evaluateChoices", () => {
  test("未启用 → jev_disabled，不触发任何模型调用", async () => {
    updateSettings({ JEV_ENABLED: "0" });
    const r = await evaluateChoices(question());
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.code).toBe("jev_disabled");
    expect(scoreMock).not.toHaveBeenCalled();
  });

  test("启用后返回概率分布 + 置信度 = 最大概率", async () => {
    updateSettings({ JEV_ENABLED: "1", JEV_TEMPERATURE: "1.0" });
    const r = await evaluateChoices(question());
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    expect(r.evaluation.topId).toBe("CLICK");
    expect(r.evaluation.confidence).toBeGreaterThan(0.5);
    const sum = Object.values(r.evaluation.probs).reduce((a, b) => a + b, 0);
    expect(Math.abs(sum - 1)).toBeLessThan(1e-9);
    expect(r.evaluation.cached).toBeFalsy();
  });

  test("同一问题命中指纹缓存：第二次不烧 RM 前向", async () => {
    updateSettings({ JEV_ENABLED: "1" });
    const q = question();
    const first = await evaluateChoices(q);
    const second = await evaluateChoices(q);
    expect(first.ok && second.ok).toBe(true);
    expect(second.ok && second.evaluation.cached).toBe(true);
    expect(scoreMock).toHaveBeenCalledTimes(1);
  });

  test("温度缩放生效：高温下置信度下降", async () => {
    updateSettings({ JEV_ENABLED: "1", JEV_TEMPERATURE: "1.0" });
    const cold = await evaluateChoices(question());
    // 8 在温度钳制上限（10）之内：高温放大分母 → 分布趋平 → 置信度下降。
    updateSettings({ JEV_TEMPERATURE: "8" });
    resetJevEvaluatorCache();
    const hot = await evaluateChoices(question());
    expect(cold.ok && hot.ok).toBe(true);
    if (cold.ok && hot.ok) {
      expect(hot.evaluation.confidence).toBeLessThan(cold.evaluation.confidence);
    }
  });

  test("候选数超上限（30）→ 拒绝评估", async () => {
    updateSettings({ JEV_ENABLED: "1" });
    const r = await evaluateChoices({
      prompt: "p",
      candidates: Array.from({ length: 31 }, (_, i) => ({ id: `a${i}`, text: `t${i}` })),
    });
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.code).toBe("jev_too_many_candidates");
    expect(scoreMock).not.toHaveBeenCalled();
  });

  test("worker 失败 → no_raise 返回诊断码，不抛异常", async () => {
    updateSettings({ JEV_ENABLED: "1" });
    mock.module("./jev-engine", () => ({
      ...realEngine,
      getJevActive: () => ({ modelRepo: "test" }),
      startJevWorker: async () => ({ ok: true }),
      jevScore: async () => ({
        ok: false as const,
        code: "jev_timeout",
        error: "JEV 评分超时（3000ms）",
      }),
    }));
    const r = await evaluateChoices(question());
    expect(r.ok).toBe(false);
    if (!r.ok) {
      expect(r.code).toBe("jev_timeout");
      // 诊断码语义：错误信息不含模型输出/用户内容路径。
      expect(r.error).not.toContain("/");
    }
  });
});
