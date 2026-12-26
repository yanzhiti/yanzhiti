/**
 * 难度感知模型路由器 —— 用路由小模型对任务做单 token 三选一分类
 * （easy / medium / hard），按难度档位选择对应模型，让简单任务走小模型
 * 省算力、复杂任务走大模型保质量。
 *
 * 复用 agent-router.ts 的路由小模型 server（ensureRouterServer），
 * 不另起实例 —— 工具路由与难度路由共享同一个分类小模型，端口、生命周期、
 * adopted 探测都由 agent-router.ts 统一管理。
 *
 * 工作方式（对齐 llama-cpp-classify 的单 token 分类）：
 * 1. 用户消息 → 一道三选一题（A=easy / B=medium / C=hard）；
 * 2. 路由小模型只做一次 next-token 概率读出，softmax 后得到三档概率与置信度；
 * 3. 按模式消费：
 *    - off：不介入；
 *    - shadow：只记录难度评估结果（攒数据验证准确率）；
 *    - route：按难度档位切换到用户配的模型，跑完恢复原配置。
 *
 * 模型引用格式（设置项 DIFFICULTY_MODEL_EASY/MEDIUM/HARD）：
 * - `local:<servedId>`：切到已启动的本地实例（轻量，只改 SERVED_ACTIVE_ID）
 * - `cloud:<providerId>:<modelId>`：切到云端模型（轻量，只改 VLLM_MODEL_NAME + SERVER_MODE）
 * - 空字符串：不覆盖该档位（用当前配置的模型）
 *
 * 失败语义：no_raise / fail-open —— 任何失败（模型没配、server 起不来、
 * 超时、引用格式非法）都返回 null 让 Agent 按原行为跑，绝不卡回合。
 */
import { classify as llamaClassify } from "@earendil-works/pi-ai/api/llama-cpp-classify";
import type { ClassifierContext, ClassifierModel } from "@earendil-works/pi-ai";

import { logEvent } from "./app-log";
import { getSetting, updateSettings } from "./db/settings";
import {
  ensureRouterServer,
  routerModelPath,
  routerTimeoutMs,
  getRouterServerStatus,
} from "./agent-router";
import * as Served from "./model-servers";
import { activateCloudProvider, activeProviderId } from "./cloud-providers";
import { detectDifficultyCacheMax } from "./difficulty-cache-max-detector";
import { detectDifficultyCacheTtl } from "./difficulty-cache-ttl-detector";

// ---------------------------------------------------------------------------
// 配置
// ---------------------------------------------------------------------------

export type DifficultyMode = "off" | "shadow" | "route";
export type DifficultyLevel = "easy" | "medium" | "hard";

export function difficultyMode(): DifficultyMode {
  const raw = getSetting("DIFFICULTY_MODE");
  return raw === "shadow" || raw === "route" ? raw : "off";
}

/** 取某档位配的模型引用（空 = 不覆盖）。 */
export function difficultyModelFor(level: DifficultyLevel): string {
  const key =
    level === "easy"
      ? "DIFFICULTY_MODEL_EASY"
      : level === "medium"
        ? "DIFFICULTY_MODEL_MEDIUM"
        : "DIFFICULTY_MODEL_HARD";
  return (getSetting(key) || "").trim();
}

// ---------------------------------------------------------------------------
// 难度分类（三选一 → 概率分布）
// ---------------------------------------------------------------------------

const difficultyCache = new Map<string, { at: number; result: DifficultyClassifyResult }>();

function difficultyCacheKey(task: string): string {
  return task.trim().slice(0, 500);
}

function difficultyCachePut(key: string, result: DifficultyClassifyResult): void {
  if (difficultyCache.size >= detectDifficultyCacheMax(difficultyCache.size)) {
    const oldest = difficultyCache.keys().next().value;
    if (oldest != null) difficultyCache.delete(oldest);
  }
  difficultyCache.set(key, { at: Date.now(), result });
}

