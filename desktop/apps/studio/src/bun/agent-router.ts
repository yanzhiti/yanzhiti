/**
 * Agent 工具路由器 —— 用本地小 GGUF 分类模型（choice 类，如 JEV/Qwen 小模型）
 * 在主模型请求发出前预判「这一轮该用哪个工具」，据此裁剪发给主模型的工具集，
 * 缩短 prefill、加快首字响应。
 *
 * 工作方式（对齐 llama-cpp-classify 的单 token 分类）：
 * 1. 用户消息 + 工具清单（名字 + 一句话摘要）→ 一道封闭选择题（A/B/C… 单 token 标签）；
 * 2. 路由小模型只做一次 next-token 概率读出（/completion + n_probs），
 *    softmax 后得到每个工具的概率与置信度 —— 不生成、不流式，几百 token 的
 *    prefill 在 0.5-2B 小模型上是百毫秒级；
 * 3. 按模式消费结果：
 *    - off：完全不介入；
 *    - shadow：全量工具照发，路由结果只记录（先攒一致性数据）；
 *    - trim：把工具集裁到「常驻核心 ∪ 本会话用过/预判过的」，其余不发给主模型。
 *
 * trim 的缓存安全性：裁剪集**单调增长**（核心工具固定；模型实际调用过的和路由器
 * 预判过的只增不减），llama.cpp 的前缀缓存（cache_prompt）始终命中，长会话不退化。
 * pi-agent-core 的 toolsAdded/toolsRemoved diff 会把变化声明进 transcript，
 * 主模型始终知道当前可用工具的真实清单。
 *
 * 失败语义：no_raise / fail-open —— 路由器任何失败（模型没配、server 起不来、
 * 超时、响应异常）都返回 null 让 Agent 按原行为跑全量工具，绝不卡回合。
 */
import { existsSync } from "fs";
import { createServer as createTcpServer } from "node:net";
import type { EventEmitter } from "node:events";
import { createHash } from "node:crypto";

import { classify as llamaClassify } from "@earendil-works/pi-ai/api/llama-cpp-classify";
import type { ClassifierContext, ClassifierModel } from "@earendil-works/pi-ai";

import { logEvent } from "./app-log";
import { getSetting } from "./db/settings";
import { createRuntime, type Runtime } from "./runtimes";
import { detectFingerprintTtl, detectFingerprintMax } from "./fingerprint-cache-params-detector";

// ---------------------------------------------------------------------------
// 配置（设置键，DEFAULTS 见 db/settings.ts）
// ---------------------------------------------------------------------------

export type RouterMode = "off" | "shadow" | "trim";

export function routerMode(): RouterMode {
  const raw = getSetting("ROUTER_MODE");
  // 默认 trim（快速路由）：off / shadow / trim 都是用户可显式选择的合法值；
  // 只有未设置或非法值才回落到默认档 trim（与 DEFAULTS 一致）。
  return raw === "off" || raw === "shadow" || raw === "trim" ? raw : "trim";
}

export function routerModelPath(): string {
  return (getSetting("ROUTER_MODEL_PATH") || "").trim();
}

export function routerTimeoutMs(): number {
  const n = Number(getSetting("ROUTER_TIMEOUT_MS"));
  return Number.isFinite(n) && n >= 300 && n <= 10_000 ? n : 1500;
}

/** 06-5 努力档位（对齐 HarnessPro 五档思路的轻量版三档）：按任务复杂度分配工具预算。 */
export function effortProfile(): "lite" | "standard" | "deep" {
  const p = getSetting("AGENT_EFFORT_PROFILE");
  return p === "lite" || p === "deep" ? p : "standard";
}

/** 累积集上限：防长会话无限膨胀（超过后路由建议不再新增，已有工具保持）。 */
export function routerMaxTools(): number {
  // 06-5 努力档位覆盖：lite=12（简单任务收紧，少探索）、deep=32（复杂任务放宽，多探索）
  const profile = effortProfile();
  if (profile === "lite") return 12;
  if (profile === "deep") return 32;
  // standard：尊重用户显式设的 ROUTER_MAX_TOOLS
  const n = Number(getSetting("ROUTER_MAX_TOOLS"));
  return Number.isFinite(n) && n >= 8 && n <= 64 ? n : 16;
}

