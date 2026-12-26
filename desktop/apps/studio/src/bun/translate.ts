import { eq, desc } from "drizzle-orm";
import { db } from "./db";
import { translationRecords } from "./db/schema";
import { getSetting } from "./db/settings";
import { getChatModelLabel, getChatRequestModelId } from "./chat-model";
import { resolveCloudProvider } from "./cloud-providers";
import { ensureServerReady, getChatBaseUrl, maxOutputTokens } from "./chat";
import * as Served from "./model-servers";
import { logEvent } from "./app-log";
import { recordUsage } from "./stats";
import { currentUpstream, providerLabelFor, recordUsageEvent } from "./usage";
import { estimateTokens } from "../shared/token-estimate";
import { safeOutputBudget, stripThinkContent } from "../shared/model-output";
import { modelNameFromRef } from "../shared/modelscope";
import { translationLangLabel } from "../shared/translate";
import { getChunkTokenBudget } from "./translate-chunk-budget-detector";
import { DEFAULT_CHUNK_TOKEN_BUDGET } from "./translate-chunk-budget-detector";

export type TranslationRecordRow = {
  id: number;
  sourceLang: string;
  targetLang: string;
  text: string;
  result: string | null;
  model: string | null;
  createdAt: number;
};

/** 谷歌「浏览器同款」免费翻译接口（gtx）。走代理与否由全局设置决定（见 bun/proxy.ts）。 */
async function googleTranslate(
  text: string,
  sourceLang: string,
  targetLang: string,
): Promise<string> {
  const body = new URLSearchParams({
    client: "gtx",
    sl: sourceLang === "auto" ? "auto" : sourceLang,
    tl: targetLang,
    dt: "t",
    q: text,
  });
  const res = await fetch("https://translate.googleapis.com/translate_a/single", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: body.toString(),
    signal: AbortSignal.timeout(30_000),
  });
  if (!res.ok) throw new Error(`谷歌翻译请求失败 (HTTP ${res.status})`);
  const raw = await res.text();
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    // 个别响应里会出现字面量 undefined（非合法 JSON），替换后再解析；
    // 若替换后仍解析失败，包一层带预览的错误，便于诊断上游响应异常。
    try {
      data = JSON.parse(raw.replace(/\bundefined\b/g, "null"));
    } catch (e) {
      throw new Error(
        `谷歌翻译响应不是合法 JSON：${e instanceof Error ? e.message : String(e)}（片段：${raw.slice(0, 200)}）`,
      );
    }
  }
  const segments = (Array.isArray(data) ? (data as unknown[])[0] : undefined) as
    | unknown[]
    | undefined;
  if (!Array.isArray(segments) || segments.length === 0) {
    throw new Error("谷歌翻译响应格式异常");
  }
  const out = segments.map((s) => (Array.isArray(s) ? String(s[0] ?? "") : "")).join("");
  if (!out.trim()) throw new Error("谷歌翻译未返回译文");
  return out;
}

/**
 * 翻译专用模型的实例就位：定位已启动实例（servedIdForTarget 归一化路径 / repo id），
 * 没有（或上次失败）就后台拉起一个 —— **不设为活动实例**，那是聊天 / Agent 的槽位，
 * 翻译不该把用户正在用的模型顶掉。返回请求要用的端点与模型 id。
 */
async function ensureTranslateModelReady(
  ref: string,
): Promise<
  { ok: true; base: string; model: string; label: string } | { ok: false; error: string }