function difficultyCacheGet(key: string): DifficultyClassifyResult | undefined {
  const hit = difficultyCache.get(key);
  if (!hit) return undefined;
  if (Date.now() - hit.at > detectDifficultyCacheTtl(difficultyCache.size)) {
    difficultyCache.delete(key);
    return undefined;
  }
  return hit.result;
}

/** 测试辅助：清空难度缓存。 */
export function resetDifficultyCache(): void {
  difficultyCache.clear();
}

/** 测试辅助：重置并发切换计数器。 */
export function resetDifficultyConcurrencyGuard(): void {
  activeDifficultySwitches = 0;
}

export type DifficultyClassifyResult =
  | {
      ok: true;
      level: DifficultyLevel;
      probs: Record<string, number>;
      confidence: number;
      seconds: number;
      cached?: boolean;
    }
  | { ok: false; code: string; error: string };

function buildClassifierModel(port: number): ClassifierModel<"llama-cpp-classify"> {
  return {
    id: "yanzhiti-router",
    name: "YANZHITI Router",
    type: "classifier",
    api: "llama-cpp-classify",
    provider: "yanzhiti-router",
    baseUrl: `http://127.0.0.1:${port}/v1`,
    input: ["text"],
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: 8192,
  };
}

/**
 * 问路由小模型一道「这个任务有多难」的三选一题。no_raise：任何失败返回
 * { ok:false, code, error }。
 */
export async function classifyDifficulty(task: string): Promise<DifficultyClassifyResult> {
  const text = task.trim();
  if (!text) return { ok: false, code: "difficulty_bad_request", error: "task 为空" };

  const key = difficultyCacheKey(text);
  const cached = difficultyCacheGet(key);
  if (cached) return cached.ok ? { ...cached, cached: true } : cached;

  // 复用工具路由的小模型 server（不另起实例）。
  const server = await ensureRouterServer();
  if (!server.ok)
    return {
      ok: false,
      code: "difficulty_router_not_running",
      error: server.error ?? "路由小模型未运行",
    };
  const port = getRouterServerStatus().port;
  if (port == null)
    return { ok: false, code: "difficulty_router_not_running", error: "路由端口未知" };

  const context: ClassifierContext = {
    state: { task: text },
    questions: {
      pick: {
        type: "choice",
        instructions:
          "The task in the state is the user's latest request to a coding assistant. " +
          "Rate its difficulty: 'easy' = a single straightforward action or factual answer; " +
          "'medium' = a few steps with some reasoning but well-trodden path; " +
          "'hard' = multi-step, requires deep reasoning, exploration, or unfamiliar domain. " +
          "Pick the single best rating.",
        criteria: {
          easy: "Single straightforward action, factual answer, or trivial lookup",
          medium: "A few steps with some reasoning, but a well-trodden path",
          hard: "Multi-step, deep reasoning, exploration, or unfamiliar domain",
        },
      },
    },
  };

  const started = Date.now();
  const timeoutMs = routerTimeoutMs();
  let result: Awaited<ReturnType<typeof llamaClassify>> | null;
  try {
    let timer: ReturnType<typeof setTimeout> | undefined;
    result = await Promise.race([
      llamaClassify(buildClassifierModel(port), context, {
        timeoutMs,
        maxRetries: 0,
        temperature: 1,
      }).catch((e) => {
        logEvent({
          source: "agent",
          level: "warn",
          event: "difficulty_router.classify_internal_failed",
          message: `分类器调用失败：${e instanceof Error ? e.message : String(e)}`,
        });
        return null;
      }),
      new Promise<null>((resolve) => {
        timer = setTimeout(() => resolve(null), timeoutMs * 2);
      }),
    ]);
    if (timer) clearTimeout(timer);
  } catch (err) {
    const error = err instanceof Error ? err.message : String(err);
    logEvent({
      source: "agent",
      level: "warn",
      event: "difficulty_router.classify_error",
      message: error,
    });
    return { ok: false, code: "difficulty_classify_error", error };
  }

  if (!result)
    return { ok: false, code: "difficulty_timeout", error: `难度分类超时（>${timeoutMs * 2}ms）` };
  if (result.stopReason !== "stop") {
    return {
      ok: false,
      code: "difficulty_classify_error",
      error: result.errorMessage ?? "难度分类失败",
    };
  }
  const answer = result.answers?.pick;
  if (!answer || answer.type !== "choice") {
    return { ok: false, code: "difficulty_bad_response", error: "难度分类返回缺少 choice 答案" };
  }
  const level = answer.choice as DifficultyLevel;
  if (level !== "easy" && level !== "medium" && level !== "hard") {
    return {
      ok: false,
      code: "difficulty_bad_response",
      error: `难度分类返回未知档位：${answer.choice}`,
    };
  }
  const seconds = (Date.now() - started) / 1000;
  const evaluation: DifficultyClassifyResult = {
    ok: true,
    level,
    probs: answer.probabilities,
    confidence: answer.confidence,
    seconds,
  };
  difficultyCachePut(key, evaluation);
  return evaluation;
}