/**
 * trim 模式的常驻核心工具：每轮都发给主模型，不参与裁剪。
 * 选择标准：高频只读/交互类 + 保持稳定（保前缀缓存）。工具集很小时
 * （核心集已覆盖大部分场景）裁剪自然退化为「全量」。
 */
export const CORE_TOOLS: readonly string[] = [
  "read_file",
  "list_dir",
  "glob",
  "grep",
  "think",
  "ask_user",
  "todo_write",
];

/**
 * K1（第六批）：超窗裁剪时无条件保留的执行/读写类工具。
 * Z1 取证：CORE_TOOLS 缺 bash/write_file/edit_file，裁剪后模型调用它们直接
 * "Tool bash not found"（Z2 实测 52 次，且照计 200 上限）——故执行/读写工具必须硬保留，
 * 与本轮已用工具一起构成裁剪保留集。仅用于 trimToolsForOverflow，不改 routeAgentTools
 * 的路由语义（那条路径有预判/累计逻辑，核心集口径不同）。
 */
export const CORE_TOOLS_HARD_KEEP: readonly string[] = [
  ...CORE_TOOLS,
  "bash",
  "write_file",
  "edit_file",
  "apply_patch",
  // 弱模型长任务高频调用这三件（打点/收网/找回被压缩的工具结果）。
  // 弱模型兜底集已保留它们，若超窗裁剪再裁掉并补 stub，会出现
  // "本轮暂不可用 → 下一轮恢复" 但实际每轮都被裁的矛盾，模型反复空转
  // （实测 452：search_history 两次拿到 stub，最终只读空转兜底收尾）。
  "checkpoint",
  "rewind",
  "search_history",
  // 派 explore 子智能体是弱模型突破 12K 主窗口、真正读源码并汇总的最有效路径；
  // 裁掉后模型会反复 "Tool task not found"（实测 458）并在列目录阶段空转兜底。
  "task",
  // PPT / 图片任务验证产物截图用（实测 463/464 连续 "Tool view_image not found"）；
  // 工具未注册时（模型不支持图片）trimToolsForOverflow 自然忽略，无副作用。
  "view_image",
];

/**
 * 超窗兜底的确定性工具裁剪：不依赖路由小模型（ROUTER_MODEL_PATH 常未配置、
 * 路由 fail-open 放行全量工具 = 63+ 个定义、~13K token 固定开销顶爆窗口）。
 *
 * 保留：CORE_TOOLS（高频只读/交互）+ 本轮已用工具（模型已在用，不能突然拿掉）。
 * 裁掉：其余工具定义。只减 tool schema token，不动消息历史，安全可逆
 * （下一轮 prompt 会从 routerFullTools 快照恢复全量）。
 *
 * 返回 null 表示无需裁剪（工具本就很少 / 裁完没有净收益）。
 */
export function trimToolsForOverflow<T extends { name: string }>(
  tools: T[],
  usedToolNames: Iterable<string>,
): T[] | null {
  if (tools.length <= 12) return null; // 工具少，裁了省不了多少，还丢能力
  // K1：用硬保留集（含执行/读写类），不再只用 CORE_TOOLS——否则 bash 等被裁后
  // 模型反复调 "not found" 并白耗 200 上限（Z1/Z2）。
  const core = new Set(CORE_TOOLS_HARD_KEEP);
  const used = new Set(usedToolNames);
  const allow = new Set<string>();
  for (const t of tools) if (core.has(t.name) || used.has(t.name)) allow.add(t.name);
  if (allow.size >= tools.length) return null; // 全都在保留集里，没得裁
  const kept = tools.filter((t) => allow.has(t.name));
  return kept.length >= 4 ? kept : null; // 至少留 4 个，别把工具集削空
}

// ---------------------------------------------------------------------------
// 路由小模型 server（独立 llama.cpp 实例，固定端口段，绝不顶掉主模型）
// ---------------------------------------------------------------------------

