import { readFileSync } from "node:fs";
import { join } from "node:path";
import { openAiApiRoot } from "./chat-endpoint";
import { desc, eq } from "drizzle-orm";
import { db } from "./db";
import { benchmarkRecords } from "./db/schema";
import {
  getSetting,
  updateSettings,
  getActiveServerPort,
  getActiveInferenceEngine,
} from "./db/settings";
import { getCloudProviderInfo } from "./cloud-providers";
import { getChatModelName, getLocalRequestModelId } from "./chat-model";
import { modelNameFromRef } from "../shared/modelscope";
import { listInstalledModels, slugModelFileName } from "./model-store";
import { isMlxActive } from "./runtimes/mlx";
import { getSetupEnvironment } from "./setup-env";
import { restartServer } from "./server-manager";
import { logEvent } from "./app-log";
import { ENGINE_IDS, type InferenceEngine } from "../shared/engines";
import {
  ensureEvalData,
  evalDataReady,
  loadEvalSuite,
  runEvalQuestions,
  stripThinkTags,
  type EvalCategoryRow,
  type EvalSuiteId,
} from "./eval";
import { listAnnotatedCases, updateCaseResult, type QualityCase } from "./skills/quality-cases";

/** 跑分运行环境指纹 —— 可复现性的关键：没有它，两次 TPS 只是两个无法对比的数字。 */
export type BenchmarkEnv = {
  bunVersion: string;
  appVersion: string | null;
  os: { platform: string; arch: string };
  appleSilicon: boolean;
  hasNvidiaGpu: boolean;
  engine: string | null;
  engineFound: { llama: boolean; vllm: boolean; sglang: boolean; mlx: boolean };
  /** 量化 / 缓存精度（GGUF 的 GPU 层数、K/V 缓存类型）—— 直接决定速度档位。 */
  quant: { gpuLayers: string | null; cacheTypeK: string | null; cacheTypeV: string | null };
  /** 实际生效的上下文上限（扫描档位会被它截断）。 */
  serverCtxSize: number;
  capturedAt: number;
};

/** 本次跑分用到的模型引用（跨次对比 / 复现用）。 */
export type BenchmarkModelRef = {
  source: "local" | "remote" | "cloud";
  /** 实际发到服务器的模型 id（MLX 下是绝对路径）。 */
  modelId: string;
  /** 界面展示名。 */
  displayName: string;
  repo?: string;
  fileName?: string;
  /** 从文件名解析出的量化（如 Q4_K_M / F16）。 */
  quant?: string;
  providerId?: string;
};

export type BenchmarkParams = {
  model: string;
  /** 指定 cloud_providers 行 id 时直连该云服务商测速（无需全局激活）。 */
  providerId?: string;
  /** 单次并发数（向后兼容；batchSizes 优先）。 */
  batchSize?: number;
  /** 矩阵扫描的并发数列表（如 [1,2,4,8]），与 contexts 做笛卡尔积。 */
  batchSizes?: number[];
  genLength?: number;
  contexts?: number[];
  temperature?: number;
  /** 缺省 speed = 速度扫描；eval = 能力评测（suite 必填）；quality = 质量回归（从 quality_cases 跑）。 */
  mode?: "speed" | "eval" | "quality";
  suite?: EvalSuiteId;
  /** 评测抽样题数；0 = 全量。 */
  sampleSize?: number;
  /** 评测并发跑题数。 */
  concurrency?: number;
  /**
   * 跨引擎并排对比：本地模式下一次跑多个推理引擎（llama.cpp / vLLM / SGLang / MLX），
   * 每个引擎切换激活 + 重启服务后各跑一遍速度扫描，落库多条带 engine 标记的记录，
   * 前端按 engine 并排对比。被不可用 / 未安装的引擎自动跳过（并记录失败原因）。
   * 仅 speed 模式有意义；与 providerId / remote 模式互斥。
   */
  engines?: string[];
};

/** 单档上下文的完整指标行。tokens 均为 usage 精确值（无 usage 时回退 chunk 计数）。 */
export type SpeedBenchRow = {
  contextLength: number;
  /** 实际 prompt tokens（预热请求的 usage；拿不到时按 4 字符/token 估算）。 */
  promptTokens: number;
  batchSize: number;
  /** 平均首 token 延迟（ms）。 */
  ttftMs: number;
  /** 平均每 token 生成耗时（ms，不含首 token）。 */
  tpotMs: number;
  /** 单流生成吞吐（tok/s，各请求均值）。 */
  tps: number;
  /** 并发聚合吞吐（tok/s，总输出 tokens / 批次墙钟时间）。 */
  aggTps: number;
  /** Prefill 吞吐（tok/s，总 prompt tokens / 总 TTFT）。 */
  prefillTps: number;
  /** 批次合计输出 tokens。 */
  tokens: number;
  totalMs: number;
  ok: number;
  fails: number;
};

export type BenchmarkSummary = {
  avgTps: number;
  peakTps: number;
  avgTtftMs: number;
  bestTtftMs: number;
  peakAggTps: number;
  peakPrefillTps: number;
  totalTokens: number;
  /** kind='eval' 时有值（速度字段全 0）。 */
  eval?: {
    suite: EvalSuiteId;
    accuracy: number;
    correctCount: number;
    totalQuestions: number;
    datasetTotal: number;
    failures: number;
    /** 多维度质量平均分（0-1），如 { instructionFollow: 0.72 }。 */
    dimAverages?: Record<string, number>;
  };
};

/** 能力评测的运行时进度（BenchmarkRunState.eval）。 */
export type BenchmarkEvalInfo = {
  suite: EvalSuiteId;
  sampleSize: number;
  total: number;
  done: number;
  correct: number;
  accuracy: number;
  datasetTotal: number;
  failures: number;
  /** 题库下载阶段进度（phase=download 时有值）。 */
  download?: { received: number; total: number };
};

/** 质量回归的单案例结果行（kind='quality' 时 state.qualityRows 的元素）。 */
export type QualityCaseResult = {
  caseId: number;
  input: string;
  expected: string;
  output: string;
  result: "pass" | "fail" | "skip";
};