// ---------------------------------------------------------------------------
// 模型引用解析与临时切换
// ---------------------------------------------------------------------------

/** 解析模型引用字符串。 */
export function parseModelRef(
  ref: string,
):
  | { kind: "local"; servedId: string }
  | { kind: "cloud"; providerId: string; modelId: string }
  | null {
  const r = ref.trim();
  if (!r) return null;
  if (r.startsWith("local:")) {
    const servedId = r.slice(6).trim();
    if (!servedId) return null;
    return { kind: "local", servedId };
  }
  if (r.startsWith("cloud:")) {
    const rest = r.slice(6).trim();
    const sep = rest.indexOf(":");
    if (sep <= 0 || sep >= rest.length - 1) return null;
    return { kind: "cloud", providerId: rest.slice(0, sep), modelId: rest.slice(sep + 1) };
  }
  return null;
}

/** 当前生效的模型引用（用于判断是否需要切换）。 */
export function currentModelRef(): string {
  if (getSetting("SERVER_MODE") === "local") {
    const id = getSetting("SERVED_ACTIVE_ID");
    if (id) return `local:${id}`;
    return "";
  }
  const pid = activeProviderId();
  const model = getSetting("VLLM_MODEL_NAME");
  if (pid && model) return `cloud:${pid}:${model}`;
  return "";
}

/**
 * 并发保护：applyDifficultyModel 修改的是全局设置（SERVER_MODE / CHAT_MODEL 等），
 * 不同 conversation 的 agent turn 可以并发运行（trigger / automation / 用户新开会话）。
 * 两个 turn 同时切换会互相覆盖全局模型设置，且 restore 快照会交叉恢复导致设置错乱：
 *   turn A 切到 X (snapshot_A=orig) → turn B 切到 Y (snapshot_B=X) →
 *   turn A restore→orig → turn B restore→X  ← 最终设置是 X 而非 orig。
 * 用计数器跟踪活跃切换数：已有活跃切换时，新 turn 跳过切换（保守策略，不切优于设置错乱）。
 */
let activeDifficultySwitches = 0;

/**
 * 临时切换到目标模型，返回恢复函数。调用方必须在 try/finally 里调恢复函数。
 *
 * 切换语义：
 * - local:<servedId>：要求该实例已启动（状态 running），否则不切（避免冷启动延迟）。
 * - cloud:<providerId>:<modelId>：直接切（只改设置，轻量）。
 * - 与当前模型相同：不切，恢复函数是 no-op。
 *
 * 返回 null = 不切换（引用非法 / 实例未启动 / 与当前相同 / 已有并发切换持有），调用方按原模型跑。
 */
