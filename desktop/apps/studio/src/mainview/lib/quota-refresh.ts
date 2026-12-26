/**
 * 积分强制刷新的唯一 webview 入口。
 *
 * 主进程有两层缓存（快照 60s / 明细 60s），只失效 react-query 的查询是拿不到
 * 新余额的：RPC 会照样命中主进程旧快照。所以顶栏气泡、用量页、设置页保存令牌、
 * 窗口重新可见这四类入口一律走这里 → quotaRefresh RPC（清当前账号缓存并立即
 * 重拉）→ 新快照直接回写 → 明细查询整体失效。任何页面都不得自己拼一套「刷新」。
 */

import { useCallback, useState } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";

import { rpcClient } from "./rpc";
import type { QuotaStatusResult } from "../../shared/cloud-providers";

export const QUOTA_STATUS_KEY = ["quota-status"];
export const QUOTA_LOGS_KEY = ["quota-logs"];

/** focus + visibilitychange 常连发，窗口重新可见的强制刷新至少间隔 15s。 */
export const FOCUS_REFRESH_THROTTLE_MS = 15_000;

let lastFocusRefreshAt = 0;
let installed = false;

/**
 * 强制刷新一次：主进程清当前账号快照 + 明细缓存并重拉，返回的新快照直接写回
 * webview（省掉一次 quotaStatus 往返），明细按前缀整体失效以便按当前窗口重拉。
 */
export async function forceRefreshQuota(queryClient: QueryClient): Promise<QuotaStatusResult> {
  const status = await rpcClient.quotaRefresh(undefined);
  queryClient.setQueryData(QUOTA_STATUS_KEY, status);
  await queryClient.invalidateQueries({ queryKey: QUOTA_LOGS_KEY });
  return status;
}

/** 所有积分刷新按钮共用的 hook。 */
export function useQuotaRefresh() {
  const queryClient = useQueryClient();
  const [isRefreshing, setIsRefreshing] = useState(false);
  const refresh = useCallback(async () => {
    setIsRefreshing(true);
    try {
      return await forceRefreshQuota(queryClient);
    } finally {
      setIsRefreshing(false);
    }
  }, [queryClient]);
  return { refresh, isRefreshing };
}

/** 纯判定，便于门禁测试：窗口可见 + 距上次强制刷新已过节流窗口。 */
export function shouldRefreshOnFocus(now: number, lastAt: number, hidden: boolean): boolean {
  return !hidden && now - lastAt >= FOCUS_REFRESH_THROTTLE_MS;
}

/**
 * 窗口重新可见时走同一条强制刷新链。60s 轮询在失焦期间会停摆
 * （refetchIntervalInBackground=false），仅靠 refetchOnWindowFocus 拉到的仍可能
 * 是主进程 TTL 内的旧快照 —— 这里直接穿透缓存。
 * 单例安装：StrictMode 双挂载 / 多个界面入口都只注册一组监听。
 */
export function installQuotaFocusRefresh(queryClient: QueryClient): () => void {
  if (typeof window === "undefined" || typeof document === "undefined" || installed) {
    return () => {};
  }
  installed = true;
  const onFocus = () => {
    const now = Date.now();
    if (!shouldRefreshOnFocus(now, lastFocusRefreshAt, document.visibilityState === "hidden"))
      return;
    lastFocusRefreshAt = now;
    // 通道未就绪 / 站点不可达时静默失败，60s 轮询兜底，不弹错误打断用户。
    void forceRefreshQuota(queryClient).catch(() => {});
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
  return () => {
    window.removeEventListener("focus", onFocus);
    document.removeEventListener("visibilitychange", onFocus);
    installed = false;
  };
}

/** 供测试重置单例状态。 */
export function _resetQuotaFocusRefreshForTest(): void {
  lastFocusRefreshAt = 0;
  installed = false;
}
