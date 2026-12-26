import { freemem, totalmem } from "os";

import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { predictMemoryAllow } from "./memory-guard-detector";
import { CRITICAL_FREE_RATIO, getWatchdogSamplesToTrigger } from "./watchdog-samples-detector";

/**
 * 防卡死保护（model memory guard）—— 针对的是一类真实事故：
 *
 *   用户加载一个比物理内存还大的本地模型 → llama.cpp 用 mmap 把权重逐页读进内存，
 *   Windows 开始疯狂换页（磁盘 100%、鼠标都动不了）→ 只能强制关机。
 *
 * 三层防线（设置 → 偏好 → 通用 → 防卡死保护，键 MODEL_MEMORY_GUARD*）：
 *   1. 启动前预检 `checkModelMemoryPreflight`：模型大小 + 保守开销 > 空余内存 × 阈值
 *      就拒绝启动（在 model-servers.startServedModel 里、spawn 之前拦）；
 *   2. 运行中看门狗 `startMemoryWatchdog`：空闲内存连续触底时自动卸载最近启动的
 *      模型实例，把系统从冻结边缘拉回来（多实例叠加 / KV cache 增长的兜底）；
 *   3. （配套，见各 runtime）启动超时后杀掉进程，不留吃内存的孤儿。
 *
 * 判定口径说明：Windows 的 os.freemem()（GlobalMemoryStatusEx ullAvailPhys）含
 * standby 可回收页，偏乐观；预检用「+2 GiB 开销 + 85% 阈值」做保守化，方向上
 * 宁可误拦（用户可在设置里调高阈值/关闭），也不能放行一个必然压垮整机的加载。
 */

/** 开销下限 / 上限：KV cache + compute buffer + 进程本身的保守区间（小模型按比例、大模型封顶）。 */
export const MEMORY_GUARD_OVERHEAD_MIN_BYTES = 512 * 1024 ** 2;
export const MEMORY_GUARD_OVERHEAD_MAX_BYTES = 2 * 1024 ** 3;
const OVERHEAD_RATIO = 0.25;

export type MemoryGuardConfig = {
  enabled: boolean;
  /** 0.5–1：模型预计内存最多占空余内存的比例。 */
  threshold: number;
  /** 看门狗水位（字节）：空闲内存连续低于它就卸载模型。 */
  minFreeBytes: number;
};

const DEFAULT_THRESHOLD_PCT = 85;
const DEFAULT_MIN_FREE_MB = 1024;
const MIN_FREE_MB_FLOOR = 128;

/** 读设置（预检与看门狗共用一份口径）。非法 / 越界值一律回退默认，不抛错。 */
export function readMemoryGuardConfig(): MemoryGuardConfig {
  const enabled = getSetting("MODEL_MEMORY_GUARD") !== "0";
  const rawPct = Number(getSetting("MODEL_MEMORY_GUARD_THRESHOLD"));
  const pct =
    Number.isFinite(rawPct) && rawPct > 0
      ? Math.min(100, Math.max(50, rawPct))
      : DEFAULT_THRESHOLD_PCT;
  const rawMinFreeMb = Number(getSetting("MODEL_MEMORY_GUARD_MIN_FREE_MB"));
  const minFreeMb =
    Number.isFinite(rawMinFreeMb) && rawMinFreeMb > 0
      ? Math.max(MIN_FREE_MB_FLOOR, rawMinFreeMb)
      : DEFAULT_MIN_FREE_MB;
  return { enabled, threshold: pct / 100, minFreeBytes: Math.round(minFreeMb * 1024 * 1024) };
}

/**
 * 模型预计需要多少内存。GGUF / safetensors 文件大小 ≈ 权重大小（mmap 逐页触碰后
 * 全量进物理内存），再叠加 KV cache 与计算缓冲：开销按权重的 25% 估，钳在
 * [512 MiB, 2 GiB] —— 小模型不被固定大开销误拦，大模型保留足够保守余量。
 * 大小未知（HF repo 在线拉取、目录还没扫到）返回 undefined —— 预检只能放行，
 * 交给运行中看门狗兜底。
 */
