import { getSetting } from "./db/settings";
import { getChatBaseUrl, ensureServerReady, maxOutputTokens } from "./chat";
import { getChatModelLabel, getChatRequestModelId } from "./chat-model";
import { logEvent } from "./app-log";
import { translationLangLabel } from "../shared/translate";
import { estimateTokens } from "../shared/token-estimate";
import {
  safeOutputBudget,
  stripThinkContent,
  createThinkStreamFilter,
} from "../shared/model-output";
import { openAiApiRoot } from "./chat-endpoint";

// ---------------------------------------------------------------------------
// 同传专用翻译模型（Hy-SimulMT / Hy-MT2 等）
//
// 与 translate.ts:runTranslation 的区别：
// - 优先使用 SIMUL_MT_MODEL + SIMUL_MT_BASE_URL（独立于翻译/对话模型，可指向 LM Studio 等）
// - 专为同声传译优化：更短 prompt、更低延迟、流式优先
// - 不入库（同传高频场景）
// ---------------------------------------------------------------------------

/** 同传专用模型配置。 */
export type SimulMtConfig = {
  enabled: boolean;
  model: string;
  baseUrl: string;
  apiKey: string;
};

/** 读取同传专用模型配置。 */
export function getSimulMtConfig(): SimulMtConfig {
  const model = (getSetting("SIMUL_MT_MODEL") || "").trim();
  const baseUrl = (getSetting("SIMUL_MT_BASE_URL") || "").trim();
  const apiKey = (getSetting("SIMUL_MT_API_KEY") || "").trim();
  return { enabled: !!model && !!baseUrl, model, baseUrl, apiKey };
}

/** 同传专用模型是否已配置（或 mock 模式开启）。 */
export function isSimulMtEnabled(): boolean {
  return getSimulMtConfig().enabled || isSimulMtMock();
}

/** Mock 模式是否开启（SIMUL_MT_MOCK=1）。开启时不调用真实 API，返回预设译文。 */
export function isSimulMtMock(): boolean {
  return getSetting("SIMUL_MT_MOCK") === "1";
}

/**
 * Mock 翻译：不调用真实 API，返回预设译文。
 * 用于无 GPU 环境下验证混合方案的路由逻辑。
 * 规则：英文 → 中文预设译文；中文 → 英文预设译文；其他语言对原样返回。
 */
function mockTranslate(text: string, targetLang: string): string {
  const target = targetLang.split("-")[0]!.toLowerCase();
  const hasChinese = /[\u4e00-\u9fff]/.test(text);
  const hasEnglish = /[a-zA-Z]/.test(text);

  if (target === "zh" && hasEnglish && !hasChinese) {
    return `[MOCK] ${text} → 中文翻译：这是一条 mock 译文，用于验证混合方案路由。`;
  }
  if (target === "en" && hasChinese && !hasEnglish) {
    return `[MOCK] ${text} → English translation: this is a mock translation to verify hybrid routing.`;
  }
  return `[MOCK] ${text} → (${targetLang}) mock translation`;
}

/**
 * 解析同传翻译请求要用的 model / base / apiKey。
 * 优先用 SIMUL_MT_* 配置；未配置则回退到翻译专用模型 / 对话模型。
 */
async function resolveEndpoint(): Promise<
  | { ok: true; model: string; base: string; apiKey: string; label: string }
  | { ok: false; error: string }
> {
  const cfg = getSimulMtConfig();
  if (cfg.enabled) {
    return {
      ok: true,
      model: cfg.model,
      base: cfg.baseUrl.replace(/\/+$/, ""),
      apiKey: cfg.apiKey,
      label: cfg.model,
    };
  }

  // 回退：翻译专用模型或对话模型
  const translateRef = (getSetting("TRANSLATE_MODEL_REF") || "").trim();
  if (translateRef) {
    // 翻译专用模型有自己的实例，但这里不重复 ensureTranslateModelReady 的复杂逻辑，
    // 直接走对话模型路径（同传场景下翻译专用模型和对话模型通常相同）
  }

  const model = getChatRequestModelId();
  const base = getChatBaseUrl();
  if (!model || !base) {
    return { ok: false, error: !model ? "未配置同传翻译模型" : "未配置推理服务器" };
  }

  if (getSetting("SERVER_MODE") === "local") {
    const ready = await ensureServerReady();
    if (!ready.ok) return { ok: false, error: ready.error || "推理服务器未就绪" };
  }

  const apiKey = (getSetting("VLLM_API_KEY") || "").trim();
  return { ok: true, model, base, apiKey, label: getChatModelLabel() || model };
}

