import { callJudgeModel, isJudgeAvailable } from "./judge-server";
import { recordJudgment } from "./judgment-ledger";
import { logEvent } from "../app-log";
import { createHash } from "node:crypto";

export type JudgePolicy = "SHADOW" | "ENFORCE";

export interface NoulRequest {
  question: string;
  state?: string;
  point: string;
  policy?: JudgePolicy;
  conversationId?: number;
  messageId?: number;
}

export interface NoulResult {
  probability: number;
  confidence: number;
  judgeVersion: string;
  latencyMs: number;
  fallback: boolean;
  backend: string;
}

export interface ChoiceRequest {
  question: string;
  options: string[];
  state?: string;
  point: string;
  policy?: JudgePolicy;
}

export interface ChoiceResult {
  distribution: { option: string; probability: number }[];
  confidence: number;
  judgeVersion: string;
  latencyMs: number;
  fallback: boolean;
  backend: string;
}

export interface ScoreRequest {
  question: string;
  scale?: number;
  state?: string;
  point: string;
  policy?: JudgePolicy;
}

export interface ScoreResult {
  score: number;
  scale: number;
  confidence: number;
  judgeVersion: string;
  latencyMs: number;
  fallback: boolean;
  backend: string;
}

function stateDigest(state?: string): string {
  return createHash("sha256")
    .update(state ?? "")
    .digest("hex")
    .slice(0, 16);
}

function fallbackNoul(question: string): { probability: number; confidence: number } {
  const q = question.toLowerCase();
  if (q.includes("删除") || q.includes("delete") || q.includes("rm ") || q.includes("drop ")) {
    return { probability: 0.9, confidence: 0.6 };
  }
  if (q.includes("合并") || q.includes("merge") || q.includes("push") || q.includes("deploy")) {
    return { probability: 0.7, confidence: 0.5 };
  }
  if (q.includes("测试") || q.includes("test") || q.includes("lint") || q.includes("format")) {
    return { probability: 0.3, confidence: 0.5 };
  }
  return { probability: 0.5, confidence: 0.3 };
}

function fallbackChoice(
  question: string,
  options: string[],
): { distribution: { option: string; probability: number }[]; confidence: number } {
  const q = question.toLowerCase();
  const dist = options.map((opt) => ({ option: opt, probability: 1 / options.length }));
  if (q.includes("继续") && options.includes("继续搜")) {
    const idx = options.indexOf("继续搜");
    const slot = dist[idx];
    if (slot) slot.probability = 0.6;
  }
  const total = dist.reduce((s, d) => s + d.probability, 0);
  dist.forEach((d) => (d.probability = d.probability / total));
  return { distribution: dist, confidence: 0.4 };
}

function fallbackScore(question: string, scale: number): { score: number; confidence: number } {
  const q = question.toLowerCase();
  if (q.includes("高质量") || q.includes("完整")) return { score: scale * 0.8, confidence: 0.5 };
  if (q.includes("部分") || q.includes("缺失")) return { score: scale * 0.4, confidence: 0.5 };
  return { score: scale * 0.5, confidence: 0.3 };
}

export async function noul(req: NoulRequest): Promise<NoulResult> {
  const start = Date.now();
  const policy = req.policy ?? "SHADOW";
  const digest = stateDigest(req.state ?? req.question);

  let probability: number;
  let confidence: number;
  let judgeVersion: string;
  let fallback: boolean;
  let backend: string;

  if (isJudgeAvailable()) {
    try {
      const result = await callJudgeModel({
        prompt: `问题: ${req.question}\n上下文: ${req.state ?? ""}\n请回答是或否的概率（0-1）:`,
      });
      probability = Math.max(0, Math.min(1, parseFloat(result.answer) || 0.5));
      confidence = result.confidence;
      judgeVersion = result.judgeVersion;
      fallback = false;
      backend = "local_model";
    } catch (e) {
      const fb = fallbackNoul(req.question);
      probability = fb.probability;
      confidence = fb.confidence;
      judgeVersion = "fallback-v1";
      fallback = true;
      backend = "rule_fallback";
      logEvent({
        level: "warn",
        source: "agent",
        event: "judge_fallback",
        message: `判断模型降级(noul)：${e instanceof Error ? e.message : String(e)}`,
        detail: { point: req.point, error: String(e) },
      });
    }
  } else {
    const fb = fallbackNoul(req.question);
    probability = fb.probability;
    confidence = fb.confidence;
    judgeVersion = "fallback-v1";
    fallback = true;
    backend = "rule_fallback";
  }

  const latencyMs = Date.now() - start;

  recordJudgment({
    point: req.point,
    judgeVersion,
    questionId: "noul",
    primitiveType: "noul",
    answer: String(probability),
    confidence,
    policy: policy === "SHADOW" ? "pass" : probability > 0.5 ? "allow" : "deny",
    backend,
    fallback,
    latencyMs,
    stateDigest: digest,
    conversationId: req.conversationId,
    messageId: req.messageId,
  });

  return { probability, confidence, judgeVersion, latencyMs, fallback, backend };
}