export type BenchmarkRunState = {
  runId: string;
  status: "running" | "done" | "cancelled" | "error";
  error?: string;
  startedAt: number;
  kind: "speed" | "eval" | "quality";
  progress: {
    total: number;
    done: number;
    phase: string;
    currentContext?: number;
  };
  rows: SpeedBenchRow[];
  /** eval 任务的类别得分行。 */
  evalRows?: EvalCategoryRow[];
  /** quality 任务的案例结果行。 */
  qualityRows?: QualityCaseResult[];
  summary?: BenchmarkSummary;
  /** 结束后落库的记录 id。 */
  recordId?: number;
  /** 运行总耗时（ms，结束时写入）。 */
  durationMs?: number;
  /** eval 任务的实时进度。 */
  eval?: BenchmarkEvalInfo;
  /** **展示名**（模型名 / 云模型 id），落库与界面都用它 —— 绝不是 MLX 那种路径型请求 id。 */
  model: string;
  /** local（本地引擎）/ remote（激活的云服务商槽位）/ cloud（按 id 直连的云服务商）。 */
  serverMode: string;
  engine?: string;
  /** 任务参数；本地任务额外带 `requestModel`（真正发到服务器的模型 id，MLX 下是绝对路径）。 */
  params: Record<string, unknown>;
  /** 运行环境指纹（落库用，见 collectBenchmarkEnv）。 */
  env?: BenchmarkEnv;
  /** 模型引用（落库用，见 buildModelRef）。 */
  modelRef?: BenchmarkModelRef;
};

export type BenchmarkRecordRow = {
  id: number;
  kind: "speed" | "eval" | "quality";
  model: string;
  serverMode: string | null;
  engine: string | null;
  params: Record<string, unknown> | null;
  rows: SpeedBenchRow[] | EvalCategoryRow[] | QualityCaseResult[];
  summary: BenchmarkSummary | null;
  env: BenchmarkEnv | null;
  modelRef: BenchmarkModelRef | null;
  status: "done" | "cancelled" | "error";
  durationMs: number | null;
  error: string | null;
  createdAt: number;
};

const DEFAULT_CONTEXTS = [1024, 4096, 8192, 16384, 32768];
const CHARS_PER_TOKEN = 4;

export const BENCHMARK_PRESET_CONTEXTS = DEFAULT_CONTEXTS;

let cachedAppVersion: string | null | undefined;
/** 读 apps/studio/package.json 的版本（缓存）：落库指纹用，缺失也不影响跑分。 */
function readAppVersion(): string | null {
  if (cachedAppVersion !== undefined) return cachedAppVersion;
  try {
    const pkg = JSON.parse(readFileSync(join(import.meta.dir, "../../package.json"), "utf8")) as {
      version?: string;
    };
    cachedAppVersion = pkg.version ?? null;
  } catch {
    cachedAppVersion = null;
  }
  return cachedAppVersion;
}

const QUANT_RE = /-(Q\d+(?:_[A-Za-z0-9]+)?|F\d+|BF\d+|IQ\d+(?:_[A-Za-z0-9]+)?)\b/i;

/** 从权重文件名解析量化（Qwen2.5-7B-Instruct-Q4_K_M.gguf → Q4_K_M）。 */
function parseQuant(fileName: string): string | undefined {
  return fileName.match(QUANT_RE)?.[1];
}

/**
 * 跑分运行环境指纹：量化设置 / GPU / 引擎是否就位 / 运行时版本。
 * 这决定了两次 TPS 数字能不能横向对比 —— 引擎或量化不同，数字没有可比性。
 */
export async function collectBenchmarkEnv(): Promise<BenchmarkEnv> {
  const setup = await getSetupEnvironment();
  return {
    bunVersion: Bun.version,
    appVersion: readAppVersion(),
    os: { platform: setup.platform, arch: setup.arch },
    appleSilicon: setup.appleSilicon,
    hasNvidiaGpu: setup.hasNvidiaGpu,
    engine: getActiveInferenceEngine(),
    engineFound: {
      llama: setup.llama.found,
      vllm: setup.vllm.found,
      sglang: setup.sglang.found,
      mlx: setup.mlx.found,
    },
    quant: {
      gpuLayers: getSetting("SERVER_GPU_LAYERS") || null,
      cacheTypeK: getSetting("SERVER_CACHE_TYPE_K") || null,
      cacheTypeV: getSetting("SERVER_CACHE_TYPE_V") || null,
    },
    serverCtxSize: Number(getSetting("SERVER_CTX_SIZE")) || 32768,
    capturedAt: Date.now(),
  };
}

/** 本次跑分用到的模型引用（本地解析 repo / 量化；云端记厂商 id）。 */
function buildModelRef(input: {
  requested: string;
  serverMode: string;
  providerId?: string;
  displayModel: string;
  modelId: string;
}): BenchmarkModelRef {
  const ref: BenchmarkModelRef = {
    source:
      input.serverMode === "cloud" ? "cloud" : input.serverMode === "remote" ? "remote" : "local",
    modelId: input.modelId,
    displayName: input.displayModel,
  };
  if (input.providerId) ref.providerId = input.providerId;
  if (ref.source !== "cloud") {
    const hit = listInstalledModels().find(
      (m) =>
        m.path === input.requested ||
        m.runtimeTarget === input.requested ||
        m.fileName === input.requested ||
        slugModelFileName(m.fileName) === slugModelFileName(input.requested),
    );
    ref.repo = hit?.repo;
    ref.fileName = hit?.fileName;
    ref.quant = parseQuant(hit?.fileName ?? input.requested);
  }
  return ref;
}

/** 去掉尾斜杠与 /v1 后缀，统一成拼接 /v1/chat/completions 的形态。 */
function normalizeBase(url: string): string {
  return url.trim().replace(/\/+$/, "").replace(/\/v1$/, "");
}

function buildPrompt(ctxTokens: number): string {
  const unit =
    "The quick brown fox jumps over the lazy dog while measuring transformer throughput and latency across multiple context sizes. ";
  const needed = Math.max(ctxTokens * CHARS_PER_TOKEN, unit.length);
  const repeats = Math.ceil(needed / unit.length);
  return unit.repeat(repeats).slice(0, needed);
}