> {
  const locate = () => {
    const id = Served.servedIdForTarget(ref);
    return id ? Served.getServedModel(id) : undefined;
  };

  let served = locate();
  if (!served || served.status !== "running") {
    // startServedModel 幂等：在跑直接返回，上次失败清掉重来。
    const res = await Served.startServedModel({ model: ref });
    if (!res.ok || !res.model) {
      const error = res.error || "翻译模型启动失败";
      logEvent({
        level: "error",
        source: "translate",
        event: "translate_model.start_failed",
        message: error,
        detail: { modelRef: ref },
      });
      return { ok: false, error };
    }
    served = res.model;
  }

  // 起实例是异步的（权重加载几分钟都有可能）：轮询到 running，超时对齐聊天的 180s。
  const deadline = Date.now() + 180_000;
  while (Date.now() < deadline) {
    const cur = locate();
    if (!cur) return { ok: false, error: "翻译模型实例已停止，请重试" };
    if (cur.status === "running") {
      // endpoint 含 /v1；调用方按 `${base}/v1/chat/completions` 拼。
      return {
        ok: true,
        base: cur.endpoint.replace(/\/v1$/, ""),
        model: cur.servedName,
        label: cur.label || modelNameFromRef(cur.servedName, cur.modelRef),
      };
    }
    if (cur.status === "error") {
      const error = cur.error || "翻译模型启动失败";
      logEvent({
        level: "error",
        source: "translate",
        event: "translate_model.start_failed",
        message: error,
        detail: { modelRef: ref },
      });
      return { ok: false, error };
    }
    await Bun.sleep(500);
  }
  return { ok: false, error: "翻译模型启动超时（180 秒），可稍后重试或先在控制台启动它" };
}

/**
 * 翻译一段文本，返回译文并把结果写入历史记录。
 * engine 为 "model" 时，按「默认模型」页的选择依次解析：
 * 1. 本地专用模型（TRANSLATE_MODEL_REF）→ 独占一个推理实例（没启动就后台拉起，
 *    不抢对话槽位）；
 * 2. 云端专用模型（TRANSLATE_PROVIDER_ID + TRANSLATE_MODEL）→ 走该厂商的
 *    OpenAI 兼容接口，与 SERVER_MODE 无关；
 * 3. 两者都没配 → 跟随当前对话模型（本地模式下服务器未就绪会自动启动并等待）。
 * engine 为 "google" 时走谷歌浏览器同款免费接口，不依赖本地模型。
 */