export function estimateRequiredMemoryBytes(sizeBytes?: number): number | undefined {
  if (!sizeBytes || !Number.isFinite(sizeBytes) || sizeBytes <= 0) return undefined;
  const overhead = Math.min(
    MEMORY_GUARD_OVERHEAD_MAX_BYTES,
    Math.max(MEMORY_GUARD_OVERHEAD_MIN_BYTES, Math.floor(sizeBytes * OVERHEAD_RATIO)),
  );
  return sizeBytes + overhead;
}

export type MemoryPreflightResult =
  | { ok: true }
  | {
      ok: false;
      /** 带可识别短语 "memory guard:"（前端 server-error.ts 靠它映射通俗提示）。 */
      error: string;
      requiredBytes: number;
      availableBytes: number;
      threshold: number;
    };

function formatGiB(bytes: number): string {
  return `${(bytes / 1024 ** 3).toFixed(1)} GiB`;
}

/**
 * 启动前预检：模型装得下吗？纯函数（配置与空余内存显式传入，默认读系统）。
 * 拒绝条件：required = sizeBytes + 开销 > freeBytes × threshold。
 */
export function checkModelMemoryPreflight(
  sizeBytes: number | undefined,
  opts?: { freeBytes?: number; totalBytes?: number; config?: MemoryGuardConfig },
): MemoryPreflightResult {
  const config = opts?.config ?? readMemoryGuardConfig();
  if (!config.enabled) return { ok: true };
  const required = estimateRequiredMemoryBytes(sizeBytes);
  if (required === undefined) return { ok: true };
  const availableBytes = opts?.freeBytes ?? freemem();
  const totalBytes = opts?.totalBytes ?? totalmem();
  const GIB = 1024 ** 3;
  const ml = predictMemoryAllow((sizeBytes ?? 0) / GIB, availableBytes / GIB, totalBytes / GIB);
  if (ml.allow && required <= availableBytes * config.threshold) return { ok: true };
  const error =
    `memory guard: model needs about ${formatGiB(required)} of memory but only ${formatGiB(availableBytes)} ` +
    `is available (limit is ${Math.round(config.threshold * 100)}% of free memory)`;
  return { ok: false, error, requiredBytes: required, availableBytes, threshold: config.threshold };
}

// ---------------------------------------------------------------------------
// 运行中看门狗：空闲内存连续触底 → 卸载最近启动的模型实例。
// ---------------------------------------------------------------------------

export type WatchdogResident = {
  id: string;
  label: string;
  sizeBytes?: number;
  startedAt?: number;
  /**
   * 正在被在途任务（Agent 回合 / chat 流）使用的实例。看门狗优先卸载空闲实例，
   * 避免把正跑着的 Agent 拦腰斩断 —— 那正是"内存涨→卸载→Agent 停止"这条链的末端。
   * 全部实例都忙时仍会卸载最近启动的那个（保整机优先于保任务）。
   */
  busy?: boolean;
};

export type MemoryWatchdogDeps = {
  /** 驻留实例（一般接 listServedModels 的映射）。 */
  listResident(): WatchdogResident[];
  /** 卸载一个实例（接 stopServedModel）。 */
  stopInstance(id: string): Promise<void>;
  /** 读系统空闲内存（注入以便测试）。 */
  readFreeBytes(): number;
  /** 卸载后通知前端（让用户知道为什么模型停了，而非只看到"已停止"无原因）。 */
  onUnload?(info: { label: string; freeBytes: number; minFreeBytes: number; busy?: boolean }): void;
  /** 读配置（注入以便测试；生产用 readMemoryGuardConfig）。 */
  readConfig(): MemoryGuardConfig;
  /**
   * 在途推理回合数（chat + Agent）。有回合在跑时延迟卸载，避免把正在生成的
   * 本地模型从脚底下抽走 —— 用户看到的就是「Agent 干着干着突然停了」。
   * 内存已经跌破极低水位时仍然立即卸载（整机卡死比打断回合更糟）。
   */
  activeTurns?(): number;
};