/**
 * 固定端口基线（与图片服务 19782 同段的附属服务端口）。路由 server 是「影子
 * 通道」：必须与主模型 server 并存，所以不能走引擎端口分配器（会跟主模型抢
 * 8080 段、骗过外部集成），也不能改活动实例端口覆盖。被占时先探测身份：
 * 服务名匹配（yanzhiti-router）视为上次实例残留，直接复用（adopted）。
 */
const ROUTER_PORT_BASE = 19783;
const ROUTER_PORT_SPAN = 20;
const ROUTER_SERVED_NAME = "yanzhiti-router";
/** 空闲多久自动停掉路由小模型（内存还给主模型）。 */
const ROUTER_IDLE_STOP_MS = 5 * 60_000;

let routerRuntime: Runtime | null = null;
/** adopted = 端口上是别人（上次运行）留下的进程，我们没有 runtime 句柄、也停不掉它。 */
let routerAdopted = false;
let routerPort: number | null = null;
let routerStarting: Promise<{ ok: boolean; error?: string }> | null = null;
let routerLastUsed = 0;

function portInUse(port: number): Promise<boolean> {
  return new Promise((resolve) => {
    const probe = createTcpServer();
    const events = probe as unknown as EventEmitter;
    events.once("error", () => resolve(true));
    events.once("listening", () => probe.close(() => resolve(false)));
    probe.listen(port, "127.0.0.1");
  });
}

/** 端口上的 llama-server 是不是我们的路由实例（按服务名判断）。 */
async function portIsOurs(port: number): Promise<boolean> {
  try {
    const res = await fetch(`http://127.0.0.1:${port}/v1/models`, {
      signal: AbortSignal.timeout(1200),
    });
    if (!res.ok) return false;
    const body = (await res.json()) as { data?: { id?: string }[] };
    return (body.data ?? []).some((m) => m?.id === ROUTER_SERVED_NAME);
  } catch {
    return false;
  }
}

async function findRouterPort(): Promise<{ port: number; adopted: boolean } | null> {
  for (let port = ROUTER_PORT_BASE; port < ROUTER_PORT_BASE + ROUTER_PORT_SPAN; port++) {
    if (await portIsOurs(port)) return { port, adopted: true };
    if (!(await portInUse(port))) return { port, adopted: false };
  }
  return null;
}

function markRouterUsed(): void {
  routerLastUsed = Date.now();
}

const idleWatch = setInterval(() => {
  if (routerRuntime && Date.now() - routerLastUsed > ROUTER_IDLE_STOP_MS) {
    void stopRouterServer("idle");
  }
}, 60_000);
idleWatch.unref?.();

/**
 * 确保路由小模型 server 在跑。幂等：并发调用共享同一个启动 promise；
 * 已在跑只是刷新活跃时间。失败 no_raise 返回 { ok:false, error }。
 */
export async function ensureRouterServer(): Promise<{
  ok: boolean;
  error?: string;
  code?: string;
}> {
  markRouterUsed();
  if (routerStarting) return routerStarting;

  const modelPath = routerModelPath();
  // code 用于区分永久性配置缺失与瞬态服务未起（见 routeAgentTools 的日志降频）。
  if (!modelPath)
    return { ok: false, error: "ROUTER_MODEL_PATH 未配置", code: "router_not_configured" };
  if (!existsSync(modelPath))
    return { ok: false, error: `路由模型不存在：${modelPath}`, code: "router_model_missing" };

  // adopted 实例：探活通过就继续用（我们停不掉它，但服务等价）。
  if (routerAdopted && routerPort != null && (await portIsOurs(routerPort))) {
    return { ok: true };
  }
  if (routerRuntime) {
    const status = routerRuntime.getStatus();
    if (status === "running") return { ok: true };
    // 挂了 / 停了：丢弃句柄，走重启。
    routerRuntime = null;
    routerPort = null;
  }

  routerStarting = (async () => {
    const slot = await findRouterPort();
    if (!slot)
      return { ok: false, error: `路由端口段 ${ROUTER_PORT_BASE}+${ROUTER_PORT_SPAN} 都被占用` };
    if (slot.adopted) {
      routerRuntime = null;
      routerAdopted = true;
      routerPort = slot.port;
      logEvent({
        level: "info",
        source: "router",
        event: "router.server.adopted",
        message: `复用残留的路由小模型实例（端口 ${slot.port}）`,
        detail: { port: slot.port, modelPath },
      });
      return { ok: true };
    }
    const runtime = createRuntime("llama.cpp", {
      model: modelPath,
      port: String(slot.port),
      servedName: ROUTER_SERVED_NAME,
    });
    const started = await runtime.start();
    if (!started.ok) {
      logEvent({
        level: "warn",
        source: "router",
        event: "router.server.start_failed",
        message: started.error ?? "路由小模型启动失败",
        detail: { port: slot.port, modelPath },
      });
      return { ok: false, error: started.error ?? "路由小模型启动失败" };
    }
    routerRuntime = runtime;
    routerAdopted = false;
    routerPort = slot.port;
    logEvent({
      level: "info",
      source: "router",
      event: "router.server.started",
      message: `路由小模型已启动（端口 ${slot.port}）`,
      detail: { port: slot.port, modelPath },
    });
    return { ok: true };
  })();

  try {
    return await routerStarting;
  } finally {
    routerStarting = null;
  }
}