/** 把任务取消信号与单请求超时合成一个 AbortSignal。 */
function combineSignals(
  cancel: AbortSignal,
  timeoutMs: number,
): { signal: AbortSignal; cleanup: () => void } {
  const controller = new AbortController();
  const onAbort = () => controller.abort(cancel.reason);
  if (cancel.aborted) onAbort();
  else cancel.addEventListener("abort", onAbort, { once: true });
  const timer = setTimeout(() => controller.abort(new Error("timeout")), timeoutMs);
  return {
    signal: controller.signal,
    cleanup: () => {
      clearTimeout(timer);
      cancel.removeEventListener("abort", onAbort);
    },
  };
}

type StreamStats = {
  ttftMs: number;
  tokens: number;
  promptTokens: number;
  totalMs: number;
};

// ---------------------------------------------------------------------------
// 云 API 参数兼容：不同厂商对 OpenAI 参数的支持参差（如 gpt-5 系列只认
// max_completion_tokens，部分厂商不认 stream_options）。首次 400 时按错误
// 文案自动降级重试一次，结果按 base 缓存，同服务商后续请求直接用兼容形态。
// ---------------------------------------------------------------------------

type CloudCompat = { maxCompletionTokens: boolean; noStreamOptions: boolean };
const compatByBase = new Map<string, CloudCompat>();

function compatFor(base: string): CloudCompat {
  let c = compatByBase.get(base);
  if (!c) {
    c = { maxCompletionTokens: false, noStreamOptions: false };
    compatByBase.set(base, c);
  }
  return c;
}

/** 从 400 错误文案推断需要的参数降级；无需调整时返回 null。 */
function adaptCompat(c: CloudCompat, errText: string): Partial<CloudCompat> | null {
  const t = errText.toLowerCase();
  if (!c.maxCompletionTokens && t.includes("max_completion_tokens"))
    return { maxCompletionTokens: true };
  if (!c.noStreamOptions && t.includes("stream_options")) return { noStreamOptions: true };
  return null;
}