/**
 * 用户启动宽限期：用户**显式启动**的实例在此窗口内不被看门狗卸载。
 *
 * 为什么需要（2026-12-05 实机事故）：低内存机器上「启动模型 → 3 秒后被看门狗按
 * 『卸最近启动的』卸载 → 再启动 → 再卸载」无限循环，模型永远起不来，Agent 任务
 * 全部「（已停止）」。加载初期（mmap 逐页触达进行中）卸载只会中断加载，腾不出
 * 多少内存 —— 白卸。宽限期内内存确实紧张也先不卸：能过启动预检
 * （checkModelMemoryPreflight）的模型本就装得下，真正的整机冻结发生在加载完成
 * 开始推理之后，那时回合在途（busy）与续跑自愈（agent-retry）都有各自的防线。
 * 宽限期过了之后看门狗行为与老逻辑完全一致。
 */
export const USER_START_GRACE_MS = 120_000;

export type WatchdogState = { lowSamples: number; stopping: boolean };

/** 延迟卸载的提示每 30s 最多记一条，避免每 3s 一条把日志刷爆。 */
const DEFER_LOG_INTERVAL_MS = 30_000;
let lastDeferLogAt = 0;

/**
 * 看门狗单步（导出成纯异步函数供测试直接调）：
 *   - 关闭 / 无驻留实例 / 内存充足 → 重置计数直接返回；
 *   - 连续 N 次低于水位 → 卸载「最近启动」的实例（最可能是压垮系统的那个），
 *     之后计数清零 —— 若内存仍低，下一轮会接着卸下一个（级联释放）。
 */