export async function runTranslation(params: {
  text: string;
  sourceLang?: string;
  targetLang: string;
  engine?: "model" | "google";
  /** false 时仅翻译不入库（同传等高频场景，避免刷爆历史记录）。 */
  save?: boolean;
}): Promise<{ text?: string; id?: number; error?: string }> {
  const text = (params.text ?? "").trim();
  if (!text) return { error: "待翻译文本不能为空" };
  if (!params.targetLang) return { error: "未指定目标语言" };

  if (params.engine === "google") {
    try {
      const content = await googleTranslate(text, params.sourceLang ?? "auto", params.targetLang);
      if (params.save === false) return { text: content };
      const record = db
        .insert(translationRecords)
        .values({
          sourceLang: params.sourceLang ?? "auto",
          targetLang: params.targetLang,
          text,
          result: content,
          model: "Google Translate",
        })
        .returning()
        .get();
      return { text: content, id: record.id };
    } catch (e) {
      return { error: e instanceof Error ? e.message : String(e) };
    }
  }

  // 请求里填本地服务器认的 id（MLX 是绝对路径）；记录与展示仍用服务名。
  let model: string;
  let modelLabel: string;
  let base: string;
  // 云端专用翻译与本地模式并存（主脑跑本地、翻译走云）：鉴权 / 用量都按这一路记。
  let usingCloud = false;
  let cloudApiKey = "";
  let cloudProviderName = "";

  // 翻译专用本地模型（「默认模型」页可配）：独立于对话槽位 —— 定位/拉起自己的实例，
  // 不切换聊天正在用的模型，两边的请求各打各的端口。
  const translateRef = (getSetting("TRANSLATE_MODEL_REF") || "").trim();
  const translateProviderId = (getSetting("TRANSLATE_PROVIDER_ID") || "").trim();
  const translateModel = (getSetting("TRANSLATE_MODEL") || "").trim();
  if (translateRef) {
    const ready = await ensureTranslateModelReady(translateRef);
    if (!ready.ok) return { error: ready.error };
    model = ready.model;
    modelLabel = ready.label;
    base = ready.base;
  } else if (translateProviderId && translateModel) {
    const provider = resolveCloudProvider(translateProviderId);
    if (!provider) {
      return { error: "翻译云模型服务商不可用（已删除或 Key 过期）" };
    }
    if (!provider.baseUrl.trim()) return { error: "翻译云模型服务商未配置地址" };
    usingCloud = true;
    cloudApiKey = provider.apiKey.trim();
    cloudProviderName = provider.name;
    // 下游统一拼 `${base}/v1/chat/completions`，这里先把厂商地址末尾的 /v1 去掉。
    base = provider.baseUrl.replace(/\/v1\/?$/, "").replace(/\/+$/, "");
    model = translateModel;
    modelLabel = provider.models.find((m) => m.id === translateModel)?.name || translateModel;
  } else {
    model = getChatRequestModelId();
    modelLabel = getChatModelLabel() || model;
    base = getChatBaseUrl();
    if (!model || !base) {
      return { error: !model ? "未配置模型" : "未配置推理服务器" };
    }

    if (getSetting("SERVER_MODE") === "local") {
      const ready = await ensureServerReady();
      if (!ready.ok) return { error: ready.error || "推理服务器未就绪" };
    }
  }

  const sourceLabel =
    params.sourceLang && params.sourceLang !== "auto"
      ? translationLangLabel(params.sourceLang)
      : "自动检测";
  const targetLabel = translationLangLabel(params.targetLang);

  const instruction =
    `你是专业的翻译引擎。请把下面的内容从「${sourceLabel}」翻译成「${targetLabel}」。` +
    `只输出译文本身，不要输出任何解释、注释或原文。` +
    `遇到代码、专有名词、人名地名或无法翻译的内容时，请原样保留。`;

  const apiKey = usingCloud ? cloudApiKey : getSetting("VLLM_API_KEY");
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (apiKey && apiKey !== "EMPTY") headers.Authorization = `Bearer ${apiKey}`;

  // 译文 max_tokens：3 倍输入冗余覆盖译文扩展 + 思考，但必须受「上下文 - 输入」硬约束。
  // 旧写法 max(512, ctx-input) 在输入接近窗口时会把上限抬过窗口 → 服务端 400；
  // 统一走 safeOutputBudget：下限只托底期望值，剩余空间是硬上限。
  const inputTokens = estimateTokens(instruction + text);
  const ctxSize = Number(getSetting("SERVER_CTX_SIZE")) || 32768;
  const budget = safeOutputBudget({
    contextWindow: ctxSize,
    inputTokens,
    desired: Math.max(maxOutputTokens(), inputTokens * 3),
    floor: 256,
  });
  if (!budget.enough) {
    return {
      error:
        `待翻译文本约 ${inputTokens} tokens，模型窗口 ${ctxSize} 扣除后不足以容纳译文，` +
        `请缩短文本或使用分批翻译`,
    };
  }
  const translateMaxTokens = budget.maxTokens;

  try {
    const res = await fetch(`${base}/v1/chat/completions`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        model,
        messages: [
          { role: "system", content: instruction },
          { role: "user", content: text },
        ],
        max_tokens: translateMaxTokens,
        // 推理模型（Qwen3 等）翻译时先思考再输出，思考能吃光 max_tokens 导致译文截断。
        // 尝试关思考：支持该参数的服务器会直接出译文，不支持的会忽略，无副作用。
        chat_template_kwargs: { enable_thinking: false },
        // 流式接收（本函数内就地聚合）：慢模型逐 token 有数据流动，不会触发传输层
        // 的静默/整体超时；总时长仍由下面的 AbortSignal 封顶。
        stream: true,
      }),
      // Bun fetch 默认 300s 就掐断整个请求（非空闲超时），慢模型的长译文必然被杀；
      // 关掉它，只认上面 600s 的显式上限。timeout 是 Bun 扩展字段，标准 RequestInit 没有。
      timeout: false,
      signal: AbortSignal.timeout(600_000),
    } as RequestInit);

    if (!res.ok) {
      const body = await res.text().catch(() => "");
      const msg = body
        ? (() => {
            try {
              return JSON.parse(body)?.error?.message ?? body.slice(0, 300);
            } catch {
              return body.slice(0, 300);
            }
          })()
        : `HTTP ${res.status}`;
      return { error: msg };
    }

    if (!res.body) return { error: "模型响应为空" };

    // SSE 就地聚合：攒完整译文后再一次性入库 / 返回（UI 仍是转圈等结果，不变）。
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let raw = "";
    let usage: { prompt_tokens?: number; completion_tokens?: number } | undefined;

    const consumeLine = (line: string) => {
      const trimmed = line.trim();
      if (!trimmed.startsWith("data:")) return;
      const payloadLine = trimmed.slice(5).trim();
      if (payloadLine === "[DONE]") return;
      try {
        const json = JSON.parse(payloadLine) as {
          choices?: { delta?: { content?: string } }[];
          usage?: { prompt_tokens?: number; completion_tokens?: number };
        };
        const delta = json.choices?.[0]?.delta?.content;
        if (typeof delta === "string" && delta) raw += delta;
        if (json.usage) usage = json.usage;
      } catch {
        // skip malformed chunk
      }
    };

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx: number;
      while ((idx = buffer.indexOf("\n")) >= 0) {
        consumeLine(buffer.slice(0, idx));
        buffer = buffer.slice(idx + 1);
      }
    }
    // flush decoder：最后一个 chunk 可能截在多字节字符中间，不显式 decode 会丢尾字符。
    buffer += decoder.decode();
    if (buffer.trim()) consumeLine(buffer);

    recordUsage(modelLabel, usage?.prompt_tokens ?? 0, usage?.completion_tokens ?? 0);

    // 推理模型可能把思考草稿塞进 content：剥掉成对 / 未闭合的 <think> 段与残留标签。
    const content = stripThinkContent(raw);
    // 整段翻译（长文档尤其）是实打实的一次调用，一样进用量账本。上游没回 usage
    // 时按送出去的提示与回来的译文估算，来源如实标注。
    const upstream = usingCloud ? "cloud" : currentUpstream();
    recordUsageEvent({
      channel: "translate",
      upstream,
      provider: usingCloud
        ? cloudProviderName || providerLabelFor(upstream)
        : providerLabelFor(upstream),
      model: modelLabel,
      inputTokens: usage?.prompt_tokens ?? estimateTokens(instruction + text),
      outputTokens: usage?.completion_tokens ?? estimateTokens(content),
      estimated: usage == null,
    });
    if (!content) {
      return { error: "模型未返回译文（可能思考内容占满了输出上限），请重试或更换更小的模型" };
    }

    if (params.save === false) return { text: content };
    const record = db
      .insert(translationRecords)
      .values({
        sourceLang: params.sourceLang ?? "auto",
        targetLang: params.targetLang,
        text,
        result: content,
        model: modelLabel,
      })
      .returning()
      .get();

    return { text: content, id: record.id };
  } catch (e) {
    return { error: friendlyTranslateError(e) };
  }
}

