import { afterAll, beforeEach, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

import { mockModulePartial } from "../../bun/test-mocks";

/**
 * 规范见 window-controls.spec.md：
 * macOS 自带左上角 traffic lights，右上角自绘三键不渲染；
 * Windows / 其他平台保持原样（3 个按钮）。
 */

const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "location",
  "history",
  "localStorage",
  "sessionStorage",
  "HTMLElement",
  "HTMLDivElement",
  "HTMLButtonElement",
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

mock.module("@lib/rpc", () => ({
  rpcClient: {
    windowState: async () => ({ maximized: false }),
    windowControl: async () => ({ maximized: false }),
  },
}));

// 替身必须补齐真实模块的全部运行时导出（mock.module 是整体替换 + 进程级生效，
// 缺导出会让之后加载的模块直接炸 / 行为漂移 —— 见 mock-hygiene.test.ts 的规矩）。
// useT 固定按中文翻译：本测试断言 zh() 文案；不能"原样返回 key"—— 那会毒化
// 之后加载的 composer 等测试（它们依赖 t() 做参数插值，会拿到裸 key）。
const { translate } = await import("../../shared/i18n");
const realUiLang = await mockModulePartial<typeof import("@stores/ui-lang")>(
  "@stores/ui-lang",
  { useT: () => (key: string, params?: Record<string, string>) => translate("zh", key, params) },
);
void realUiLang;

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { WindowControls } = await import("./window-controls");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

function setUserAgent(ua: string) {
  Object.defineProperty(globalThis.navigator, "userAgent", {
    value: ua,
    configurable: true,
  });
}

beforeEach(() => {
  setUserAgent(
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
  );
});

async function renderControls() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => {
    root.render(createElement(QueryClientProvider, { client }, createElement(WindowControls)));
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return {
    buttons: () => container.querySelectorAll("button").length,
    unmount: async () => {
      await act(async () => root.unmount());
      container.remove();
    },
  };
}

test("macOS 上不渲染右上角自绘窗口控制按钮", async () => {
  setUserAgent(
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
  );
  const view = await renderControls();
  expect(view.buttons()).toBe(0);
  await view.unmount();
});

test("Windows 上仍渲染 3 个自绘窗口控制按钮", async () => {
  const view = await renderControls();
  expect(view.buttons()).toBe(3);
  await view.unmount();
});

test("未知平台（如 Linux）仍渲染 3 个自绘窗口控制按钮", async () => {
  setUserAgent(
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
  );
  const view = await renderControls();
  expect(view.buttons()).toBe(3);
  await view.unmount();
});
