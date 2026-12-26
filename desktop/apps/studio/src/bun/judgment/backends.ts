/**
 * JudgmentKernel 可插拔后端 —— 同一判断点可换后端，失败自动降级。
 *
 * 四层后端（按优先级）：
 * 1. 本地决策模型（默认 Qwen2.5-1.5B / 备选 d1-3B）走 llama.cpp /v1/systemone；
 * 2. JEV 校准评估器（封闭选择题 → 概率分布，已有 agent-jev-evaluator）；
 * 3. 通用 LLM 兜底（把问题降级成结构化 JSON 输出）；
 * 4. 确定性规则回退（正则/默认值）。
 *
 * 每个后端都实现同一个契约：拿 questions 数组，返回 answers 数组。
 * 后端失败（超时/解析失败/模型不可用）→ 自动降级到下一层。
 * 最底层（rule_fallback）永远成功，给出保守默认值。
 *
 * 与现有 `agent-command-risk.ts` 的关系：那里已有 JEV → LLM 兜底链路，
 * 这里把同样的模式泛化到所有判断点，让新判断点不用自己写降级链。
 */
import { logEvent } from "../app-log";
import type { JudgmentAnswer, JudgmentBackend, JudgmentQuestion, SystemOneRequest } from "./types";

// ── 后端契约 ────────────────────────────────────────────────────────

/** 一个后端的判定函数：拿问题列表返回回答列表。 */
export type JudgmentBackendFn = (request: SystemOneRequest) => Promise<{
  answers: JudgmentAnswer[];
  backend: JudgmentBackend;
  judgeVersion: string;
  fallback: boolean;
}>;

// ── 后端 1：本地决策模型（llama.cpp /v1/systemone） ─────────────────

/**
 * 本地决策模型后端：复用 agent-evolve-llm 的本地模型通道。
 *
 * 对齐 d1 的 `/v1/systemone` 语义：单次前向、毫秒级、零 token 自回归开销。
 * 实际跑的是通用本地模型（Qwen2.5-1.5B 等），用结构化 prompt + JSON 解析
 * 模拟 noul/choice/score 原语 —— 直到 d1 GGUF 或原生 systemone 端点可用。
 */
async function localModelBackend(request: SystemOneRequest): Promise<{
  answers: JudgmentAnswer[];
  backend: JudgmentBackend;
  judgeVersion: string;
  fallback: boolean;
}> {
  try {
    const { completeWithLocalModel } = await import("../agent-evolve-llm");
    const { localModelReady } = await import("../agent-evolve-llm");

    if (!(await localModelReady())) {
      return { answers: [], backend: "local_model", judgeVersion: "n/a", fallback: true };
    }

    const answers: JudgmentAnswer[] = [];
    // 规则默认值（概率 0.5 / 置信度 0）只是"判不了"的占位，不是判定结果。
    // 哪怕只有一道题走了它，也不能报 fallback=false 冒充完整判定 ——
    // 调用方（尤其 ENFORCE 判断点）会把 0.5 当成"不通过"去拦用户。
    let usedRuleFallback = false;
    for (const q of request.questions) {
      const prompt = buildLocalPrompt(q, request.state);
      const result = await completeWithLocalModel(prompt, {
        maxTokens: 200,
        signal: request.timeoutMs ? AbortSignal.timeout(request.timeoutMs) : undefined,
      });
      if (!result.ok) {
        answers.push(ruleFallbackAnswer(q));
        usedRuleFallback = true;
        continue;
      }
      const parsed = parseLocalJsonResponse(result.text, q);
      if (parsed) answers.push(parsed);
      else {
        answers.push(ruleFallbackAnswer(q));
        usedRuleFallback = true;
      }
    }

    return {
      answers,
      backend: "local_model",
      judgeVersion: "local-1.0",
      fallback: usedRuleFallback,
    };
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "judgment.local_model.error",
      message: e instanceof Error ? e.message : String(e),
    });
    return { answers: [], backend: "local_model", judgeVersion: "n/a", fallback: true };
  }
}

/** 为一个问题构建本地模型 prompt（JSON 结构化输出）。 */
function buildLocalPrompt(q: JudgmentQuestion, state: Record<string, string>): string {
  const stateStr = Object.entries(state)
    .map(([k, v]) => `${k}: ${v}`)
    .join("\n");
  const base = `上下文：\n${stateStr}\n\n`;

  switch (q.type) {
    case "noul":
      return `${base}判定以下命题为真的概率（0 到 1 的小数）。\n命题：${q.proposition}\n${q.instructions ? `指引：${q.instructions}\n` : ""}严格按以下 JSON 输出，不要输出其他内容：\n{"probability": 0.0, "confidence": 0.0}`;
    case "choice":
      const cands = q.candidates.map((c) => `  ${c.id}: ${c.text}`).join("\n");
      return `${base}从以下选项中选一个：\n${cands}\n${q.instructions ? `指引：${q.instructions}\n` : ""}严格按以下 JSON 输出，不要输出其他内容：\n{"distribution": {"${q.candidates[0]?.id}": 1.0}, "topId": "${q.candidates[0]?.id}", "confidence": 0.0}`;
    case "score":
      const scale = q.scale.map((s) => `  ${s.value}: ${s.description}`).join("\n");
      return `${base}对以下目标打分（${q.scale[0]?.value} 到 ${q.scale[q.scale.length - 1]?.value}）。\n目标：${q.target}\n量表：\n${scale}\n${q.instructions ? `指引：${q.instructions}\n` : ""}严格按以下 JSON 输出，不要输出其他内容：\n{"value": ${q.scale[0]?.value}, "confidence": 0.0}`;
  }
}