export function applyDifficultyModel(ref: string): { restore: () => void } | null {
  const target = parseModelRef(ref);
  if (!target) return null;

  // 与当前相同：不切。
  if (ref === currentModelRef()) return null;

  // 并发保护：已有其他 turn 持有活跃切换，跳过（避免全局设置交叉覆盖）。
  if (activeDifficultySwitches > 0) {
    logEvent({
      level: "info",
      source: "router",
      event: "difficulty.model.concurrent_skip",
      message: `难度路由跳过切换：已有 ${activeDifficultySwitches} 个并发切换活跃，保持当前模型`,
      detail: { ref, active: activeDifficultySwitches },
    });
    return null;
  }

  // 保存当前设置快照（只存切换会改的字段）。
  const snapshot: Record<string, string> = {
    SERVER_MODE: getSetting("SERVER_MODE"),
    SERVED_ACTIVE_ID: getSetting("SERVED_ACTIVE_ID"),
    CHAT_MODEL: getSetting("CHAT_MODEL"),
    VLLM_MODEL_NAME: getSetting("VLLM_MODEL_NAME"),
    INFERENCE_ENGINE: getSetting("INFERENCE_ENGINE"),
    LOCAL_MODEL_PATH: getSetting("LOCAL_MODEL_PATH"),
    LOCAL_MODEL_NAME: getSetting("LOCAL_MODEL_NAME"),
    MLX_MODEL: getSetting("MLX_MODEL"),
    CLOUD_PROVIDER: getSetting("CLOUD_PROVIDER"),
    VLLM_API_BASE: getSetting("VLLM_API_BASE"),
    VLLM_API_KEY: getSetting("VLLM_API_KEY"),
    CLOUD_MODELS: getSetting("CLOUD_MODELS"),
  };
  let changed = false;

  if (target.kind === "local") {
    const served = Served.getServedModel(target.servedId);
    if (!served || served.status !== "running") {
      logEvent({
        level: "info",
        source: "router",
        event: "difficulty.model.not_ready",
        message: `难度路由目标实例未启动：${target.servedId}，保持当前模型`,
        detail: { ref, status: served?.status ?? "not_found" },
      });
      return null;
    }
    let result: { ok: boolean; error?: string };
    try {
      result = Served.setActiveServedId(target.servedId);
    } catch (switchErr) {
      // setActiveServedId 内部 updateSettings 可能因 DB 锁定抛异常，
      // 设置可能已部分切换，用快照恢复。
      logEvent({
        level: "warn",
        source: "router",
        event: "difficulty.model.switch_threw",
        message: `难度路由切换本地实例异常，恢复快照：${switchErr instanceof Error ? switchErr.message : String(switchErr)}`,
        detail: { ref },
      });
      try {
        updateSettings(snapshot);
      } catch {
        /* DB 仍锁定 */
      }
      return null;
    }
    if (!result.ok) {
      logEvent({
        level: "warn",
        source: "router",
        event: "difficulty.model.switch_failed",
        message: `难度路由切换本地实例失败：${result.error ?? ""}`,
        detail: { ref },
      });
      return null;
    }
    changed = true;
  } else {
    // cloud:<providerId>:<modelId>
    const activated = activateCloudProvider(target.providerId);
    if (!activated.ok) {
      logEvent({
        level: "warn",
        source: "router",
        event: "difficulty.model.switch_failed",
        message: `难度路由切换云服务商失败：${activated.error ?? ""}`,
        detail: { ref },
      });
      return null;
    }
    try {
      updateSettings({
        VLLM_MODEL_NAME: target.modelId,
        CHAT_MODEL: target.modelId,
        SERVER_MODE: "remote",
        SERVED_ACTIVE_ID: "",
      });
    } catch (updateErr) {
      // updateSettings 失败（DB 锁定）：activateCloudProvider 已改了 4 个设置项，
      // 必须用快照恢复，否则设置卡在半切换状态（云服务商激活但模型名未更新）。
      logEvent({
        level: "warn",
        source: "router",
        event: "difficulty.model.update_failed",
        message: `难度路由 updateSettings 失败，恢复快照：${updateErr instanceof Error ? updateErr.message : String(updateErr)}`,
        detail: { ref },
      });
      try {
        updateSettings(snapshot);
      } catch {
        /* DB 仍锁定，下次 routeDifficulty 会重新评估 */
      }
      return null;
    }
    changed = true;
  }

  if (!changed) return null;

  activeDifficultySwitches++;
  return {
    restore: () => {
      activeDifficultySwitches = Math.max(0, activeDifficultySwitches - 1);
      try {
        updateSettings(snapshot);
        // 恢复 DB 设置后还要同步内存端口覆盖：setActiveServedId 切换本地模型时
        // 调 syncActivePort 设了 activePortOverride（内存变量），updateSettings
        // 不会恢复它。不调的话 getActiveServerPort 仍返回切换后模型的端口，
        // 下次推理请求会连到错误端口。
        Served.syncActivePort();
      } catch (error) {
        logEvent({
          level: "warn",
          source: "router",
          event: "difficulty.model.restore_failed",
          message: `难度路由恢复原模型失败：${error instanceof Error ? error.message : String(error)}`,
        });
      }
    },
  };
}