async function chatFetch(
  base: string,
  apiKey: string,
  body: Record<string, unknown>,
  signal: AbortSignal,
): Promise<Response> {
  const make = (c: CloudCompat) => {
    const b = { ...body };
    if (c.maxCompletionTokens) {
      b.max_completion_tokens = b.max_tokens;
      delete b.max_tokens;
    }
    if (c.noStreamOptions) delete b.stream_options;
    return b;
  };
  const send = (bodyStr: string) =>
    fetch(`${openAiApiRoot(base)}/chat/completions`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${apiKey}` },
      body: bodyStr,
      signal,
    });

  const compat = compatFor(base);
  let bodyStr = JSON.stringify(make(compat));
  let res = await send(bodyStr);
  // 最多两轮降级：max_tokens→max_completion_tokens、去掉 stream_options。
  for (let attempt = 0; attempt < 2 && res.status === 400; attempt++) {
    const text = await res.text().catch(() => "");
    const patch = adaptCompat(compat, text);
    if (patch) Object.assign(compat, patch);
    // 并发下 flags 可能已被其他请求降级：按最新形态重建，请求体确实变化才重试。
    const nextStr = JSON.stringify(make(compat));
    if (nextStr === bodyStr) {
      throw new Error(`Benchmark request failed (400): ${text.slice(0, 300)}`);
    }
    bodyStr = nextStr;
    res = await send(bodyStr);
  }
  if (res.status === 400) {
    const text = await res.text().catch(() => "");
    throw new Error(`Benchmark request failed (400): ${text.slice(0, 300)}`);
  }
  return res;
}

/** 流式 chat/completions：精确到 usage（stream_options.include_usage），无 usage 时回退 chunk 计数。 */
async function timedStream(
  base: string,
  apiKey: string,
  model: string,
  prompt: string,
  genLength: number,
  temperature: number,
  cancel: AbortSignal,
): Promise<StreamStats> {
  const start = performance.now();
  const { signal, cleanup } = combineSignals(cancel, 600_000);
  let res: Response;
  try {
    res = await chatFetch(
      base,
      apiKey,
      {
        model,
        messages: [{ role: "user", content: prompt }],
        max_tokens: genLength,
        temperature,
        stream: true,
        stream_options: { include_usage: true },
      },
      signal,
    );
    if (!res.ok) {
      const body = await res.text().catch(() => "");
      throw new Error(`Benchmark request failed (${res.status}): ${body.slice(0, 300)}`);
    }
  } finally {
    cleanup();
  }
  if (!res.body) throw new Error("No response body");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let firstTokenMs: number | null = null;
  let chunkCount = 0;
  let usageTokens: number | null = null;
  let usagePromptTokens: number | null = null;

  const consumeLine = (line: string) => {
    const trimmed = line.trim();
    if (!trimmed.startsWith("data:")) return;
    const payload = trimmed.slice(5).trim();
    if (!payload || payload === "[DONE]") return;
    try {
      const json = JSON.parse(payload);
      const delta = json.choices?.[0]?.delta?.content;
      if (typeof delta === "string" && delta.length > 0) {
        if (firstTokenMs === null) firstTokenMs = performance.now();
        chunkCount += 1;
      }
      if (json.usage) {
        if (typeof json.usage.completion_tokens === "number")
          usageTokens = json.usage.completion_tokens;
        if (typeof json.usage.prompt_tokens === "number")
          usagePromptTokens = json.usage.prompt_tokens;
      }
    } catch {
      // skip malformed chunk
    }
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx: number;
      while ((idx = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 1);
        consumeLine(line);
      }
    }
    if (buffer.trim()) consumeLine(buffer);
  } finally {
    reader.cancel().catch(() => {});
  }

  const totalMs = performance.now() - start;
  const tokens = usageTokens ?? chunkCount;
  if (tokens <= 0) throw new Error("Benchmark stream produced no tokens");
  return {
    ttftMs: firstTokenMs !== null ? firstTokenMs - start : totalMs,
    tokens,
    promptTokens: usagePromptTokens ?? 0,
    totalMs,
  };
}

/** 非流式短请求：预热模型并拿该 prompt 的精确 prompt tokens。 */
async function warmupRequest(
  base: string,
  apiKey: string,
  model: string,
  prompt: string,
  cancel: AbortSignal,
): Promise<number> {
  const { signal, cleanup } = combineSignals(cancel, 120_000);
  try {
    const res = await chatFetch(
      base,
      apiKey,
      {
        model,
        messages: [{ role: "user", content: prompt }],
        max_tokens: 1,
      },
      signal,
    );
    if (!res.ok) return 0;
    const json = (await res.json().catch(() => null)) as {
      usage?: { prompt_tokens?: number };
    } | null;
    return typeof json?.usage?.prompt_tokens === "number" ? json.usage.prompt_tokens : 0;
  } catch {
    return 0;
  } finally {
    cleanup();
  }
}

type BatchOutcome = {
  row: SpeedBenchRow;
  hardError?: string;
};

async function runBatch(
  base: string,
  apiKey: string,
  model: string,
  ctx: number,
  genLength: number,
  batchSize: number,
  temperature: number,
  cancel: AbortSignal,
): Promise<BatchOutcome> {
  const prompt = buildPrompt(ctx);
  const promptTokens =
    (await warmupRequest(base, apiKey, model, prompt, cancel)) ||
    Math.floor(prompt.length / CHARS_PER_TOKEN);

  const wallStart = performance.now();
  const settled = await Promise.allSettled(
    Array.from({ length: batchSize }).map(() =>
      timedStream(base, apiKey, model, prompt, genLength, temperature, cancel),
    ),
  );
  const okStats = settled
    .filter((s): s is PromiseFulfilledResult<StreamStats> => s.status === "fulfilled")
    .map((s) => s.value);
  const fails = settled.length - okStats.length;
  // 全部失败：若是用户主动取消则按取消处理，否则上报首个错误。
  if (okStats.length === 0) {
    if (cancel.aborted) return { row: emptyRow(ctx, batchSize), hardError: "cancelled" };
    const first = settled.find((s) => s.status === "rejected") as PromiseRejectedResult | undefined;
    return {
      row: emptyRow(ctx, batchSize),
      hardError: first ? String(first.reason?.message ?? first.reason) : "all requests failed",
    };
  }

  const totalTokens = okStats.reduce((s, r) => s + r.tokens, 0);
  const ttftAvg = okStats.reduce((s, r) => s + r.ttftMs, 0) / okStats.length;
  const avgTotalMs = okStats.reduce((s, r) => s + r.totalMs, 0) / okStats.length;
  // 首 token 已计入 TTFT，之后每 token 平均耗时按 (tokens-1) 摊。
  const genTimeTotal = okStats.reduce((s, r) => s + (r.totalMs - r.ttftMs), 0);
  const genTokensTotal = okStats.reduce((s, r) => s + Math.max(r.tokens - 1, 1), 0);
  const wallMs = Math.max(performance.now() - wallStart, ...okStats.map((r) => r.totalMs));

  return {
    row: {
      contextLength: ctx,
      promptTokens,
      batchSize,
      ttftMs: Math.round(ttftAvg),
      tpotMs: Number((genTimeTotal / genTokensTotal).toFixed(3)),
      tps: Number((totalTokens / okStats.length / (avgTotalMs / 1000)).toFixed(1)),
      aggTps: Number((totalTokens / (wallMs / 1000)).toFixed(1)),
      prefillTps: Number(
        ((promptTokens * okStats.length * 1000) / Math.max(ttftAvg, 1)).toFixed(1),
      ),
      tokens: totalTokens,
      totalMs: Math.round(avgTotalMs),
      ok: okStats.length,
      fails,
    },
  };
}

function emptyRow(ctx: number, batchSize: number): SpeedBenchRow {
  return {
    contextLength: ctx,
    promptTokens: 0,
    batchSize,
    ttftMs: 0,
    tpotMs: 0,
    tps: 0,
    aggTps: 0,
    prefillTps: 0,
    tokens: 0,
    totalMs: 0,
    ok: 0,
    fails: batchSize,
  };
}

function summarize(rows: SpeedBenchRow[]): BenchmarkSummary {
  if (rows.length === 0) {
    return {
      avgTps: 0,
      peakTps: 0,
      avgTtftMs: 0,
      bestTtftMs: 0,
      peakAggTps: 0,
      peakPrefillTps: 0,
      totalTokens: 0,
    };
  }
  return {
    avgTps: Number((rows.reduce((s, r) => s + r.tps, 0) / rows.length).toFixed(1)),
    peakTps: Math.max(...rows.map((r) => r.tps)),
    avgTtftMs: Math.round(rows.reduce((s, r) => s + r.ttftMs, 0) / rows.length),
    bestTtftMs: Math.min(...rows.map((r) => r.ttftMs)),
    peakAggTps: Math.max(...rows.map((r) => r.aggTps)),
    peakPrefillTps: Math.max(...rows.map((r) => r.prefillTps)),
    totalTokens: rows.reduce((s, r) => s + r.tokens, 0),
  };
}

// ---------------------------------------------------------------------------
// 任务管理：同一时刻只允许一个运行中的基准任务；结束后状态保留在内存供
// 前端拉取（历史以 SQLite 记录为准）。
// ---------------------------------------------------------------------------

type ActiveRun = { state: BenchmarkRunState; cancel: AbortController };

const runs = new Map<string, ActiveRun>();
let runCounter = 0;

/**
 * 本地引擎的基准测试模型 id。
 *
 * 界面传来的通常是服务名 slug，直接发过去在 MLX 上会失败：mlx_lm.server 没有
 * `--served-model-name`，对本地目录暴露的 id 是**解析后的绝对路径**（见 resolveMlxModel），
 * 拿到不认识的名字它会去 HuggingFace 找仓库 —— 基准测试页看到的就是
 * `404 ... Repository Not Found for url: .../models/<slug>/revision/main`。
 *
 * - 活动模型（界面默认填的就是它）→ 本地引擎认的 id；
 * - 已装的其它模型 → 用它的加载目标（MLX 能按需加载该目录；其它引擎认服务名 slug）。
 *
 * 返回的是**请求 id**：只往 HTTP body 里填，别拿它当展示名（MLX 下是一串绝对路径，
 * 见 `startBenchmark` 里的 displayModel）。
 */
export function localBenchmarkModelId(requested: string): string {
  const active = new Set(
    [getChatModelName(), getSetting("LOCAL_MODEL_NAME"), getSetting("LOCAL_MODEL_PATH")].filter(
      Boolean,
    ),
  );
  if (!requested || active.has(requested)) return getLocalRequestModelId() || requested;

  const slug = slugModelFileName(requested);
  const hit = listInstalledModels().find(
    (m) =>
      m.path === requested ||
      m.runtimeTarget === requested ||
      m.fileName === requested ||
      slugModelFileName(m.fileName) === slug,
  );
  if (!hit) return requested;
  return isMlxActive() ? hit.runtimeTarget : slugModelFileName(hit.fileName);
}

export function startBenchmark(params: BenchmarkParams): { runId: string } | { error: string } {
  for (const run of runs.values()) {
    if (run.state.status === "running") return { error: "benchmark_already_running" };
  }

  // 目标解析：providerId 直连 cloud_providers 行（不改变全局激活状态）；
  // 未指定时沿用全局 SERVER_MODE / VLLM_* 槽位。
  let serverMode: string;
  let engine: string | undefined;
  let base: string;
  let apiKey: string;
  if (params.providerId) {
    const provider = getCloudProviderInfo(params.providerId);
    if (!provider) return { error: "Cloud provider not found" };
    serverMode = "cloud";
    engine = provider.name;
    base = normalizeBase(provider.baseUrl);
    apiKey = provider.apiKey || "EMPTY";
  } else {
    serverMode = getSetting("SERVER_MODE") === "remote" ? "remote" : "local";
    engine = serverMode === "local" ? getActiveInferenceEngine() : undefined;
    base =
      serverMode === "remote"
        ? normalizeBase(getSetting("VLLM_API_BASE") || "")
        : `http://localhost:${getActiveServerPort()}`;
    apiKey = serverMode === "remote" ? getSetting("VLLM_API_KEY") || "EMPTY" : "EMPTY";
  }

  if (!base) return { error: "No inference server configured" };
  const requested = params.providerId
    ? params.model.trim()
    : params.model || getSetting("CHAT_MODEL") || getSetting("VLLM_MODEL_NAME");
  if (!requested) return { error: "No model configured" };
  // 本地目标要把服务名换算成引擎认的 id（云端按模型 id 直传）。
  const model =
    params.providerId || serverMode === "remote" ? requested : localBenchmarkModelId(requested);
  // 请求 id 与展示名分开：MLX 的请求 id 是绝对路径（它只认这个），历史记录 / 界面里
  // 显示的必须是模型名 —— 表头和侧栏不该出现 `/Users/…`。请求 id 留在 params.requestModel。
  const displayModel = modelNameFromRef(requested, requested);

  const batchSizes = (params.batchSizes?.length ? params.batchSizes : [params.batchSize ?? 1])
    .map((b) => Math.max(b, 1))
    .filter((v, i, a) => a.indexOf(v) === i)
    .sort((a, b) => a - b);
  const genLength = Math.max(params.genLength ?? 128, 16);
  const temperature = params.temperature ?? 0;
  // 扫描档位不能超过当前上下文长度（SERVER_CTX_SIZE，默认 32768）：超出服务上下文
  // 上限的档位必然失败，扫了也只是白等报错。全被截掉时退回单档（≤ 上限）。
  const serverCtx = Number(getSetting("SERVER_CTX_SIZE")) || 32768;
  const withinCtx = (params.contexts?.length ? params.contexts : DEFAULT_CONTEXTS)
    .map((c) => Math.max(c, 128))
    .filter((c) => c <= serverCtx);
  const contexts = (withinCtx.length ? withinCtx : [Math.min(1024, serverCtx)]).sort(
    (a, b) => a - b,
  );

  const kind: "speed" | "eval" | "quality" =
    params.mode === "eval" ? "eval" : params.mode === "quality" ? "quality" : "speed";
  if (kind === "eval" && !params.suite) return { error: "eval suite required" };
  const suite = params.suite ?? "mmlu";
  const sampleSize = Math.max(params.sampleSize ?? 0, 0);
  const concurrency = Math.max(params.concurrency ?? 4, 1);

  const runId = `bench-${Date.now()}-${++runCounter}`;
  const cancel = new AbortController();
  const state: BenchmarkRunState = {
    runId,
    status: "running",
    startedAt: Date.now(),
    kind,
    progress: { total: batchSizes.length * contexts.length, done: 0, phase: "warmup" },
    rows: [],
    model: displayModel,
    serverMode,
    engine,
    params:
      kind === "speed"
        ? { genLength, batchSizes, contexts, temperature, requestModel: model }
        : kind === "eval"
          ? { suite, sampleSize, concurrency, requestModel: model }
          : { concurrency, requestModel: model },
    // 模型引用在开跑时就定下来了（落库用，不参与评分）。
    modelRef: buildModelRef({
      requested,
      serverMode,
      providerId: params.providerId,
      displayModel,
      modelId: model,
    }),
  };
  if (kind === "eval") {
    state.eval = {
      suite,
      sampleSize,
      total: 0,
      done: 0,
      correct: 0,
      accuracy: 0,
      datasetTotal: 0,
      failures: 0,
    };
  }
  runs.set(runId, { state, cancel });
  // 只保留最近几个已结束任务，避免内存增长。
  for (const [id, run] of runs) {
    if (run.state.status !== "running" && runs.size > 3 && id !== runId) runs.delete(id);
  }

  const compareEngines: InferenceEngine[] =
    serverMode === "local" && params.engines?.length
      ? (params.engines.filter((e) => (ENGINE_IDS as string[]).includes(e)) as InferenceEngine[])
      : [];

  if (kind === "eval") {
    void executeEvalRun(runId, {
      base,
      apiKey,
      model,
      suite,
      sampleSize,
      concurrency,
      cancel,
      state,
    });
  } else if (kind === "quality") {
    void executeQualityRun(runId, { base, apiKey, model, concurrency, cancel, state });
  } else if (compareEngines.length > 1) {
    // 跨引擎并排对比：逐个切引擎 + 重启服务后各跑一遍，落库多条带 engine 的记录。
    void runMultiEngineBenchmark(runId, {
      apiKey,
      requested,
      genLength,
      batchSizes,
      contexts,
      temperature,
      displayModel,
      engines: compareEngines,
      cancel,
      state,
    });
  } else {
    void executeRun(runId, {
      base,
      apiKey,
      model,
      genLength,
      batchSizes,
      contexts,
      temperature,
      cancel,
      state,
    });
  }
  return { runId };
}

