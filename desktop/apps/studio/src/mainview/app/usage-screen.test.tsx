import { afterAll, expect, mock, test } from "bun:test";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { Window } from "happy-dom";

/**
 * 使用统计页的渲染。
 *
 * 这一页的数字全是 `getUsageStats` 算好的，界面只负责画 —— 所以这里钉的是
 * **画出来的东西对不对**：单位换算（中文按万 / 亿）、渠道名走 i18n（模板 key
 * 拼错会原样显示成 `usage.channels.xxx`）、空库时不画一堆 0、切区间会重新取数。
 * 图表本身是手写 SVG，形状不对很难靠断言描述，交给肉眼；这里只要它不崩。
 *
 * happy-dom 提供真实 DOM，afterAll 还原全局。
 */
const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "location",
  "history",
  "localStorage",
  "HTMLElement",
  "HTMLDivElement",
  "HTMLButtonElement",
  "HTMLInputElement",
  "Element",
  "Node",
  "Text",
  "DocumentFragment",
  "SVGElement",
  "DOMRect",
  "CustomElementRegistry",
  "Event",
  "CustomEvent",
  "MouseEvent",
  "PointerEvent",
  "KeyboardEvent",
  "FocusEvent",
  "InputEvent",
  "MutationObserver",
  "ResizeObserver",
  "NodeFilter",
  "requestAnimationFrame",
  "cancelAnimationFrame",
  "getComputedStyle",
  "matchMedia",
] as const;
const savedGlobals = new Map<string, unknown>();
for (const key of DOM_GLOBALS) {
  const value = (dom as unknown as Record<string, unknown>)[key];
  if (value === undefined) continue;
  savedGlobals.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = value;
}
(globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

/** queryUsage 的调用记录：验证刷新会带着当前分组重新取数。 */
const queryCalls: { groupBy: string[]; taskType?: string }[] = [];

interface UsageRow {
  key: Record<string, string>;
  totalTokens: number;
  totalCostUsd: number;
  successCount: number;
  failureCount: number;
  avgDurationMs: number;
}
let usageResult: { ok: boolean; error?: string; results: UsageRow[] } = { ok: true, results: [] };

const row = (key: Record<string, string>, totalTokens: number, totalCostUsd: number): UsageRow => ({
  key,
  totalTokens,
  totalCostUsd,
  successCount: 10,
  failureCount: 0,
  avgDurationMs: 100,
});

/**
 * UsageScreen 现在是 queryUsage 驱动的聚合视图（旧 getUsageStats 页面已下线）。
 * mock 必须覆盖这一页依赖图里的全部 RPC，否则整页渲染抛 TypeError，把
 * 「画得对不对」的断言全带翻 —— 下面的覆盖度门禁会盯住这一点。
 */
const rpcMock = {
  queryUsage: async (params: { groupBy: string[]; taskType?: string }) => {
    queryCalls.push(params);
    return usageResult;
  },
  checkUsageQuota: async () => ({ ok: false, usageRatio: 0 }),
};

mock.module("@lib/rpc", () => ({ rpcClient: rpcMock }));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { UsageScreen } = await import("./usage-screen");
const { translate } = await import("../../shared/i18n");

const zh = (key: string) => translate("zh", key);

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

/** 用量页新增 RPC 调用而 mock 没跟上时，直接在这里测红并给出方法名。 */
test("用量页 RPC mock 覆盖所有被引用的 rpcClient 方法", () => {
  const dirs = [import.meta.dir, join(import.meta.dir, "..", "stores")];
  const used = new Set<string>();
  for (const dir of dirs) {
    for (const file of readdirSync(dir)) {
      if (!/^usage-.*\.tsx?$/.test(file)) continue;
      const source = readFileSync(join(dir, file), "utf8");
      for (const m of source.matchAll(/rpcClient\.([A-Za-z0-9_]+)/g)) used.add(m[1]!);
    }
  }
  expect([...used].filter((m) => !(m in rpcMock)).sort()).toEqual([]);
});

async function renderScreen() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(createElement(QueryClientProvider, { client }, createElement(UsageScreen)));
  });
  // 一拍给查询解析，一拍给渲染。
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return {
    text: container.textContent ?? "",
    container,
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

const clickByText = async (container: HTMLElement, label: string) => {
  const button = [...container.querySelectorAll("button")].find(
    (b) => b.textContent?.trim() === label,
  );
  expect(button).not.toBeUndefined();
  await act(async () => {
    (button as unknown as HTMLElement).click();
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
};

test("聚合表格按 queryUsage 结果渲染 key / tokens / cost", async () => {
  usageResult = {
    ok: true,
    results: [row({ taskType: "chat" }, 438_000_000, 1.23), row({ taskType: "ocr" }, 12_000, 0.4)],
  };
  const { text, cleanup } = await renderScreen();
  expect(text).toContain(zh("settings.usageDashboard.key"));
  expect(text).toContain(zh("settings.usageDashboard.tokens"));
  expect(text).toContain(zh("settings.usageDashboard.cost"));
  expect(text).toContain("chat");
  expect(text).toContain("438000000");
  expect(text).toContain("1.23");
  expect(text).not.toContain(zh("apps.usage.emptyData"));
  await cleanup();
});

test("查询为空时给出说明，而不是画一堆 0", async () => {
  usageResult = { ok: true, results: [] };
  const { text, cleanup } = await renderScreen();
  expect(text).toContain(zh("apps.usage.emptyData"));
  await cleanup();
});

test("查询失败时把错误显示出来，不假装成功", async () => {
  usageResult = { ok: false, error: "查询失败：模拟器", results: [] };
  const { text, cleanup } = await renderScreen();
  expect(text).toContain("查询失败：模拟器");
  await cleanup();
});

test("默认按任务类型分组；点刷新会带着当前参数重新取数", async () => {
  usageResult = { ok: true, results: [row({ taskType: "chat" }, 100, 0.1)] };
  queryCalls.length = 0;
  const { container, cleanup } = await renderScreen();
  expect(queryCalls.length).toBeGreaterThanOrEqual(1);
  expect(queryCalls[0]!.groupBy).toEqual(["taskType"]);
  await clickByText(container, zh("common.refresh"));
  expect(queryCalls.length).toBeGreaterThanOrEqual(2);
  expect(queryCalls.at(-1)!.groupBy).toEqual(["taskType"]);
  await cleanup();
});

test("聚合 / 运行轨迹两个视图入口都在，且文案走 i18n", async () => {
  usageResult = { ok: true, results: [] };
  const { text, cleanup } = await renderScreen();
  expect(text).toContain(zh("apps.usage.aggregate"));
  expect(text).toContain(zh("apps.usage.trajectory"));
  expect(text).toContain(zh("common.refresh"));
  expect(text).not.toContain("apps.usage.");
  await cleanup();
});
