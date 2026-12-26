import { beforeEach, expect, mock, test } from "bun:test";
import type { JudgeResult } from "./kernel";
import type { JudgmentQuestion, SystemOneRequest } from "./types";

/**
 * 降级链上的 fallback 标记 —— "没有判定能力"绝不能冒充"判定不通过"。
 *
 * 2026-11-25 会话 16 现场：18080 本地推理服务没起，llm_fallback 后端把三道题
 * 全换成规则默认值（概率 0.5 / 置信度 0），却返回 fallback=false；comparator
 * 以概率 > 0.5 判通过，于是把"判不了"当成"完成声明不合格"，连续拦了 4 次，
 * 把任务从 33 步拖到 43 步。这里钉住降级链必须诚实报 fallback。
 */

type Mode = "no-model" | "partial" | "all-ok" | "all-low";
let mode: Mode = "no-model";
let localCalls = 0;

// 替身必须列全被替换模块的全部运行时导出（mock-hygiene 门禁）。
// 本测试路径只用到 localModelReady / completeWithLocalModel，
// 其余导出给出中性桩，若被意外调用会在断言处显式失败。
const NO_CALL = () => {
  throw new Error("backends-fallback.test: 该导出不应被本测试路径调用");
};

mock.module("../agent-evolve-llm", () => ({
  evolveContextWindow: NO_CALL,
  localModelReady: async () => mode !== "no-model",
  buildLocalModel: NO_CALL,
  completeWithLocalModel: async () => {
    localCalls++;
    const usable =
      mode === "all-ok" || mode === "all-low" || (mode === "partial" && localCalls === 1);
    if (!usable) return { ok: false as const, text: "", reason: "test: no model" };
    const probability = mode === "all-low" ? 0.1 : 0.9;
    return { ok: true as const, text: JSON.stringify({ probability, confidence: 0.8 }) };
  },
}));

mock.module("../agent-jev-evaluator", () => ({
  jevEnabled: () => false,
  jevMinConfidence: () => 0.5,
  softmaxCalibrated: () => null,
  topIndex: () => 0,
  evaluateChoices: async () => ({ ok: false as const }),
  resetJevEvaluatorCache: () => {},
}));

const { runBackends } = await import("./backends");
const { buildComparatorResult, shouldIntervene } = await import("../agent-comparator");

const QUESTIONS: JudgmentQuestion[] = [
  { id: "completion_evidence", type: "noul", proposition: "有关键证据" },
  { id: "request_coverage", type: "noul", proposition: "覆盖全部请求" },
  { id: "no_unverified_assumptions", type: "noul", proposition: "没有未验证假设" },
];

const request = (): SystemOneRequest => ({
  point: "turn_comparator",
  state: {},
  questions: QUESTIONS,
});

type BackendResult = Awaited<ReturnType<typeof runBackends>>;

function toJudge(res: BackendResult): JudgeResult {
  return {
    answers: res.answers,
    backend: res.backend,
    judgeVersion: res.judgeVersion,
    latencyMs: 0,
    fallback: res.fallback,
    policies: res.answers.map(() => "pass" as const),
  };
}

beforeEach(() => {
  mode = "no-model";
  localCalls = 0;
});

test("本地模型 / JEV / LLM 全不可用时，降级链报 fallback 而不是冒充有效判定", async () => {
  const res = await runBackends(request());
  expect(res.backend).toBe("rule_fallback");
  expect(res.fallback).toBe(true);
  expect(res.answers).toHaveLength(3);
  expect(
    res.answers.every((a) => a.type === "noul" && a.probability === 0.5 && a.confidence === 0),
  ).toBe(true);
});

test("端到端：判不了的时候 comparator 不拦截完成声明（会话 16 的现场）", async () => {
  const judged = buildComparatorResult(toJudge(await runBackends(request())));
  expect(judged.overallConfidence).toBe(0);
  expect(shouldIntervene(judged)).toBe(false);
});

test("本地模型只有部分题目成功也算 fallback，不拿半套答案冒充完整判定", async () => {
  mode = "partial";
  const res = await runBackends(request());
  // 本地模型那 3 题里只有 1 题真判出来，降级链必须继续走 LLM 兜底。
  expect(localCalls).toBeGreaterThan(3);
  expect(res.fallback).toBe(true);
  expect(res.backend).toBe("rule_fallback");
});

test("模型真给出低概率判定时仍然拦截，修复不会吞掉真判定", async () => {
  mode = "all-low";
  const res = await runBackends(request());
  expect(res.backend).toBe("local_model");
  expect(res.fallback).toBe(false);
  const judged = buildComparatorResult(toJudge(res));
  expect(judged.overallConfidence).toBeCloseTo(0.8, 5);
  expect(shouldIntervene(judged)).toBe(true);
});