/** 把底层超时 / 中断异常转成可行动的中文提示（原始报错对用户没有意义）。 */
function friendlyTranslateError(e: unknown): string {
  const msg = e instanceof Error ? e.message : String(e);
  if (/timed?\s*out|timeout/i.test(msg)) {
    return "翻译超时：模型响应过慢（推理模型可能一直在思考）。可重试一次、换更小的模型，或把翻译引擎切到「Google 翻译」。";
  }
  if (/abort/i.test(msg)) {
    return "翻译请求被中断，请重试。";
  }
  if (/fetch failed|econnrefused|connect|network/i.test(msg)) {
    return "无法连接推理服务器：请确认本地模型已启动，或检查网络与代理设置。";
  }
  return msg;
}

export function listTranslationRecords(limit = 100): TranslationRecordRow[] {
  return db
    .select()
    .from(translationRecords)
    .orderBy(desc(translationRecords.createdAt))
    .limit(limit)
    .all()
    .map((r) => ({ ...r, createdAt: r.createdAt ?? 0 }));
}

export function deleteTranslationRecord(id: number): { ok: boolean } {
  db.delete(translationRecords).where(eq(translationRecords.id, id)).run();
  return { ok: true };
}
// ---------------------------------------------------------------------------
// 长文档分批翻译：按段落切块，逐块翻译后拼接，避免超出模型上下文
// ---------------------------------------------------------------------------