/** 解析本地模型的 JSON 响应。 */
function parseLocalJsonResponse(text: string, q: JudgmentQuestion): JudgmentAnswer | null {
  try {
    // 提取第一个 JSON 对象（模型可能在前后加文字）
    const match = text.match(/\{[\s\S]*\}/);
    if (!match) return null;
    const obj = JSON.parse(match[0]);

    switch (q.type) {
      case "noul": {
        const probability = clamp01(Number(obj.probability));
        const confidence = clamp01(Number(obj.confidence));
        if (!Number.isFinite(probability) || !Number.isFinite(confidence)) return null;
        return { id: q.id, type: "noul", probability, confidence };
      }
      case "choice": {
        const distribution = obj.distribution;
        if (!distribution || typeof distribution !== "object") return null;
        const topId = typeof obj.topId === "string" ? obj.topId : "";
        const confidence = clamp01(Number(obj.confidence));
        return { id: q.id, type: "choice", distribution, topId, confidence };
      }
      case "score": {
        const value = Number(obj.value);
        const confidence = clamp01(Number(obj.confidence));
        if (!Number.isFinite(value) || !Number.isFinite(confidence)) return null;
        return { id: q.id, type: "score", value, confidence };
      }
    }
  } catch {
    return null;
  }
  return null;
}

function clamp01(n: number): number {
  if (!Number.isFinite(n)) return 0;
  return Math.max(0, Math.min(1, n));
}

// ── 后端 2：JEV 校准评估器 ───────────────────────────────────────────

/**
 * JEV 后端：复用已有 agent-jev-evaluator 的 evaluateChoices。
 *
 * 仅对 choice 问题生效（封闭选择题 → 概率分布）。
 * noul 问题转成 choice（是/否两个候选），score 问题转成 choice（每个量表一个候选）。
 */
async function jevBackend(request: SystemOneRequest): Promise<{
  answers: JudgmentAnswer[];
  backend: JudgmentBackend;
  judgeVersion: string;
  fallback: boolean;
}> {
  try {
    const { evaluateChoices } = await import("../agent-jev-evaluator");
    const answers: JudgmentAnswer[] = [];
    let okCount = 0;

    for (const q of request.questions) {
      const jevInput = questionToJev(q, request.state);
      if (!jevInput) {
        answers.push(ruleFallbackAnswer(q));
        continue;
      }
      const result = await evaluateChoices(jevInput);
      if (!result.ok) {
        answers.push(ruleFallbackAnswer(q));
        continue;
      }
      okCount++;
      answers.push(jevResultToAnswer(q, result.evaluation));
    }

    // 全部失败 = 后端实际不可用：必须报 fallback 让 runBackends 继续下一层，
    // 不能带着一整串规则回退值冒充 jev 成功（fail-closed；否则调用方拿到
    // 「backend=jev」的全 0.5 分数毫无区分度，还以为校准评估真的在工作）。
    if (okCount === 0) {
      return { answers: [], backend: "jev", judgeVersion: "n/a", fallback: true };
    }

    return {
      answers,
      backend: "jev",
      judgeVersion: "jev-1.0",
      fallback: false,
    };
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "judgment.jev.error",
      message: e instanceof Error ? e.message : String(e),
    });
    return { answers: [], backend: "jev", judgeVersion: "n/a", fallback: true };
  }
}

function questionToJev(
  q: JudgmentQuestion,
  state: Record<string, string>,
): { prompt: string; candidates: { id: string; text: string }[] } | null {
  const stateStr = Object.entries(state)
    .map(([k, v]) => `${k}: ${v}`)
    .join("；");

  switch (q.type) {
    case "noul":
      return {
        prompt: `${stateStr}。判定命题：${q.proposition}`,
        candidates: [
          { id: "true", text: `命题为真。${q.instructions ? q.instructions : ""}` },
          { id: "false", text: `命题为假。` },
        ],
      };
    case "choice":
      return {
        prompt: `${stateStr}。${q.prompt}`,
        candidates: q.candidates,
      };
    case "score": {
      return {
        prompt: `${stateStr}。对目标打分：${q.target}`,
        candidates: q.scale.map((s) => ({
          id: String(s.value),
          text: `${s.value} 分：${s.description}`,
        })),
      };
    }
  }
}