/** 结果落库（speed 与 eval 共用；rows 传类别行时 kind 须为 eval）。 */
function persistRun(
  state: BenchmarkRunState,
  values: {
    kind: "speed" | "eval" | "quality";
    rows: SpeedBenchRow[] | EvalCategoryRow[] | QualityCaseResult[];
    summary: BenchmarkSummary | null;
  },
): void {
  try {
    const inserted = db
      .insert(benchmarkRecords)
      .values({
        kind: values.kind,
        model: state.model,
        serverMode: state.serverMode,
        engine: state.engine ?? null,
        params: JSON.stringify(state.params),
        rows: JSON.stringify(values.rows),
        summary: JSON.stringify(values.summary),
        env: state.env ? JSON.stringify(state.env) : null,
        modelRef: state.modelRef ? JSON.stringify(state.modelRef) : null,
        // persistRun 只在任务结束后调用，running 兜底为 done 满足列类型窄化。
        status: state.status === "running" ? "done" : state.status,
        durationMs: state.durationMs ?? 0,
        error: state.error ?? null,
      })
      .returning({ id: benchmarkRecords.id })
      .get();
    state.recordId = inserted?.id;
  } catch (e) {
    // 落库失败不影响已测得的指标展示。
    state.error = state.error ?? `save failed: ${e instanceof Error ? e.message : String(e)}`;
  }
}