// ---------------------------------------------------------------------------
// 高层路由决策（Agent 回合入口调用）
// ---------------------------------------------------------------------------

export type DifficultyRoute =
  | { kind: "shadow"; level: DifficultyLevel; confidence: number; seconds: number; cached: boolean }
  | {
      kind: "route";
      level: DifficultyLevel;
      /** 实际切换到的模型引用（null = 目标档位未配 / 与当前相同，没切）。 */
      appliedRef: string | null;
      restore: (() => void) | null;
      confidence: number;
      seconds: number;
      cached: boolean;
    };

/**
 * 跑一次难度路由并给出本轮消费方式。
 *
 * 返回 null = 不介入（off / 失败 fail-open），Agent 按原行为跑。
 */
export async function routeDifficulty(task: string): Promise<DifficultyRoute | null> {
  const mode = difficultyMode();
  if (mode === "off") return null;

  const r = await classifyDifficulty(task);
  if (!r.ok) {
    logEvent({
      level: "warn",
      source: "router",
      event: "difficulty.classify.failed",
      message: `难度路由失败，保持当前模型：${r.error}`,
      detail: { code: r.code },
    });
    return null;
  }

  logEvent({
    level: "info",
    source: "router",
    event: "difficulty.classify.ok",
    message: `难度路由：${r.level}（confidence=${r.confidence.toFixed(3)}，${r.seconds.toFixed(2)}s${r.cached ? "，缓存命中" : ""}）`,
    detail: { level: r.level, confidence: r.confidence, seconds: r.seconds, mode },
  });

  if (mode === "shadow") {
    return {
      kind: "shadow",
      level: r.level,
      confidence: r.confidence,
      seconds: r.seconds,
      cached: !!r.cached,
    };
  }

  // route：按难度档位选模型引用。
  const ref = difficultyModelFor(r.level);
  if (!ref) {
    // 该档位未配模型：不切，但记录评估结果。
    return {
      kind: "route",
      level: r.level,
      appliedRef: null,
      restore: null,
      confidence: r.confidence,
      seconds: r.seconds,
      cached: !!r.cached,
    };
  }

  const applied = applyDifficultyModel(ref);
  return {
    kind: "route",
    level: r.level,
    appliedRef: applied ? ref : null,
    restore: applied?.restore ?? null,
    confidence: r.confidence,
    seconds: r.seconds,
    cached: !!r.cached,
  };
}

// ---------------------------------------------------------------------------
// 状态查询（供前端展示）
// ---------------------------------------------------------------------------

export interface DifficultyRouterState {
  mode: DifficultyMode;
  routerModelPath: string;
  routerReady: boolean;
  models: {
    easy: string;
    medium: string;
    hard: string;
  };
  currentModel: string;
}

export function getDifficultyRouterState(): DifficultyRouterState {
  try {
    return {
      mode: difficultyMode(),
      routerModelPath: routerModelPath(),
      routerReady: getRouterServerStatus().port != null,
      models: {
        easy: difficultyModelFor("easy"),
        medium: difficultyModelFor("medium"),
        hard: difficultyModelFor("hard"),
      },
      currentModel: currentModelRef(),
    };
  } catch {
    return {
      mode: "off",
      routerModelPath: "",
      routerReady: false,
      models: { easy: "", medium: "", hard: "" },
      currentModel: "",
    };
  }
}