/**
 * 把长文本切成不超过 token 预算的块。四级切分，优先保留语义边界：
 * 段落（\n\n）→ 行（\n）→ 句号 → 字符硬切。前一级切不出足够小的块才降级。
 */
export function splitTranslationChunks(
  text: string,
  budgetTokens: number = DEFAULT_CHUNK_TOKEN_BUDGET,
): string[] {
  const pack = (units: string[], sep: string): string[] => {
    const out: string[] = [];
    let buf = "";
    for (const u of units) {
      const cand = buf ? buf + sep + u : u;
      if (buf && estimateTokens(cand) > budgetTokens) {
        out.push(buf);
        buf = u;
      } else {
        buf = cand;
      }
    }
    if (buf.trim()) out.push(buf);
    return out;
  };

  let chunks = pack(text.split(/\n{2,}/), "\n\n");
  chunks = chunks.flatMap((c) =>
    estimateTokens(c) > budgetTokens ? pack(c.split("\n"), "\n") : [c],
  );
  // 句级切分：lookbehind 不消费空白 —— 句间空格留在下一句开头，pack 用 "" 拼接时原样保留。
  // （旧实现 \s* 会吞掉句间空白，英文长段切分后 "A. B." 变 "A.B."，送翻的原文被损坏。）
  chunks = chunks.flatMap((c) =>
    estimateTokens(c) > budgetTokens ? pack(c.split(/(?<=[.。!！?？])/), "") : [c],
  );
  chunks = chunks.flatMap((c) => {
    if (estimateTokens(c) <= budgetTokens) return [c];
    const out: string[] = [];
    let buf = "";
    for (const ch of [...c]) {
      buf += ch;
      if (estimateTokens(buf) >= budgetTokens) {
        out.push(buf);
        buf = "";
      }
    }
    if (buf.trim()) out.push(buf);
    return out;
  });
  return chunks.filter((c) => c.trim());
}

/**
 * 分批翻译长文档：切块后逐段调 runTranslation（不入库），拼接完整译文后合并入库一条记录。
 * 每段完成时通过 onTranslationBatchProgress 事件推送进度，RPC 层订阅后广播给前端。
 * Google / 模型引擎均适用。
 */
type BatchProgressListener = (p: {
  batchId: string;
  done: number;
  total: number;
  chunkResult: string;
  accumulated: string;
}) => void;
const batchProgressListeners = new Set<BatchProgressListener>();
export function onTranslationBatchProgress(cb: BatchProgressListener): () => void {
  batchProgressListeners.add(cb);
  return () => batchProgressListeners.delete(cb);
}

/**
 * 批次已开始（切块完成、还没拿到第一段结果）。
 * 第一批可能就要等几十秒，只靠 `onTranslationBatchProgress` 的话岛在这段时间
 * 什么都不会显示 —— 开始事件让「正在翻译 N 段」从点击那一刻就成立。
 */
