/**
 * JEV 校准评估器 —— 「封闭选择题 → 概率分布」的核心抽象。
 *
 * 上层（浏览器操作决策器 agent-policy-model.ts / MoA 进度验证器
 * agent-moa-rail.ts）不直接碰 reward model，只面向 ChoiceQuestion：
 * 一个 prompt + 有限候选集，得到每个候选的校准概率与置信度。后端由
 * jev-engine.ts 的本地 Skywork-Reward-V2 worker 提供（闭源 JEV System One
 * API 的开源等价物）。
 *
 * 校准管线（对齐原 JEV 语义）：
 * 1. 每个候选 → (user=prompt, assistant=candidate) → RM 标量分数；
 *    RM 逐候选独立打分，天然没有生成式 logprobs 的顺序/位置偏置，
 *    因此无需顺序打乱重评；
 * 2. softmax(score / temperature) → 概率分布（temperature 用
 *    JEV_TEMPERATURE 缩放，1.0 = 原始锐度）；
 * 3. 置信度 = 最大概率（与原 JEV min_confidence=0.65 阈值同语义）；
 * 4. 状态指纹去重：同一 (prompt, candidates) 短期内不重复评估（防抖，
 *    对齐原实现的"同一状态已评估过 → 缓存回退"）。
 *
 * 契约：no_raise —— 任何失败返回 { ok:false, code, error }，绝不抛异常；
 * 诊断码只含分类信息（jev_timeout 等），不携带模型输出或用户内容。
 */
import { createHash } from "node:crypto";

import { logEvent } from "./app-log";
import { getSetting } from "./db/settings";
import { getJevActive, jevScore, startJevWorker } from "./jev-engine";
import { detectFingerprintTtl, detectFingerprintMax } from "./fingerprint-cache-params-detector";

/** 封闭选择题：候选必须由调用方从已观测的封闭集合中编译（不能创造新动作）。 */
export type ChoiceQuestion = {
  /** 评估上下文（任务意图 + 状态摘要 + 选择指引），纯文本。 */
  prompt: string;
  /** 候选项：id 由调用方定义（如动作名 / 量表等级），text 是给 RM 看的描述。 */
  candidates: { id: string; text: string }[];
};

export type JevEvaluation = {
  /** 每个候选 id → 概率（0~1，总和 ≈ 1）。 */
  probs: Record<string, number>;
  /** 概率最大者（校准口径下的首选）。 */
  topId: string;
  /** 置信度 = 最大概率（与 min_confidence 阈值同口径）。 */
  confidence: number;
  /** 原始标量分数（诊断用，可选消费）。 */
  rawScores?: number[];
  /** 本次评估耗时（秒）。 */
  seconds: number;
  /** 命中指纹缓存时为 true（未实际调用模型）。 */
  cached?: boolean;
};

export type JevEvalFailure = {
  ok: false;
  /** 诊断码：jev_disabled / jev_not_running / jev_timeout / jev_bad_response / jev_worker_error … */
  code: string;
  error: string;
};

// ---------------------------------------------------------------------------
// 配置（设置键，DEFAULTS 见 db/settings.ts）
// ---------------------------------------------------------------------------

export function jevEnabled(): boolean {
  return getSetting("JEV_ENABLED") === "1";
}

function jevTimeoutMs(): number {
  const n = Number(getSetting("JEV_TIMEOUT_MS"));
  return Number.isFinite(n) && n >= 500 && n <= 30_000 ? n : 3000;
}

function jevTemperature(): number {
  const n = Number(getSetting("JEV_TEMPERATURE"));
  return Number.isFinite(n) && n > 0 && n <= 10 ? n : 1.0;
}

export function jevMinConfidence(): number {
  const n = Number(getSetting("JEV_MIN_CONFIDENCE"));
  return Number.isFinite(n) && n > 0 && n < 1 ? n : 0.65;
}

// ---------------------------------------------------------------------------
// 纯函数：softmax / 归一化（单测覆盖的核心）
// ---------------------------------------------------------------------------

/** 数值稳定 softmax；温度缩放；输入为空或含非有限值 → null。 */
export function softmaxCalibrated(scores: number[], temperature: number): number[] | null {
  if (!scores.length) return null;
  if (!(temperature > 0) || !Number.isFinite(temperature)) return null;
  if (!scores.every((s) => Number.isFinite(s))) return null;
  const scaled = scores.map((s) => s / temperature);
  const max = Math.max(...scaled);
  const exps = scaled.map((s) => Math.exp(s - max));
  const sum = exps.reduce((a, b) => a + b, 0);
  if (!(sum > 0) || !Number.isFinite(sum)) return null;
  return exps.map((e) => e / sum);
}

