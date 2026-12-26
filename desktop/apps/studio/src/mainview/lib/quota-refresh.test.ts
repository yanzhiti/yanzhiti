import { afterAll, expect, mock, test } from "bun:test";
import type { QueryClient } from "@tanstack/react-query";
import { Window } from "happy-dom";

/**
 * 强制刷新链的 webview 门禁：
 *   1) 任何入口都必须走 quotaRefresh RPC（穿透主进程 60s 缓存），并把新快照
 *      回写 quota-status、按前缀失效 quota-logs；
 *   2) 窗口重新可见时 focus + visibilitychange 连发只触发一次；
 *   3) 卸载监听后不再触发，避免 StrictMode 双挂载留下幽灵请求。
 */

const dom = new Window({ url: "http://localhost/" });
const saved = new Map<string, unknown>();
for (const key of ["window", "document", "Event"] as const) {
  saved.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = (
    dom as unknown as Record<string, unknown>
  )[key];
}
Object.defineProperty(dom.document, "visibilityState", {
  value: "visible",
  configurable: true,
});

const STATUS = {
  providers: [
    {
      providerId: "p1",
      providerName: "P1",
      fetchedAt: 1,
      ok: true,
      balanceQuota: 42,
      usedQuota: 0,
      todayQuota: 0,
      monthQuota: 0,
      recent: [],
      plans: [],
      purchaseUrl: "",
    },
  ],
};
let refreshCalls = 0;

mock.module("./rpc", () => ({
  rpcClient: {
    quotaRefresh: async () => {
      refreshCalls++;
      return STATUS;
    },
  },
}));

const {
  forceRefreshQuota,
  QUOTA_STATUS_KEY,
  QUOTA_LOGS_KEY,
  shouldRefreshOnFocus,
  FOCUS_REFRESH_THROTTLE_MS,
  installQuotaFocusRefresh,
  _resetQuotaFocusRefreshForTest,
} = await import("./quota-refresh");

function fakeClient(): {
  client: QueryClient;
  sets: unknown[][];
  invalidates: unknown[][];
} {
  const sets: unknown[][] = [];
  const invalidates: unknown[][] = [];
  const client = {
    setQueryData: (...args: unknown[]) => {
      sets.push(args);
    },
    invalidateQueries: async (...args: unknown[]) => {
      invalidates.push(args);
    },
  } as unknown as QueryClient;
  return { client, sets, invalidates };
}

afterAll(() => {
  for (const [key, value] of saved) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
});

test("forceRefreshQuota 调 RPC 强拉、回写快照、按前缀失效明细", async () => {
  refreshCalls = 0;
  const { client, sets, invalidates } = fakeClient();
  const result = await forceRefreshQuota(client);
  expect(refreshCalls).toBe(1);
  expect(result).toEqual(STATUS);
  expect(sets.length).toBe(1);
  expect(sets[0]![0]).toEqual(QUOTA_STATUS_KEY);
  expect(sets[0]![1]).toEqual(STATUS);
  expect(invalidates.length).toBe(1);
  expect((invalidates[0]![0] as { queryKey: unknown }).queryKey).toEqual(QUOTA_LOGS_KEY);
});

test("窗口失焦不刷新；15s 内的重复可见事件被节流", () => {
  const now = 1_000_000;
  expect(shouldRefreshOnFocus(now, 0, true)).toBe(false);
  expect(shouldRefreshOnFocus(now, now - 1, false)).toBe(false);
  expect(shouldRefreshOnFocus(now, now - FOCUS_REFRESH_THROTTLE_MS, false)).toBe(true);
  expect(shouldRefreshOnFocus(now, 0, false)).toBe(true);
});

test("focus + visibilitychange 只触发一次；卸载后不再触发", async () => {
  _resetQuotaFocusRefreshForTest();
  refreshCalls = 0;
  const { client } = fakeClient();
  const uninstall = installQuotaFocusRefresh(client);
  // happy-dom 的 Event 与 TS 的全局 Event 不是同一个类型（内部 symbol 不同），
  // 用 dom 自己的构造函数避免 tsc 报类型不匹配。
  const HappyEvent = (dom as unknown as { Event: new (type: string) => unknown }).Event;
  const fire = (target: "window" | "document", type: string) => {
    const event = new HappyEvent(type) as never;
    if (target === "window") dom.window.dispatchEvent(event);
    else dom.document.dispatchEvent(event);
  };
  fire("window", "focus");
  fire("document", "visibilitychange");
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(refreshCalls).toBe(1);

  uninstall();
  _resetQuotaFocusRefreshForTest();
  refreshCalls = 0;
  fire("window", "focus");
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(refreshCalls).toBe(0);
});