/** 检测是否为 interleave 同传模型（如 Hy-SimulMT-30B-Interleave）。
 *  这类模型输出原文+译文交替，需纯源文本输入 + 后处理提取译文。 */
export function isInterleaveModel(modelName: string): boolean {
  const n = (modelName ?? "").toLowerCase();
  return n.includes("simulmt") && n.includes("interleave");
}

/** 从 interleave 模型输出中提取译文（去掉开头的原文重复）。 */
export function stripInterleaveEcho(output: string, source: string): string {
  if (source && output.startsWith(source)) return output.slice(source.length);
  return output;
}

/**
 * 流式 echo 剥离的单步状态机。
 *
 * 只要已收到的正文仍是原文的前缀，就继续吞（可能还在逐字 echo）；一旦出现第一个
 * 不匹配的字符，echo 已结束，立刻把整段作为译文推送。
 * 旧实现用 `pending.length >= text.length` 判断 echo 结束：长英文→短中文或模型
 * 直接输出译文时，pending 永远达不到原文长度，整个流 `onDelta` 一次都不触发。
 */
export function streamEchoStep(
  pendingBefore: string,
  body: string,
  source: string,
  echoDone: boolean,
): { pending: string; echoDone: boolean; delta: string } {
  if (!body) return { pending: pendingBefore, echoDone, delta: "" };
  if (echoDone) return { pending: "", echoDone: true, delta: body };
  const pending = pendingBefore + body;
  if (source.startsWith(pending)) return { pending, echoDone: false, delta: "" };
  return {
    pending: "",
    echoDone: true,
    delta: pending.startsWith(source) ? pending.slice(source.length) : pending,
  };
}

/** 流结束时残留的 pending：可能只 echo 完原文、还没吐译文，此时没有可推送内容。 */
export function streamEchoFlush(pending: string, source: string): string {
  if (!pending) return "";
  return pending.startsWith(source) ? pending.slice(source.length) : pending;
}

/** 构造翻译 prompt。Hy-MT 系列模型对简洁指令响应最佳。
 *  interleave 模型（Hy-SimulMT-Interleave）需纯源文本输入，不加 system 指令。 */
function buildTranslationPrompt(
  text: string,
  sourceLang: string,
  targetLang: string,
  interleave: boolean,
): {
  system: string;
  user: string;
} {
  if (interleave) {
    const targetLabel = translationLangLabel(targetLang);
    return { system: `Translate to ${targetLabel}.`, user: text };
  }

  const targetLabel = translationLangLabel(targetLang);
  const sourceLabel = sourceLang && sourceLang !== "auto" ? translationLangLabel(sourceLang) : null;

  const system = sourceLabel
    ? `You are a professional translation engine. Translate the following text from ${sourceLabel} to ${targetLabel}. Output only the translation, no explanations.`
    : `You are a professional translation engine. Translate the following text to ${targetLabel}. Output only the translation, no explanations.`;

  return { system, user: text };
}

/**
 * 同传翻译（非流式）：返回完整译文。
 * 用于端句翻译等需要完整结果的场景。
 */