/** 停掉路由小模型（只停自己 spawn 的；adopted 的残留进程无从下手，记一条日志）。 */
export async function stopRouterServer(reason = "manual"): Promise<{ ok: boolean }> {
  const runtime = routerRuntime;
  const port = routerPort;
  routerRuntime = null;
  routerPort = null;
  routerAdopted = false;
  if (!runtime) {
    if (port != null) {
      logEvent({
        level: "info",
        source: "router",
        event: "router.server.adopted_skip_stop",
        message: `复用的实例不由本进程停止（端口 ${port}）`,
      });
    }
    return { ok: true };
  }
  await runtime.stop();
  logEvent({
    level: "info",
    source: "router",
    event: "router.server.stopped",
    message: `路由小模型已停止（${reason}）`,
    detail: { port },
  });
  return { ok: true };
}

export function getRouterServerStatus(): {
  running: boolean;
  starting: boolean;
  port: number | null;
  adopted: boolean;
} {
  const running = routerAdopted ? routerPort != null : routerRuntime?.getStatus() === "running";
  return { running, starting: routerStarting != null, port: routerPort, adopted: routerAdopted };
}

// ---------------------------------------------------------------------------
// 分类调用（封闭选择题 → 概率分布）
// ---------------------------------------------------------------------------

/** 分类菜单上限：单 token 标签一共 62 个（A-Z a-z 0-9），工具 + "none" 最多 62。 */
const MENU_LIMIT = 61;
/** 工具摘要进入菜单前的截断长度：菜单 prefill 是小模型的直接成本。 */
const SUMMARY_LIMIT = 90;

export type ToolChoiceResult =
  | {
      ok: true;
      /** 概率最高的选项：工具名或 "none"。 */
      topTool: string;
      /** 每个选项 id → 概率（0~1，总和 ≈ 1）。 */
      probs: Record<string, number>;
      /** peakConfidence 口径（(n·peak−1)/(n−1)），选项多时天然变小。 */
      confidence: number;
      seconds: number;
      cached?: boolean;
    }
  | { ok: false; code: string; error: string };

/** 指纹缓存：同一 (task, 工具集) 短时间内不重复评估（连续轮次的重试/续跑）。 */

const choiceCache = new Map<string, { at: number; result: ToolChoiceResult }>();

function cacheKey(task: string, mode: string, toolNames: string[]): string {
  return createHash("sha256")
    .update(JSON.stringify([task, mode, toolNames]))
    .digest("hex");
}

function cachePut(key: string, result: ToolChoiceResult): void {
  if (choiceCache.size >= detectFingerprintMax(choiceCache.size, 128)) {
    const oldest = choiceCache.keys().next().value;
    if (oldest != null) choiceCache.delete(oldest);
  }
  choiceCache.set(key, { at: Date.now(), result });
}