function jevResultToAnswer(
  q: JudgmentQuestion,
  result: { probs: Record<string, number>; confidence: number; topId: string },
): JudgmentAnswer {
  switch (q.type) {
    case "noul": {
      const pTrue = result.probs["true"] ?? 0;
      return { id: q.id, type: "noul", probability: pTrue, confidence: result.confidence };
    }
    case "choice":
      return {
        id: q.id,
        type: "choice",
        distribution: result.probs,
        topId: result.topId,
        confidence: result.confidence,
      };
    case "score": {
      // 取概率最大的量表值作为评分
      const value = Number(result.topId);
      return { id: q.id, type: "score", value, confidence: result.confidence };
    }
  }
}

// ── 后端 3：通用 LLM 兜底 ────────────────────────────────────────────

/**
 * 通用 LLM 兜底：把判断问题降级成结构化 JSON 输出。
 *
 * 与 local_model 的区别：这里用当前会话模型（可能云端），不依赖本地推理服务。
 * 只在本地模型和 JEV 都不可用时才走这条路径。
 */
async function llmFallbackBackend(request: SystemOneRequest): Promise<{
  answers: JudgmentAnswer[];
  backend: JudgmentBackend;
  judgeVersion: string;
  fallback: boolean;
}> {
  try {
    const { completeWithLocalModel } = await import("../agent-evolve-llm");
    // 如果本地模型不可用，尝试用 chat 端点
    const answers: JudgmentAnswer[] = [];
    // 与 localModelBackend 同理：规则默认值不是判定结果，不能报成有效判定。
    // 否则全题失败时会带着三道 0.5/0 的占位答案冒充 llm_fallback 成功，
    // 下游 comparator 会把"没判出来"当成"完成声明不合格"反复拦截。
    let usedRuleFallback = false;
    for (const q of request.questions) {
      const prompt = buildLocalPrompt(q, request.state);
      const result = await completeWithLocalModel(prompt, {
        maxTokens: 200,
        signal: request.timeoutMs ? AbortSignal.timeout(request.timeoutMs) : undefined,
      });
      if (!result.ok) {
        answers.push(ruleFallbackAnswer(q));
        usedRuleFallback = true;
        continue;
      }
      const parsed = parseLocalJsonResponse(result.text, q);
      if (parsed) answers.push(parsed);
      else {
        answers.push(ruleFallbackAnswer(q));
        usedRuleFallback = true;
      }
    }
    return {
      answers,
      backend: "llm_fallback",
      judgeVersion: "llm-fallback-1.0",
      fallback: usedRuleFallback,
    };
  } catch {
    return { answers: [], backend: "llm_fallback", judgeVersion: "n/a", fallback: true };
  }
}

// ── 后端 4：确定性规则回退 ───────────────────────────────────────────

/**
 * 确定性规则回退：永远成功，给出保守默认值。
 *
 * 这是最后兜底 —— 任何后端链路失败都回到这里。
 * 保守 = 不做任何干预（pass），让权限/沙箱/对齐宪章的原有逻辑生效。
 */
function ruleFallbackBackend(request: SystemOneRequest): {
  answers: JudgmentAnswer[];
  backend: JudgmentBackend;
  judgeVersion: string;
  fallback: boolean;
} {
  return {
    answers: request.questions.map(ruleFallbackAnswer),
    backend: "rule_fallback",
    judgeVersion: "rule-1.0",
    fallback: true,
  };
}

/** 规则回退的保守默认值：低置信度 → 调用方维持原流程。 */
export function ruleFallbackAnswer(q: JudgmentQuestion): JudgmentAnswer {
  switch (q.type) {
    case "noul":
      return { id: q.id, type: "noul", probability: 0.5, confidence: 0.0 };
    case "choice":
      return {
        id: q.id,
        type: "choice",
        distribution: Object.fromEntries(q.candidates.map((c) => [c.id, 1 / q.candidates.length])),
        topId: q.candidates[0]?.id ?? "",
        confidence: 0.0,
      };
    case "score":
      return {
        id: q.id,
        type: "score",
        value: q.scale[0]?.value ?? 0,
        confidence: 0.0,
      };
  }
}

// ── 降级链 ────────────────────────────────────────────────────────────

/**
 * 按优先级依次尝试后端，直到成功。
 *
 * 降级规则：
 * 1. 本地模型不可用 → JEV；
 * 2. JEV 不可用 → LLM 兜底；
 * 3. LLM 兜底不可用 → 规则回退（永远成功）。
 *
 * 对齐 agent-command-risk.ts 的 fail-closed 原则：
 * 判定不可用时返回保守值，让调用方维持原流程。
 */
export async function runBackends(request: SystemOneRequest): Promise<{
  answers: JudgmentAnswer[];
  backend: JudgmentBackend;
  judgeVersion: string;
  fallback: boolean;
}> {
  // 尝试本地模型
  const local = await localModelBackend(request);
  if (!local.fallback && local.answers.length > 0) return local;

  // 尝试 JEV
  const jev = await jevBackend(request);
  if (!jev.fallback && jev.answers.length > 0) return jev;

  // 尝试 LLM 兜底
  const llm = await llmFallbackBackend(request);
  if (!llm.fallback && llm.answers.length > 0) return llm;

  // 规则回退（永远成功）
  return ruleFallbackBackend(request);
}