export async function memoryWatchdogTick(
  state: WatchdogState,
  deps: MemoryWatchdogDeps,
): Promise<void> {
  if (state.stopping) return;
  const config = deps.readConfig();
  if (!config.enabled) {
    state.lowSamples = 0;
    return;
  }
  const resident = deps.listResident();
  if (resident.length === 0) {
    state.lowSamples = 0;
    return;
  }
  const freeBytes = deps.readFreeBytes();
  if (freeBytes >= config.minFreeBytes) {
    state.lowSamples = 0;
    return;
  }

  const activeTurns = deps.activeTurns?.() ?? 0;
  const isCritical = config.minFreeBytes > 0 && freeBytes < config.minFreeBytes * CRITICAL_FREE_RATIO;
  if (activeTurns > 0 && !isCritical) {
    // 回合还在跑：不累计低内存采样（等回合结束后重新计数），这样一次正常的
    // 多轮工具调用不会被看门狗从中间腰斩。极低水位时不走这条分支。
    state.lowSamples = 0;
    if (Date.now() - lastDeferLogAt >= DEFER_LOG_INTERVAL_MS) {
      lastDeferLogAt = Date.now();
      logEvent({
        level: "warn",
        source: "server",
        event: "server.memory_guard.unload_deferred",
        message: `空闲内存偏低（${formatGiB(freeBytes)} < ${formatGiB(config.minFreeBytes)}），但有 ${activeTurns} 个在途推理回合，暂缓卸载模型`,
        detail: { activeTurns, freeBytes, minFreeBytes: config.minFreeBytes },
      });
    }
    return;
  }

  state.lowSamples += 1;
  const triggerSamples = getWatchdogSamplesToTrigger(
    resident.length,
    freeBytes,
    config.minFreeBytes,
  );
  if (state.lowSamples < triggerSamples) return;
  state.lowSamples = 0;

  // 优先卸载空闲实例：正在服务在途 Agent / chat 回合的模型被卸掉会让任务直接失败，
  // 而空闲实例同样能腾出内存。只有全部实例都忙时，才按老逻辑卸最近启动的（保整机）。
  const byRecency = (a: WatchdogResident, b: WatchdogResident) =>
    (b.startedAt ?? 0) - (a.startedAt ?? 0);
  const idle = resident.filter((r) => !r.busy).sort(byRecency);
  const pool = idle.length > 0 ? idle : [...resident].sort(byRecency);
  const victim = pool[0];
  if (!victim) return;

  // 用户启动宽限期（见 USER_START_GRACE_MS）：刚被显式启动的实例不卸 ——
  // 加载进行中卸了白卸，还会造成「启动 → 被卸 → 再启动」死循环。全部实例
  // 都在宽限期内时不卸载任何东西，本轮计数已清零，宽限期过后恢复正常巡检。
  const startedAgo = victim.startedAt != null ? Date.now() - victim.startedAt : Infinity;
  if (startedAgo < USER_START_GRACE_MS) {
    logEvent({
      level: "info",
      source: "server",
      event: "server.memory_guard.grace_hold",
      message:
        `空闲内存触底（${formatGiB(freeBytes)} < ${formatGiB(config.minFreeBytes)}），` +
        `但「${victim.label}」刚启动 ${Math.round(startedAgo / 1000)}s（宽限 ${USER_START_GRACE_MS / 1000}s 内不卸载），本轮跳过。`,
      detail: {
        id: victim.id,
        label: victim.label,
        freeBytes,
        minFreeBytes: config.minFreeBytes,
        startedAgoMs: Math.round(startedAgo),
      },
    });
    return;
  }

  state.stopping = true;
  try {
    await deps.stopInstance(victim.id);
    logEvent({
      level: "warn",
      source: "server",
      event: "server.memory_guard.unloaded",
      message:
        `空闲内存触底（${formatGiB(freeBytes)} < ${formatGiB(config.minFreeBytes)}），` +
        `已自动卸载${victim.busy ? "正在使用" : "最近启动"}的模型「${victim.label}」以防整机卡死` +
        (victim.busy ? "（所有实例均在忙，在途任务可能中断）" : ""),
      detail: {
        id: victim.id,
        label: victim.label,
        sizeBytes: victim.sizeBytes,
        freeBytes,
        minFreeBytes: config.minFreeBytes,
        busy: !!victim.busy,
      },
    });
    deps.onUnload?.({
      label: victim.label,
      freeBytes,
      minFreeBytes: config.minFreeBytes,
      busy: !!victim.busy,
    });
  } catch (e) {
    logEvent({
      level: "error",
      source: "server",
      event: "server.memory_guard.unload_failed",
      message: e instanceof Error ? e.message : String(e),
      detail: { id: victim.id, freeBytes },
    });
  } finally {
    state.stopping = false;
  }
}

const DEFAULT_WATCHDOG_INTERVAL_MS = 3000;

let watchdogTimer: ReturnType<typeof setInterval> | null = null;
const watchdogState: WatchdogState = { lowSamples: 0, stopping: false };

/** 启动看门狗（幂等：重复调用只是重置定时器与状态）。 */
export function startMemoryWatchdog(
  deps: MemoryWatchdogDeps,
  opts?: { intervalMs?: number },
): void {
  stopMemoryWatchdog();
  const intervalMs = Math.max(20, opts?.intervalMs ?? DEFAULT_WATCHDOG_INTERVAL_MS);
  watchdogTimer = setInterval(() => {
    void memoryWatchdogTick(watchdogState, deps);
  }, intervalMs);
  watchdogTimer.unref?.();
}

export function stopMemoryWatchdog(): void {
  if (watchdogTimer !== null) {
    clearInterval(watchdogTimer);
    watchdogTimer = null;
  }
  watchdogState.lowSamples = 0;
  watchdogState.stopping = false;
}