function cacheGet(key: string): ToolChoiceResult | undefined {
  const hit = choiceCache.get(key);
  if (!hit) return undefined;
  if (Date.now() - hit.at > detectFingerprintTtl(choiceCache.size)) {
    choiceCache.delete(key);
    return undefined;
  }
  return hit.result;
}

/** 测试辅助：清空指纹缓存。 */
export function resetRouterCache(): void {
  choiceCache.clear();
}

function buildClassifierModel(port: number): ClassifierModel<"llama-cpp-classify"> {
  return {
    id: ROUTER_SERVED_NAME,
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
 * 问路由小模型一道「该用哪个工具」的选择题。no_raise：任何失败返回
 * { ok:false, code, error }。菜单超上限时截断（保序，MCP 工具排后面）。
 */
export async function classifyToolChoice(input: {
  task: string;
  mode: string;
  tools: { name: string; description: string }[];
}): Promise<ToolChoiceResult> {
  if (!input.task.trim()) return { ok: false, code: "router_bad_request", error: "task 为空" };
  if (!input.tools.length) return { ok: false, code: "router_bad_request", error: "工具集为空" };

  const menu = input.tools.slice(0, MENU_LIMIT);
  if (input.tools.length > MENU_LIMIT) {
    logEvent({
      level: "info",
      source: "router",
      event: "router.menu.truncated",
      message: `工具数 ${input.tools.length} 超过菜单上限 ${MENU_LIMIT}，截断`,
      detail: { total: input.tools.length },
    });
  }

  const key = cacheKey(
    input.task,
    input.mode,
    menu.map((t) => t.name),
  );
  const cached = cacheGet(key);
  if (cached) return cached.ok ? { ...cached, cached: true } : cached;

  const server = await ensureRouterServer();
  if (!server.ok)
    return {
      ok: false,
      code: server.code ?? "router_not_running",
      error: server.error ?? "路由小模型未运行",
    };
  const port = routerPort;
  if (port == null) return { ok: false, code: "router_not_running", error: "路由端口未知" };

  const criteria: Record<string, string> = {};
  for (const tool of menu) {
    const summary = (tool.description || tool.name).trim().slice(0, SUMMARY_LIMIT);
    criteria[tool.name] = summary;
  }
  criteria["none"] = "不需要任何工具：直接回答、继续对话或澄清需求";
  const context: ClassifierContext = {
    state: { task: input.task, agent_mode: input.mode },
    questions: {
      pick: {
        type: "choice",
        instructions:
          "The task in the state is the user's latest request to a coding assistant. " +
          "Which tool should the assistant use first to make progress on it? " +
          "Pick the single best tool, or 'none' if no tool is needed.",
        criteria,
      },
    },
  };

  const started = Date.now();
  const timeoutMs = routerTimeoutMs();
  // classify 从不 reject（异常编码为 stopReason=error）；这里再 race 一层兜底，
  // 保证上层（Agent 回合入口）的等待时间有上界 —— 超时后不再等它，fail-open。
  const result = await Promise.race([
    llamaClassify(buildClassifierModel(port), context, {
      timeoutMs,
      maxRetries: 0,
      temperature: 1,
    }),
    new Promise<null>((resolve) => setTimeout(() => resolve(null), timeoutMs * 2)),
  ]);

  if (!result)
    return { ok: false, code: "router_timeout", error: `路由分类超时（>${timeoutMs * 2}ms）` };
  if (result.stopReason !== "stop") {
    return {
      ok: false,
      code: "router_classify_error",
      error: result.errorMessage ?? "路由分类失败",
    };
  }
  const answer = result.answers.pick;
  if (!answer || answer.type !== "choice") {
    return { ok: false, code: "router_bad_response", error: "路由分类返回缺少 choice 答案" };
  }
  const seconds = (Date.now() - started) / 1000;
  const evaluation: ToolChoiceResult = {
    ok: true,
    topTool: answer.choice,
    probs: answer.probabilities,
    confidence: answer.confidence,
    seconds,
  };
  cachePut(key, evaluation);
  return evaluation;
}

// ---------------------------------------------------------------------------
// 高层路由决策（Agent 回合入口调用）
// ---------------------------------------------------------------------------

export type RouterRoute =
  | { kind: "shadow"; topTool: string; confidence: number; seconds: number; cached: boolean }
  | {
      kind: "trim";
      /** 允许发给主模型的工具名集合（已与本轮全量工具求交）。 */
      allow: Set<string>;
      topTool: string;
      confidence: number;
      seconds: number;
      cached: boolean;
      from: number;
      to: number;
    };

/**
 * 跑一次工具路由并给出本轮消费方式。
 *
 * accumulated 是**会话级累积集**（调用方挂在 Session 上）：trim 模式里它只增不减，
 * 路由器本轮预判的工具名会被并入（受 routerMaxTools() 上限约束）。
 * usedTools 是 transcript 里模型实际调用过的工具名 —— 用过的一律保留，
 * 防止「模型明明在用 X，裁剪后 X 没了」的行为断裂。
 *
 * 返回 null = 不介入（off / 失败 fail-open），Agent 按原行为跑。
 */
/** 永久性配置缺失类失败码：不修配置每轮结果都一样，日志按进程去重。 */
const ROUTER_PERMANENT_FAIL_CODES = new Set(["router_not_configured", "router_model_missing"]);
const loggedPermanentRouterFailCodes = new Set<string>();
export async function routeAgentTools(input: {
  task: string;
  mode: string;
  tools: { name: string; description: string }[];
  usedTools: Iterable<string>;
  accumulated: Set<string>;
}): Promise<RouterRoute | null> {
  const mode = routerMode();
  if (mode === "off") return null;

  const r = await classifyToolChoice({ task: input.task, mode: input.mode, tools: input.tools });
  if (!r.ok) {
    // 同一**永久性**失败原因只记一次：ROUTER_MODEL_PATH 未配置 / 模型文件不存在
    // 这类配置状态每轮都会走到这里（客户日志一轮一条 warn 刷了 18 条），刷屏会把
    // 真问题淹掉。临时性失败（模型没起来 / 超时 / 坏响应）仍然每轮都记 —— 那种值得
    // 看趋势。
    if (!ROUTER_PERMANENT_FAIL_CODES.has(r.code)) {
      logEvent({
        level: "warn",
        source: "router",
        event: "router.classify.failed",
        message: `工具路由失败，放行全量工具：${r.error}`,
        detail: { code: r.code },
      });
    } else if (!loggedPermanentRouterFailCodes.has(r.code)) {
      loggedPermanentRouterFailCodes.add(r.code);
      logEvent({
        level: "warn",
        source: "router",
        event: "router.classify.failed",
        message: `工具路由不可用（配置缺失，每进程只记一次），放行全量工具：${r.error}`,
        detail: { code: r.code, permanent: true },
      });
    }
    return null;
  }

  logEvent({
    level: "info",
    source: "router",
    event: "router.classify.ok",
    message: `工具路由：${r.topTool}（confidence=${r.confidence.toFixed(3)}，${r.seconds.toFixed(2)}s${r.cached ? "，缓存命中" : ""}）`,
    detail: { topTool: r.topTool, confidence: r.confidence, seconds: r.seconds, mode },
  });

  if (mode === "shadow") {
    return {
      kind: "shadow",
      topTool: r.topTool,
      confidence: r.confidence,
      seconds: r.seconds,
      cached: !!r.cached,
    };
  }

  const known = new Set(input.tools.map((t) => t.name));
  // 预判并入累积集（上限内；none / 未知工具名跳过）。
  if (r.topTool !== "none" && known.has(r.topTool) && input.accumulated.size < routerMaxTools()) {
    input.accumulated.add(r.topTool);
  }
  const allow = new Set<string>();
  for (const name of CORE_TOOLS) if (known.has(name)) allow.add(name);
  for (const name of input.usedTools) if (known.has(name)) allow.add(name);
  for (const name of input.accumulated) if (known.has(name)) allow.add(name);

  return {
    kind: "trim",
    allow,
    topTool: r.topTool,
    confidence: r.confidence,
    seconds: r.seconds,
    cached: !!r.cached,
    from: input.tools.length,
    to: allow.size,
  };
}