export async function runSimulMtTranslation(params: {
  text: string;
  sourceLang?: string;
  targetLang: string;
  signal?: AbortSignal;
}): Promise<{ text?: string; error?: string }> {
  const text = (params.text ?? "").trim();
  if (!text) return { error: "待翻译文本不能为空" };
  if (!params.targetLang) return { error: "未指定目标语言" };

  if (isSimulMtMock()) {
    return { text: mockTranslate(text, params.targetLang) };
  }

  const endpoint = await resolveEndpoint();
  if (!endpoint.ok) return { error: endpoint.error };

  const interleave = isInterleaveModel(endpoint.model);
  const { system, user } = buildTranslationPrompt(
    text,
    params.sourceLang ?? "auto",
    params.targetLang,
    interleave,
  );

  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (endpoint.apiKey && endpoint.apiKey !== "EMPTY") {
    headers.Authorization = `Bearer ${endpoint.apiKey}`;
  }

  const inputTokens = estimateTokens(system + user);
  const ctxSize = Number(getSetting("SERVER_CTX_SIZE")) || 32768;
  // 旧写法 max(512, ctx-input) 会在输入接近窗口时把上限抬过窗口 → 400；
  // 剩余空间是硬上限，下限只托底期望值（2 倍输入冗余覆盖译文扩展 + 思考）。
  const budget = safeOutputBudget({
    contextWindow: ctxSize,
    inputTokens,
    desired: Math.max(maxOutputTokens(), inputTokens * 2),
    floor: 256,
  });
  if (!budget.enough) return { error: `输入约 ${inputTokens} tokens，模型窗口不足，无法容纳译文` };

  try {
    const res = await fetch(`${openAiApiRoot(endpoint.base)}/chat/completions`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        model: endpoint.model,
        messages: [
          { role: "system", content: system },
          { role: "user", content: user },
        ],
        max_tokens: budget.maxTokens,
        temperature: 0.3,
        stream: true,
      }),
      timeout: false,
      signal: params.signal ?? AbortSignal.timeout(120_000),
    } as RequestInit);

    if (!res.ok) {
      const errBody = await res.text().catch(() => "");
      return { error: `翻译请求失败 (HTTP ${res.status}): ${errBody.slice(0, 200)}` };
    }

    // 聚合流式响应
    let result = "";
    const reader = res.body?.getReader();
    if (!reader) return { error: "无响应体" };
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() ?? "";
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed.startsWith("data: ")) continue;
        const data = trimmed.slice(6);
        if (data === "[DONE]") continue;
        try {
          const chunk = JSON.parse(data);
          const delta = chunk?.choices?.[0]?.delta?.content;
          if (delta) result += delta;
        } catch {
          /* skip */
        }
      }
    }

    // 先剥思考段再剥 interleave echo：思考内容可能把原文 echo 包在中间。
    // stripThinkContent 同时处理未闭合 <think>（思考吃满预算 → 空译文 → 明确报错）。
    result = stripThinkContent(result);
    if (interleave) result = stripInterleaveEcho(result, text);
    if (!result.trim()) return { error: "模型返回空译文" };
    return { text: result.trim() };
  } catch (e) {
    if ((e as Error).name === "AbortError") return { error: "翻译已取消" };
    logEvent({
      level: "warn",
      source: "tts",
      event: "simul-mt.translate_failed",
      message: `同传翻译失败：${e instanceof Error ? e.message : String(e)}`,
    });
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * 同传翻译（流式）：逐 token 回调，用于实时显示译文。
 * 这是同声传译的核心——译文逐 token 流出，用户无需等待完整翻译。
 */
export async function streamSimulMtTranslation(params: {
  text: string;
  sourceLang?: string;
  targetLang: string;
  onDelta: (delta: string) => void;
  signal?: AbortSignal;
}): Promise<{ text?: string; error?: string }> {
  const text = (params.text ?? "").trim();
  if (!text) return { error: "待翻译文本不能为空" };
  if (!params.targetLang) return { error: "未指定目标语言" };

  if (isSimulMtMock()) {
    const mockResult = mockTranslate(text, params.targetLang);
    const tokens = mockResult.match(/[\s\S]{1,4}/g) ?? [mockResult];
    for (const t of tokens) params.onDelta(t);
    return { text: mockResult };
  }

  const endpoint = await resolveEndpoint();
  if (!endpoint.ok) return { error: endpoint.error };

  const interleave = isInterleaveModel(endpoint.model);
  const { system, user } = buildTranslationPrompt(
    text,
    params.sourceLang ?? "auto",
    params.targetLang,
    interleave,
  );

  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (endpoint.apiKey && endpoint.apiKey !== "EMPTY") {
    headers.Authorization = `Bearer ${endpoint.apiKey}`;
  }

  const inputTokens = estimateTokens(system + user);
  const ctxSize = Number(getSetting("SERVER_CTX_SIZE")) || 32768;
  // 旧写法 max(512, ctx-input) 会在输入接近窗口时把上限抬过窗口 → 400；
  // 剩余空间是硬上限，下限只托底期望值（2 倍输入冗余覆盖译文扩展 + 思考）。
  const budget = safeOutputBudget({
    contextWindow: ctxSize,
    inputTokens,
    desired: Math.max(maxOutputTokens(), inputTokens * 2),
    floor: 256,
  });
  if (!budget.enough) return { error: `输入约 ${inputTokens} tokens，模型窗口不足，无法容纳译文` };

  try {
    const res = await fetch(`${openAiApiRoot(endpoint.base)}/chat/completions`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        model: endpoint.model,
        messages: [
          { role: "system", content: system },
          { role: "user", content: user },
        ],
        max_tokens: budget.maxTokens,
        temperature: 0.3,
        stream: true,
      }),
      timeout: false,
      signal: params.signal ?? AbortSignal.timeout(120_000),
    } as RequestInit);

    if (!res.ok) {
      const errBody = await res.text().catch(() => "");
      return { error: `翻译请求失败 (HTTP ${res.status}): ${errBody.slice(0, 200)}` };
    }

    let result = "";
    let pending = "";
    let echoDone = !interleave;
    // 思考段必须在推送前挡掉：用户看到的是实时译文，不能让「让我想想…」漏出去。
    // 过滤后的正文片段进入 handleBody，再做 interleave echo 剥离与 onDelta。
    const handleBody = (body: string) => {
      if (!body) return;
      result += body;
      const step = streamEchoStep(pending, body, text, echoDone);
      pending = step.pending;
      echoDone = step.echoDone;
      if (step.delta) params.onDelta(step.delta);
    };
    const thinkFilter = createThinkStreamFilter(handleBody);
    const reader = res.body?.getReader();
    if (!reader) return { error: "无响应体" };
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() ?? "";
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed.startsWith("data: ")) continue;
        const data = trimmed.slice(6);
        if (data === "[DONE]") continue;
        try {
          const chunk = JSON.parse(data);
          const delta = chunk?.choices?.[0]?.delta?.content;
          if (delta) thinkFilter.push(delta);
        } catch {
          /* skip */
        }
      }
    }
    thinkFilter.flush();
    // echo 只吐了一半就结束流（或只 echo 没译文）：残留仍是原文前缀时不算译文，
    // 其余情况必须补推，否则短译文场景下用户一个实时字都看不到。
    if (!echoDone && pending) {
      const tail = streamEchoFlush(pending, text);
      echoDone = true;
      pending = "";
      if (tail) params.onDelta(tail);
    }

    // result 已是剥过思考的正文；未闭合 <think> 会留下残留（pending 未 flush 出去），
    // 再兜一次 stripThinkContent，确保返回值与推送内容一致。
    const trimmedResult = stripThinkContent(result).trim();
    if (!trimmedResult) return { error: "模型返回空译文（可能思考内容占满了输出）" };
    return { text: trimmedResult };
  } catch (e) {
    if ((e as Error).name === "AbortError") return { error: "翻译已取消" };
    logEvent({
      level: "warn",
      source: "tts",
      event: "simul-mt.stream_failed",
      message: `同传流式翻译失败：${e instanceof Error ? e.message : String(e)}`,
    });
    return { error: e instanceof Error ? e.message : String(e) };
  }
}

