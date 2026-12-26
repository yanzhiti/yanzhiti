/**
 * 知识库 → 接入：网关启停的失败可见性。
 *
 * startGateway / stopGateway 返回 {ok,error} 是 resolve 而非 reject ——
 * mutation 不显式接住就是"点了没反应"（端口被占等启动失败很常见）。
 * 这里锁：失败原因出现在 MCP 服务卡顶部的错误横幅（role=alert），可关闭。
 *
 * happy-dom 提供真实 DOM（Radix 组件需要），afterAll 还原全局。
 */
import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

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

/** startGateway 的可控返回：默认成功，用例改为 {ok:false,error} 复现"静默失败"。 */
let startResult: { ok: boolean; error?: string } = { ok: true };

mock.module("@lib/rpc", () => ({
  rpcClient: {
    getGatewayStatus: async () => ({
      enabled: true,
      status: "stopped",
      host: "127.0.0.1",
      port: 18080,
      url: "http://127.0.0.1:18080",
    }),
    getSettings: async () => ({ settings: { GATEWAY_API_KEY: "sk-test" } }),
    startGateway: async () => startResult,
    stopGateway: async () => ({ ok: true }),
    generateGatewayKey: async () => ({ key: "sk-new" }),
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { KbAccessTab } = await import("./access-tab");
const { translate } = await import("../../../shared/i18n");

const zh = (key: string) => translate("zh", key);

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

async function renderTab() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  for (const child of [...document.body.children]) {
    if (child !== container) child.remove();
  }
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(
        QueryClientProvider,
        { client },
        createElement(KbAccessTab, { kb: {} as never }),
      ),
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return {
    container,
    text: () => container.textContent ?? "",
    buttons: () => [...container.querySelectorAll("button")] as HTMLElement[],
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

test("网关启动失败不再静默：错误横幅可见且可关闭", async () => {
  startResult = { ok: false, error: "端口 18080 已被占用" };
  const tab = await renderTab();
  expect(tab.container.querySelector('[role="alert"]')).toBeNull();

  const startBtn = tab.buttons().find((b) => b.textContent === zh("kb.access.mcp.start"));
  expect(startBtn).toBeTruthy();
  await act(async () => {
    startBtn!.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  const alert = tab.container.querySelector('[role="alert"]');
  expect(alert).toBeTruthy();
  expect((alert!.textContent ?? "").includes("端口 18080 已被占用")).toBe(true);

  const dismiss = alert!.querySelector("button");
  expect(dismiss).toBeTruthy();
  await act(async () => {
    dismiss!.click();
  });
  expect(tab.container.querySelector('[role="alert"]')).toBeNull();

  await tab.cleanup();
});

test("网关启动成功：不出现错误横幅", async () => {
  startResult = { ok: true };
  const tab = await renderTab();
  const startBtn = tab.buttons().find((b) => b.textContent === zh("kb.access.mcp.start"));
  await act(async () => {
    startBtn!.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(tab.container.querySelector('[role="alert"]')).toBeNull();
  await tab.cleanup();
});