/** 由概率数组挑选 top（并列时取首个）。 */
export function topIndex(probs: number[]): number {
  let best = 0;
  let bestVal = probs[0] ?? -Infinity;
  for (let i = 1; i < probs.length; i++) {
    const v = probs[i] ?? -Infinity;
    if (v > bestVal) {
      best = i;
      bestVal = v;
    }
  }
  return best;
}

// ---------------------------------------------------------------------------
// 指纹缓存（同一状态短时间内不重复评估）
// ---------------------------------------------------------------------------

function questionFingerprint(q: ChoiceQuestion): string {
  const payload = JSON.stringify([q.prompt, q.candidates.map((c) => [c.id, c.text])]);
  return createHash("sha256").update(payload).digest("hex");
}

type CacheEntry = { at: number; eval: JevEvaluation };
const entryCache = new Map<string, CacheEntry>();

function cachePut(fp: string, ev: JevEvaluation): void {
  if (entryCache.size >= detectFingerprintMax(entryCache.size, 256)) {
    // 淘汰最旧的（Map 保插入序，首个即最旧）。
    const oldest = entryCache.keys().next().value;
    if (oldest != null) entryCache.delete(oldest);
  }
  entryCache.set(fp, { at: Date.now(), eval: ev });
}

function cacheLookup(fp: string): JevEvaluation | undefined {
  const hit = entryCache.get(fp);
  if (!hit) return undefined;
  if (Date.now() - hit.at > detectFingerprintTtl(entryCache.size)) {
    entryCache.delete(fp);
    return undefined;
  }
  return hit.eval;
}

// ---------------------------------------------------------------------------
// 评估主入口
// ---------------------------------------------------------------------------

/**
 * 评估一道封闭选择题。worker 未运行时先自动启动（幂等）；启动失败/超时/
 * 响应异常都 no_raise 返回诊断码。候选数上限 30（对齐原 JEV candidate_limit）。
 */
export async function evaluateChoices(
  q: ChoiceQuestion,
): Promise<{ ok: true; evaluation: JevEvaluation } | JevEvalFailure> {
  if (!jevEnabled()) return { ok: false, code: "jev_disabled", error: "JEV 未启用" };
  if (!q.prompt.trim()) return { ok: false, code: "jev_bad_request", error: "prompt 为空" };
  if (!q.candidates.length) return { ok: false, code: "jev_bad_request", error: "候选集为空" };
  if (q.candidates.length > 30) {
    return {
      ok: false,
      code: "jev_too_many_candidates",
      error: `候选数 ${q.candidates.length} 超过上限 30`,
    };
  }

  const fp = questionFingerprint(q);
  const cachedEval = cacheLookup(fp);
  if (cachedEval) return { ok: true, evaluation: { ...cachedEval, cached: true } };

  if (!getJevActive()) {
    const started = await startJevWorker();
    if (!started.ok) {
      logEvent({
        level: "warn",
        source: "jev",
        event: "jev.evaluate.start_failed",
        message: started.error ?? "",
        detail: { code: "jev_not_running" },
      });
      return { ok: false, code: "jev_not_running", error: started.error ?? "JEV worker 启动失败" };
    }
  }

  const texts = q.candidates.map((c) => c.text);
  const r = await jevScore(q.prompt, texts, { timeoutMs: jevTimeoutMs() });
  if (!r.ok) return { ok: false, code: r.code, error: r.error };

  const probs = softmaxCalibrated(r.scores, jevTemperature());
  if (!probs) {
    logEvent({
      level: "warn",
      source: "jev",
      event: "jev.evaluate.bad_scores",
      message: "RM 分数无法归一化",
      detail: { count: r.scores.length },
    });
    return { ok: false, code: "jev_bad_response", error: "RM 分数无法归一化" };
  }

  const top = topIndex(probs);
  const topProb = probs[top] ?? 0;
  const evaluation: JevEvaluation = {
    probs: Object.fromEntries(q.candidates.map((c, i) => [c.id, probs[i] ?? 0])),
    topId: q.candidates[top]?.id ?? "",
    confidence: topProb,
    rawScores: r.scores,
    seconds: r.seconds,
  };
  cachePut(fp, evaluation);
  return { ok: true, evaluation };
}

/** 测试辅助：清空指纹缓存。 */
export function resetJevEvaluatorCache(): void {
  entryCache.clear();
}
