import { getSetting } from "../db/settings";
import { DEFAULT_JUDGE_MODEL } from "../../shared/engines";
import { stripThinkContent } from "../../shared/model-output";

/**
 * 判断模型默认输出预算。
 *
 * 旧值 64：choice 场景要吐完整 JSON 分布（每个选项一个键），选项一多就被截断；
 * 更糟的是思考型判断模型会把 64 token 全烧在 <think> 上，正文为空 → 调用方
 * parseFloat/JSON.parse 拿到空串 → 静默降级，用户看不到任何异常。
 * 256 足够容纳结构化判断输出 + 少量思考冗余，且判断模型是小模型、开销可忽略。
 */
export const JUDGE_DEFAULT_MAX_TOKENS = 256;

/** 判断请求实际使用的输出预算：调用方显式传入优先，否则用默认值。 */
export function resolveJudgeMaxTokens(requested?: number): number {
  return Number.isFinite(requested) && (requested ?? 0) > 0
    ? Math.floor(requested!)
    : JUDGE_DEFAULT_MAX_TOKENS;
}

export interface JudgeCallResult {
  answer: string;
  confidence: number;
  latencyMs: number;
  judgeVersion: string;
}

export interface JudgeCallRequest {
  prompt: string;
  maxTokens?: number;
}

export function getJudgeModel(): string {
  return getSetting("JUDGE_MODEL") ?? DEFAULT_JUDGE_MODEL;
}

export function getJudgePort(): string {
  return getSetting("JUDGE_SERVER_PORT") ?? "0";
}

export function isJudgeAvailable(): boolean {
  const port = getJudgePort();
  return port !== "0" && !!port;
}

export async function callJudgeModel(req: JudgeCallRequest): Promise<JudgeCallResult> {
  const model = getJudgeModel();
  const port = getJudgePort();

  if (!isJudgeAvailable()) {
    throw new Error("判断模型服务未启动");
  }

  const start = Date.now();
  const resp = await fetch(`http://127.0.0.1:${port}/v1/chat/completions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      model,
      messages: [{ role: "user", content: req.prompt }],
      max_tokens: resolveJudgeMaxTokens(req.maxTokens),
      temperature: 0.1,
    }),
  });
  if (!resp.ok) throw new Error(`判断模型返回 ${resp.status}`);
  const data = (await resp.json()) as {
    choices?: { message?: { content?: string } }[];
  };
  // 思考型判断模型可能把草稿塞进 content；调用方直接 parseFloat/JSON.parse，
  // 不剥离会解析失败 → 静默降级。这里统一剥掉再交给调用方。
  const answer = stripThinkContent(data.choices?.[0]?.message?.content ?? "");
  return {
    answer,
    confidence: 0.8,
    latencyMs: Date.now() - start,
    judgeVersion: `${model}@1.0`,
  };
}