async function executeEvalRun(
  runId: string,
  env: {
    base: string;
    apiKey: string;
    model: string;
    suite: EvalSuiteId;
    sampleSize: number;
    concurrency: number;
    cancel: AbortController;
    state: BenchmarkRunState;
  },
) {
  const { state, cancel } = env;
  const { base, apiKey, model, suite, sampleSize, concurrency } = env;
  const info = state.eval!;
  try {
    // 题库缺失时先下载（phase=download 进度透出）。
    if (!evalDataReady(suite)) {
      await ensureEvalData(
        suite,
        (received, total) => {
          info.download = { received, total };
        },
        cancel.signal,
      );
    }
    info.download = undefined;

    const { items, fewShot, datasetTotal } = loadEvalSuite(suite, sampleSize);
    info.total = items.length;
    info.datasetTotal = datasetTotal;

    const outcome = await runEvalQuestions({
      ask: async (prompt, maxTokens) => {
        const { signal, cleanup } = combineSignals(cancel.signal, 600_000);
        try {
          const res = await chatFetch(
            base,
            apiKey,
            {
              model,
              messages: [{ role: "user", content: prompt }],
              max_tokens: maxTokens,
              temperature: 0,
            },
            signal,
          );
          if (!res.ok) return null;
          const json = (await res.json().catch(() => null)) as {
            choices?: { message?: { content?: string } }[];
          } | null;
          const content = json?.choices?.[0]?.message?.content;
          return typeof content === "string" && content ? stripThinkTags(content) : null;
        } catch {
          return null;
        } finally {
          cleanup();
        }
      },
      suite,
      items,
      fewShot,
      datasetTotal,
      concurrency,
      cancel: cancel.signal,
      onProgress: (done, total, correct) => {
        info.done = done;
        info.total = total;
        info.correct = correct;
        info.accuracy = done > 0 ? Number(((correct / done) * 100).toFixed(1)) : 0;
      },
    });

    info.failures = outcome.failures;
    info.correct = outcome.correctCount;
    info.accuracy = outcome.accuracy;
    state.evalRows = outcome.categories;
    state.summary = {
      avgTps: 0,
      peakTps: 0,
      avgTtftMs: 0,
      bestTtftMs: 0,
      peakAggTps: 0,
      peakPrefillTps: 0,
      totalTokens: 0,
      eval: {
        suite,
        accuracy: outcome.accuracy,
        correctCount: outcome.correctCount,
        totalQuestions: outcome.totalQuestions,
        datasetTotal: outcome.datasetTotal,
        failures: outcome.failures,
        dimAverages: outcome.dimAverages,
      },
    };
    state.status = cancel.signal.aborted ? "cancelled" : "done";
  } catch (e) {
    state.status = cancel.signal.aborted ? "cancelled" : "error";
    state.error = e instanceof Error ? e.message : String(e);
  }

  state.durationMs = Date.now() - state.startedAt;
  state.env = await collectBenchmarkEnv();
  if (!state.summary) {
    state.summary = {
      avgTps: 0,
      peakTps: 0,
      avgTtftMs: 0,
      bestTtftMs: 0,
      peakAggTps: 0,
      peakPrefillTps: 0,
      totalTokens: 0,
    };
  }
  // 已答出的题仍有价值（含取消 / 出错路径）。
  if (info.done > 0 && state.summary.eval) {
    state.summary.eval.totalQuestions = info.done;
    state.summary.eval.correctCount = info.correct;
    state.summary.eval.accuracy =
      info.done > 0 ? Number(((info.correct / info.done) * 100).toFixed(1)) : 0;
  }
  if (info.done > 0 || state.status === "error") {
    persistRun(state, { kind: "eval", rows: state.evalRows ?? [], summary: state.summary });
  }
}

/**
 * 质量回归运行（Palantir 启示 13：Bench-making over Bench-maxxing）。
 *
 * 从 quality_cases 表加载已标注案例（input + expected），对每个案例跑一次非流式推理，
 * 判定 output 是否包含 expected（简单 includes 匹配），更新用例的 lastResult。
 *
 * 与 eval 模式的区别：eval 跑公开题库（MMLU/GSM8K），quality 跑用户自己业务里的
 * 真实案例 —— 后者才反映"我的环境里模型好不好用"。
 */
