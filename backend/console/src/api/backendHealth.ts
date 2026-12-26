import { create } from "zustand";
import { getApiUrl } from "./config";

/**
 * 后端连接健康状态管理。
 *
 * 解决"后端 8665 不在线时前端所有 API 请求失败（ECONNREFUSED）、页面白屏/卡死"
 * 的核心根因。提供：
 * - 全局健康状态（unknown/online/offline）
 * - 健康检查轮询（在线时低频探活，离线时指数退避重试）
 * - 请求层失联通知（request.ts 捕获网络错误时立即标记 offline 并触发重试）
 *
 * 健康检查用裸 fetch（不经 request.ts），避免失联时形成"检查→失败→通知→再检查"的循环依赖。
 */

export type HealthStatus = "unknown" | "online" | "offline";

/** 在线时的探活间隔（ms）。 */
const ONLINE_POLL_INTERVAL_MS = 30_000;

/** 离线退避序列（ms），超出后稳定在最后一个值。 */
const OFFLINE_BACKOFF_MS = [5_000, 10_000, 20_000, 40_000, 60_000];

export interface BackendHealthStore {
  status: HealthStatus;
  /** 上次检查时间戳（ms），未检查过为 null。 */
  lastCheck: number | null;
  /** 最近一次失败的错误信息，用于告警条展示。 */
  lastError: string | null;
  /** 连续失败次数，用于退避调度。 */
  retryCount: number;

  /** 执行一次健康检查，按结果更新状态。 */
  check: () => Promise<void>;
  /** 启动自动轮询，返回停止函数。 */
  startPolling: () => () => void;
  /** 请求层捕获到网络错误时调用：立即标记 offline 并触发重试调度。 */
  notifyOffline: (err?: unknown) => void;
  /** 用户手动触发重试（告警条"重试"按钮）。 */
  retryNow: () => void;
}

/** 把任意错误对象转成可展示的字符串。 */
function toErrorText(err?: unknown): string {
  if (err == null) return "后端连接失败";
  if (err instanceof Error) return err.message || "后端连接失败";
  return String(err);
}

/** 判断是否为网络层错误（fetch 失败/超时/连接拒绝）。 */
export function isNetworkError(err: unknown): boolean {
  if (!err) return false;
  // request.ts 包装的 ApiError 带 isNetwork 标记（避免循环依赖，用鸭子类型判定）
  if (
    typeof err === "object" &&
    err !== null &&
    (err as { isNetwork?: boolean }).isNetwork === true
  ) {
    return true;
  }
  // TypeError: fetch failed（ECONNREFUSED / DNS 失败等）
  if (err instanceof TypeError && /fetch/i.test(err.message)) return true;
  // 自定义超时错误
  if (err instanceof DOMException && err.name === "TimeoutError") return true;
  // 兜底：错误信息含常见网络层关键词
  const msg = toErrorText(err).toLowerCase();
  return (
    msg.includes("econnrefused") ||
    msg.includes("networkerror") ||
    msg.includes("failed to fetch") ||
    msg.includes("timeout")
  );
}

let pollTimer: ReturnType<typeof setTimeout> | null = null;
let pollingStarted = false;

/** 调度下一次健康检查：在线用固定间隔，离线用指数退避。 */
function scheduleNextCheck(get: () => BackendHealthStore, set: (p: Partial<BackendHealthStore>) => void) {
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
  const { status, retryCount } = get();
  const delay =
    status === "offline"
      ? OFFLINE_BACKOFF_MS[Math.min(retryCount - 1, OFFLINE_BACKOFF_MS.length - 1)] ?? OFFLINE_BACKOFF_MS[OFFLINE_BACKOFF_MS.length - 1]
      : ONLINE_POLL_INTERVAL_MS;
  pollTimer = setTimeout(() => {
    void get().check();
  }, delay);
}

export const useBackendHealthStore = create<BackendHealthStore>((set, get) => ({
  status: "unknown",
  lastCheck: null,
  lastError: null,
  retryCount: 0,

  check: async () => {
    const startedAt = Date.now();
    try {
      // 裸 fetch 探活，超时 5s 即判定不可达，避免长期挂起。
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 5_000);
      const res = await fetch(getApiUrl("/healthz"), {
        method: "GET",
        signal: controller.signal,
      });
      clearTimeout(timer);
      if (res.ok) {
        set({
          status: "online",
          lastCheck: startedAt,
          lastError: null,
          retryCount: 0,
        });
      } else {
        throw new Error(`HTTP ${res.status}`);
      }
    } catch (err) {
      set((prev) => ({
        status: "offline",
        lastCheck: startedAt,
        lastError: toErrorText(err),
        retryCount: prev.retryCount + 1,
      }));
    } finally {
      // 仅在轮询模式下调度下一次；手动单次 check 不自动续期。
      if (pollingStarted) {
        scheduleNextCheck(get, set);
      }
    }
  },

  startPolling: () => {
    if (pollingStarted) return () => stopPolling();
    pollingStarted = true;
    // 启动时立即检查一次，之后按状态调度。
    void get().check();
    return () => stopPolling();
  },

  notifyOffline: (err) => {
    const cur = get();
    // 已是 offline 时仅更新错误信息，避免重复重置 retryCount。
    if (cur.status === "offline") {
      set({ lastError: toErrorText(err) });
    } else {
      set({
        status: "offline",
        lastCheck: Date.now(),
        lastError: toErrorText(err),
        retryCount: cur.retryCount + 1,
      });
    }
    // 若轮询已启动，立即按离线退避调度下一次检查（加快恢复探测）。
    if (pollingStarted) {
      scheduleNextCheck(get, set);
    }
  },

  retryNow: () => {
    set({ status: "unknown", retryCount: 0 });
    void get().check();
  },
}));

/** 停止自动轮询（组件卸载时调用）。 */
function stopPolling() {
  pollingStarted = false;
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

/** 判断后端当前是否离线（供各页面/请求层快速判定）。 */
export function isBackendOffline(): boolean {
  return useBackendHealthStore.getState().status === "offline";
}