/** 检测同传专用模型是否可用（preflight）。 */
export async function simulMtPreflight(): Promise<{
  available: boolean;
  detail: string;
  label: string;
}> {
  if (isSimulMtMock()) {
    return {
      available: true,
      detail: "Mock 模式：不调用真实 API，返回预设译文",
      label: "mock-simulmt",
    };
  }
  const cfg = getSimulMtConfig();
  if (cfg.enabled) {
    try {
      const res = await fetch(`${openAiApiRoot(cfg.baseUrl)}/models`, {
        signal: AbortSignal.timeout(5_000),
      });
      if (res.ok) {
        const data = await res.json().catch(() => null);
        const models: string[] = data?.data?.map((m: { id: string }) => m.id) ?? [];
        const found = models.includes(cfg.model);
        return {
          available: found,
          detail: found
            ? `同传专用模型：${cfg.model}（${cfg.baseUrl}）`
            : `服务器 ${cfg.baseUrl} 未加载模型 ${cfg.model}，可用：${models.slice(0, 5).join(", ")}`,
          label: cfg.model,
        };
      }
      return {
        available: false,
        detail: `同传模型服务器 ${cfg.baseUrl} 不可达 (HTTP ${res.status})`,
        label: cfg.model,
      };
    } catch (e) {
      return {
        available: false,
        detail: `同传模型服务器连接失败：${e instanceof Error ? e.message : String(e)}`,
        label: cfg.model,
      };
    }
  }

  // 回退到对话模型
  const label = getChatModelLabel();
  const base = getChatBaseUrl();
  return {
    available: !!label && !!base,
    detail: label ? `跟随对话模型：${label}` : "未配置，将使用对话模型",
    label: label || "",
  };
}