type BatchStartedListener = (p: { batchId: string; total: number }) => void;
const batchStartedListeners = new Set<BatchStartedListener>();
export function onTranslationBatchStarted(cb: BatchStartedListener): () => void {
  batchStartedListeners.add(cb);
  return () => batchStartedListeners.delete(cb);
}

/**
 * 批次终态：成功 / 失败 / 取消。岛需要它才能把进度行收尾 ——
 * 只靠 `onTranslationBatchProgress` 的话，失败的那一批会永远停在「翻译中」。
 * 主 UI 用 RPC 的返回值即可，只有跨窗口的订阅者（岛）依赖这个事件。
 */
type BatchFinishedListener = (p: {
  batchId: string;
  canceled?: boolean;
  error?: string;
  id?: number;
}) => void;
const batchFinishedListeners = new Set<BatchFinishedListener>();
export function onTranslationBatchFinished(cb: BatchFinishedListener): () => void {
  batchFinishedListeners.add(cb);
  return () => batchFinishedListeners.delete(cb);
}

function emitBatchFinished(p: Parameters<BatchFinishedListener>[0]): void {
  for (const cb of batchFinishedListeners) {
    try {
      cb(p);
    } catch {}
  }
}

/** 取消标志：cancelTranslationBatch 写入，runTranslationBatched 循环每段前检查。 */
const cancelledBatches = new Set<string>();
export function cancelTranslationBatch(batchId: string): void {
  cancelledBatches.add(batchId);
}

export async function runTranslationBatched(params: {
  batchId: string;
  text: string;
  sourceLang?: string;
  targetLang: string;
  engine?: "model" | "google";
}): Promise<{ text?: string; id?: number; error?: string }> {
  const text = (params.text ?? "").trim();
  if (!text) return { error: "待翻译文本不能为空" };
  if (!params.targetLang) return { error: "未指定目标语言" };

  const chunkBudget = getChunkTokenBudget(
    params.engine ?? "model",
    getSetting("SERVER_MODE") ?? "",
    text.length,
  );
  const chunks = splitTranslationChunks(text, chunkBudget);
  for (const cb of batchStartedListeners) {
    try {
      cb({ batchId: params.batchId, total: chunks.length });
    } catch {}
  }
  const parts: string[] = [];
  for (let i = 0; i < chunks.length; i++) {
    // 每段翻译前检查取消标志：取消时返回已译片段（不入库，前端作为部分结果展示）。
    if (cancelledBatches.has(params.batchId)) {
      cancelledBatches.delete(params.batchId);
      emitBatchFinished({ batchId: params.batchId, canceled: true });
      return { text: parts.join("\n\n").trim() };
    }
    const r = await runTranslation({
      text: chunks[i]!,
      sourceLang: params.sourceLang,
      targetLang: params.targetLang,
      engine: params.engine,
      save: false,
    });
    if (r.error) {
      emitBatchFinished({ batchId: params.batchId, error: r.error });
      return {
        error: chunks.length > 1 ? `第 ${i + 1}/${chunks.length} 段翻译失败：${r.error}` : r.error,
      };
    }
    parts.push(r.text ?? "");
    const progress = {
      batchId: params.batchId,
      done: i + 1,
      total: chunks.length,
      chunkResult: r.text ?? "",
      accumulated: parts.join("\n\n"),
    };
    for (const cb of batchProgressListeners) {
      try {
        cb(progress);
      } catch {}
    }
  }

  const result = parts.join("\n\n").trim();
  const record = db
    .insert(translationRecords)
    .values({
      sourceLang: params.sourceLang ?? "auto",
      targetLang: params.targetLang,
      text,
      result,
      model: chunks.length > 1 ? `分批翻译（${chunks.length} 段）` : null,
    })
    .returning()
    .get();
  emitBatchFinished({ batchId: params.batchId, id: record.id });
  return { text: result, id: record.id };
}