export async function choice(req: ChoiceRequest): Promise<ChoiceResult> {
  const start = Date.now();
  const policy = req.policy ?? "SHADOW";
  const digest = stateDigest(req.state ?? req.question);

  let distribution: { option: string; probability: number }[];
  let confidence: number;
  let judgeVersion: string;
  let fallback: boolean;
  let backend: string;

  if (isJudgeAvailable()) {
    try {
      const result = await callJudgeModel({
        prompt: `问题: ${req.question}\n选项: ${req.options.join(", ")}\n请返回各选项概率分布:`,
      });
      const parsed = JSON.parse(result.answer) as Record<string, number>;
      distribution = req.options.map((opt) => ({ option: opt, probability: parsed[opt] ?? 0 }));
      const total = distribution.reduce((s, d) => s + d.probability, 0);
      if (total > 0) distribution.forEach((d) => (d.probability = d.probability / total));
      confidence = result.confidence;
      judgeVersion = result.judgeVersion;
      fallback = false;
      backend = "local_model";
    } catch (e) {
      const fb = fallbackChoice(req.question, req.options);
      distribution = fb.distribution;
      confidence = fb.confidence;
      judgeVersion = "fallback-v1";
      fallback = true;
      backend = "rule_fallback";
      logEvent({
        level: "warn",
        source: "agent",
        event: "judge_choice_fallback",
        message: `判断模型降级(choice)：${e instanceof Error ? e.message : String(e)}`,
        detail: { point: req.point, error: String(e) },
      });
    }
  } else {
    const fb = fallbackChoice(req.question, req.options);
    distribution = fb.distribution;
    confidence = fb.confidence;
    judgeVersion = "fallback-v1";
    fallback = true;
    backend = "rule_fallback";
  }

  const latencyMs = Date.now() - start;

  recordJudgment({
    point: req.point,
    judgeVersion,
    questionId: "choice",
    primitiveType: "choice",
    answer: JSON.stringify(distribution),
    confidence,
    policy: policy === "SHADOW" ? "pass" : "allow",
    backend,
    fallback,
    latencyMs,
    stateDigest: digest,
  });

  return { distribution, confidence, judgeVersion, latencyMs, fallback, backend };
}

export async function score(req: ScoreRequest): Promise<ScoreResult> {
  const start = Date.now();
  const scale = req.scale ?? 10;
  const policy = req.policy ?? "SHADOW";
  const digest = stateDigest(req.state ?? req.question);

  let scoreVal: number;
  let confidence: number;
  let judgeVersion: string;
  let fallback: boolean;
  let backend: string;

  if (isJudgeAvailable()) {
    try {
      const result = await callJudgeModel({
        prompt: `问题: ${req.question}\n请评分（0-${scale}）:`,
      });
      scoreVal = Math.max(0, Math.min(scale, parseFloat(result.answer) || scale / 2));
      confidence = result.confidence;
      judgeVersion = result.judgeVersion;
      fallback = false;
      backend = "local_model";
    } catch (e) {
      const fb = fallbackScore(req.question, scale);
      scoreVal = fb.score;
      confidence = fb.confidence;
      judgeVersion = "fallback-v1";
      fallback = true;
      backend = "rule_fallback";
      logEvent({
        level: "warn",
        source: "agent",
        event: "judge_score_fallback",
        message: `判断模型降级(score)：${e instanceof Error ? e.message : String(e)}`,
        detail: { point: req.point, error: String(e) },
      });
    }
  } else {
    const fb = fallbackScore(req.question, scale);
    scoreVal = fb.score;
    confidence = fb.confidence;
    judgeVersion = "fallback-v1";
    fallback = true;
    backend = "rule_fallback";
  }

  const latencyMs = Date.now() - start;

  recordJudgment({
    point: req.point,
    judgeVersion,
    questionId: "score",
    primitiveType: "score",
    answer: String(scoreVal),
    confidence,
    policy: policy === "SHADOW" ? "pass" : "allow",
    backend,
    fallback,
    latencyMs,
    stateDigest: digest,
  });

  return { score: scoreVal, scale, confidence, judgeVersion, latencyMs, fallback, backend };
}