async function executeQualityRun(
  runId: string,
  env: {
    base: string;
    apiKey: string;
    model: string;
    concurrency: number;
    cancel: AbortController;
    state: BenchmarkRunState;
  },
) {
  const { state, cancel } = env;
  const { base, apiKey, model, concurrency } = env;
  try {
    const cases = listAnnotatedCases();
    state.progress = { total: cases.length, done: 0, phase: "quality" };
    state.qualityRows = [];

    if (cases.length === 0) {
      state.status = "done";
      state.error = "没有已标注的质量用例（请在 Skills → 质量用例页标注 expected 后再跑）";
      state.summary = {
        avgTps: 0,
        peakTps: 0,
        avgTtftMs: 0,
        bestTtftMs: 0,
        peakAggTps: 0,
        peakPrefillTps: 0,
        totalTokens: 0,
        eval: {
          suite: "quality" as EvalSuiteId,
          accuracy: 0,
          correctCount: 0,
          totalQuestions: 0,
          datasetTotal: 0,
          failures: 0,
        },
      };
      state.durationMs = Date.now() - state.startedAt;
      state.env = await collectBenchmarkEnv();
      persistRun(state, { kind: "quality", rows: [], summary: state.summary });
      return;
    }

    let done = 0;
    let passed = 0;
    // 并发跑案例（与 eval 的 concurrency 同语义）
    const queue = [...cases];
    const workers = Array.from({ length: Math.min(concurrency, queue.length) }, async () => {
      while (queue.length > 0 && !cancel.signal.aborted) {
        const c = queue.shift()!;
        const result = await runOneQualityCase(base, apiKey, model, c, cancel.signal);
        state.qualityRows!.push(result);
        updateCaseResult(c.id, result.result);
        if (result.result === "pass") passed++;
        done++;
        state.progress = { total: cases.length, done, phase: "quality" };
      }
    });
    await Promise.all(workers);

    state.status = cancel.signal.aborted ? "cancelled" : "done";
    const accuracy = cases.length > 0 ? Number(((passed / cases.length) * 100).toFixed(1)) : 0;
    state.summary = {
      avgTps: 0,
      peakTps: 0,
      avgTtftMs: 0,
      bestTtftMs: 0,
      peakAggTps: 0,
      peakPrefillTps: 0,
      totalTokens: 0,
      eval: {
        suite: "quality" as EvalSuiteId,
        accuracy,
        correctCount: passed,
        totalQuestions: cases.length,
        datasetTotal: cases.length,
        failures: cases.length - passed,
      },
    };
  } catch (e) {
    state.status = cancel.signal.aborted ? "cancelled" : "error";
    state.error = e instanceof Error ? e.message : String(e);
  }

  state.durationMs = Date.now() - state.startedAt;
  state.env = await collectBenchmarkEnv();
  if (!state.summary) {
    state.summary = {
      avgTps: 0,
      peakTps: 0,
      avgTtftMs: 0,
      bestTtftMs: 0,
      peakAggTps: 0,
      peakPrefillTps: 0,
      totalTokens: 0,
    };
  }
  if ((state.qualityRows?.length ?? 0) > 0 || state.status === "error") {
    persistRun(state, { kind: "quality", rows: state.qualityRows ?? [], summary: state.summary });
  }
}

/** 跑单个质量案例：发非流式推理，判定 output 是否包含 expected。 */
async function runOneQualityCase(
  base: string,
  apiKey: string,
  model: string,
  c: QualityCase,
  cancel: AbortSignal,
): Promise<QualityCaseResult> {
  const expected = c.expected ?? "";
  const input = c.input;
  const { signal, cleanup } = combineSignals(cancel, 600_000);
  try {
    const res = await chatFetch(
      base,
      apiKey,
      {
        model,
        messages: [{ role: "user", content: input }],
        max_tokens: 512,
        temperature: 0,
      },
      signal,
    );
    if (!res.ok) {
      return {
        caseId: c.id,
        input: input.slice(0, 200),
        expected: expected.slice(0, 200),
        output: `(HTTP ${res.status})`,
        result: "skip",
      };
    }
    const json = (await res.json().catch(() => null)) as {
      choices?: { message?: { content?: string } }[];
    } | null;
    const output = stripThinkTags(json?.choices?.[0]?.message?.content ?? "");
    const result: "pass" | "fail" = expected && output.includes(expected) ? "pass" : "fail";
    return {
      caseId: c.id,
      input: input.slice(0, 200),
      expected: expected.slice(0, 200),
      output: output.slice(0, 500),
      result,
    };
  } catch {
    return {
      caseId: c.id,
      input: input.slice(0, 200),
      expected: expected.slice(0, 200),
      output: "(error)",
      result: "skip",
    };
  } finally {
    cleanup();
  }
}

async function executeRun(
  runId: string,
  env: {
    base: string;
    apiKey: string;
    model: string;
    genLength: number;
    batchSizes: number[];
    contexts: number[];
    temperature: number;
    cancel: AbortController;
    state: BenchmarkRunState;
  },
) {
  const { state, cancel } = env;
  const { base, apiKey, model, genLength, batchSizes, contexts, temperature } = env;
  const totalCombos = batchSizes.length * contexts.length;
  try {
    let done = 0;
    for (const batchSize of batchSizes) {
      for (let i = 0; i < contexts.length; i++) {
        if (cancel.signal.aborted) break;
        const ctx = contexts[i]!;
        state.progress = { total: totalCombos, done, phase: "warmup", currentContext: ctx };
        const outcome = await runBatch(
          base,
          apiKey,
          model,
          ctx,
          genLength,
          batchSize,
          temperature,
          cancel.signal,
        );
        if (outcome.hardError === "cancelled") break;
        if (outcome.hardError) throw new Error(outcome.hardError);
        state.rows.push(outcome.row);
        done++;
        state.progress = { total: totalCombos, done, phase: "measure", currentContext: ctx };
      }
      if (cancel.signal.aborted) break;
    }
    state.status = cancel.signal.aborted ? "cancelled" : "done";
  } catch (e) {
    state.status = cancel.signal.aborted ? "cancelled" : "error";
    state.error = e instanceof Error ? e.message : String(e);
  }

  state.durationMs = Date.now() - state.startedAt;
  state.env = await collectBenchmarkEnv();
  state.summary = summarize(state.rows);
  // 取消时已完成的档位仍有价值，一并落库。
  if (state.rows.length > 0 || state.status === "error") {
    persistRun(state, { kind: "speed", rows: state.rows, summary: state.summary });
  }
}

/**
 * 跨引擎并排对比（speed 模式专用）。
 *
 * 逐个把 INFERENCE_ENGINE 切到目标引擎并重启本地服务，对每个引擎各跑一遍速度扫描，
 * 每轮结束 executeRun 会按当前 engine 落库一条记录 —— 于是一次「对比」产生多条带
 * engine 标记的记录，前端按 engine 并排展示。模型若不适配某引擎（如 GGUF 喂给 vLLM），
 * 该引擎启动失败，记一条 error 记录后继续下一个，不中断整体对比。
 *
 * 跑完把全局引擎还原成用户原本的，避免把本地服务留在别的引擎上。
 */
async function runMultiEngineBenchmark(
  runId: string,
  input: {
    apiKey: string;
    requested: string;
    genLength: number;
    batchSizes: number[];
    contexts: number[];
    temperature: number;
    displayModel: string;
    engines: InferenceEngine[];
    cancel: AbortController;
    state: BenchmarkRunState;
  },
) {
  const original = getActiveInferenceEngine();
  const setup = await getSetupEnvironment();
  const found: Record<InferenceEngine, boolean> = {
    "llama.cpp": setup.llama.found,
    vllm: setup.vllm.found,
    sglang: setup.sglang.found,
    mlx: setup.mlx.found,
    strata: setup.strata.found,
  };
  const targetEngines = input.engines.filter((e) => found[e]);
  if (targetEngines.length === 0) {
    input.state.status = "error";
    input.state.error = "没有可用的本地引擎来对比（所选引擎均未安装）";
    return;
  }

  try {
    for (let i = 0; i < targetEngines.length; i++) {
      if (input.cancel.signal.aborted) break;
      const engine = targetEngines[i]!;
      updateSettings({ INFERENCE_ENGINE: engine });
      const restarted = await restartServer();
      if (!restarted.ok) {
        logEvent({
          level: "warn",
          source: "server",
          event: "benchmark.engine.skip",
          message: `跨引擎对比：引擎 ${engine} 启动失败，跳过`,
          detail: { engine, error: restarted.error },
        });
        // 记一条 error 记录，让对比视图能展示"该引擎为何没数据"。
        input.state.engine = engine;
        input.state.model = input.displayModel;
        input.state.status = "error";
        input.state.error = restarted.error || "引擎启动失败";
        input.state.rows = [];
        input.state.durationMs = 0;
        input.state.summary = undefined;
        input.state.env = await collectBenchmarkEnv();
        persistRun(input.state, { kind: "speed", rows: [], summary: null });
        continue;
      }
      const base = `http://localhost:${getActiveServerPort()}`;
      const requestModel = localBenchmarkModelId(input.requested);
      input.state.engine = engine;
      input.state.model = input.displayModel;
      input.state.params = {
        ...(input.state.params as Record<string, unknown>),
        requestModel,
      };
      input.state.rows = [];
      input.state.status = "running";
      input.state.progress = {
        total: input.batchSizes.length * input.contexts.length,
        done: 0,
        phase: `engine ${i + 1}/${targetEngines.length}: ${engine}`,
      };
      await executeRun(runId, {
        base,
        apiKey: input.apiKey,
        model: requestModel,
        genLength: input.genLength,
        batchSizes: input.batchSizes,
        contexts: input.contexts,
        temperature: input.temperature,
        cancel: input.cancel,
        state: input.state,
      });
      // executeRun 已按当前 engine 落库一条记录；继续下一个引擎。
    }
  } finally {
    // 还原用户原本的引擎，别把全局服务留在别的引擎上。
    if (getActiveInferenceEngine() !== original) {
      updateSettings({ INFERENCE_ENGINE: original });
      await restartServer().catch(() => {});
    }
  }
}

export function getBenchmarkRun(runId: string): BenchmarkRunState | null {
  return runs.get(runId)?.state ?? null;
}

export function cancelBenchmark(runId: string): { ok: boolean } {
  const run = runs.get(runId);
  if (!run || run.state.status !== "running") return { ok: false };
  run.cancel.abort(new Error("cancelled"));
  return { ok: true };
}

// ---------------------------------------------------------------------------
// 历史记录 CRUD
// ---------------------------------------------------------------------------

function parseRecord(r: typeof benchmarkRecords.$inferSelect): BenchmarkRecordRow {
  return {
    id: r.id,
    kind: r.kind,
    model: r.model,
    serverMode: r.serverMode,
    engine: r.engine,
    params: r.params ? JSON.parse(r.params) : null,
    rows: r.rows ? JSON.parse(r.rows) : null,
    summary: r.summary ? JSON.parse(r.summary) : null,
    env: r.env ? (JSON.parse(r.env) as BenchmarkEnv) : null,
    modelRef: r.modelRef ? (JSON.parse(r.modelRef) as BenchmarkModelRef) : null,
    status: r.status,
    durationMs: r.durationMs,
    error: r.error,
    createdAt: r.createdAt ?? 0,
  };
}

export function listBenchmarkRecords(): BenchmarkRecordRow[] {
  return db
    .select()
    .from(benchmarkRecords)
    .orderBy(desc(benchmarkRecords.createdAt))
    .all()
    .map(parseRecord);
}

export function deleteBenchmarkRecord(id: number): { ok: boolean } {
  db.delete(benchmarkRecords).where(eq(benchmarkRecords.id, id)).run();
  return { ok: true };
}

export function clearBenchmarkRecords(): { ok: boolean } {
  db.delete(benchmarkRecords).run();
  return { ok: true };
}
