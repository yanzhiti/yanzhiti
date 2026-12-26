import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * LM Studio 一键接入卡片的回归测试。
 *
 * 钉住三件事：
 *   1. 未连接时展示「未连接」+ 探测/连接按钮；
 *   2. 探测拿到模型后列出来，点「一键连接」走 rpcClient.lmStudioConnect 并回显；
 *   3. 已连接时展示地址/模型 + 「断开」按钮，断开后回到未连接。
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

// 可变的连接状态与调用记录，让各用例走不同路径。
let status = {
  connected: false,
  models: [] as { id: string; types?: string[] }[],
  active: false,
  baseUrl: "",
};
let probeResult = { ok: false, models: [] as string[], error: "", tried: [] as string[] };
const calls: string[] = [];

mock.module("@lib/rpc", () => ({
  rpcClient: {
    lmStudioStatus: async () => status,
    lmStudioFiles: async () => ({ ok: true, dir: "C:/Users/me/.lmstudio/models", exists: true, files: [] }),
    lmStudioProbe: async () => {
      calls.push("probe");
      return probeResult;
    },
    lmStudioConnect: async () => {
      calls.push("connect");
      status = {
        connected: true,
        baseUrl: "http://127.0.0.1:1234/v1",
        models: ["qwen2.5-7b-instruct"].map((id) => ({ id, types: ["chat"] })),
        active: true,
      };
      return {
        ok: true,
        providerId: "lm-studio-local",
        baseUrl: "http://127.0.0.1:1234/v1",
        models: ["qwen2.5-7b-instruct"],
      };
    },
    lmStudioDisconnect: async () => {
      calls.push("disconnect");
      status = { connected: false, models: [], active: false, baseUrl: "" };
      return { ok: true };
    },
    showInExplorer: async () => ({ ok: true }),
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { LmStudioConnectCard } = await import("./lm-studio-connect-card");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

function textOf(el: HTMLElement): string {
  return el.textContent ?? "";
}

async function render() {
  for (const el of Array.from(document.body.children)) el.remove();
  const errors: unknown[] = [];
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container, {
    onUncaughtError: (e) => errors.push(e),
    onRecoverableError: (e) => errors.push(e),
  });
  await act(async () => {
    root.render(
      createElement(QueryClientProvider, { client }, createElement(LmStudioConnectCard, null)),
    );
  });
  await act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
  return {
    container,
    errors,
    unmount: () => act(async () => root.unmount()),
    click: async (label: string) => {
      const buttons = Array.from(container.querySelectorAll("button"));
      const target = buttons.find((b) => textOf(b as HTMLElement).includes(label));
      if (!target) throw new Error(`找不到按钮「${label}」，现有：${buttons.map((b) => textOf(b as HTMLElement)).join(" | ")}`);
      await act(async () => {
        (target as HTMLElement).click();
        await new Promise((r) => setTimeout(r, 0));
      });
    },
  };
}

test("未连接状态：展示未连接标签与探测/连接按钮", async () => {
  status = { connected: false, models: [], active: false, baseUrl: "" };
  const v = await render();
  expect(v.errors).toHaveLength(0);
  expect(textOf(v.container)).toContain("未连接");
  expect(textOf(v.container)).toContain("探测本机服务");
  expect(textOf(v.container)).toContain("一键连接");
  await v.unmount();
});

test("探测：拿到模型后列出模型与地址", async () => {
  status = { connected: false, models: [], active: false, baseUrl: "" };
  probeResult = {
    ok: true,
    models: ["qwen2.5-7b-instruct", "nomic-embed-text"],
    error: "",
    tried: ["http://127.0.0.1:1234/v1"],
  };
  calls.length = 0;
  const v = await render();
  await v.click("探测本机服务");
  expect(calls).toContain("probe");
  expect(textOf(v.container)).toContain("发现 2 个可用模型");
  expect(textOf(v.container)).toContain("qwen2.5-7b-instruct");
  await v.unmount();
});

test("一键连接：调用 connect rpc，回显已连接与模型", async () => {
  status = { connected: false, models: [], active: false, baseUrl: "" };
  calls.length = 0;
  const v = await render();
  await v.click("一键连接");
  expect(calls).toContain("connect");
  expect(textOf(v.container)).toContain("已连接");
  expect(textOf(v.container)).toContain("qwen2.5-7b-instruct");
  expect(v.errors).toHaveLength(0);
  await v.unmount();
});

test("已连接状态：展示地址、模型与断开按钮；断开后回到未连接", async () => {
  status = {
    connected: true,
    baseUrl: "http://127.0.0.1:1234/v1",
    models: [{ id: "qwen2.5-7b-instruct", types: ["chat"] }],
    active: true,
  };
  calls.length = 0;
  const v = await render();
  expect(textOf(v.container)).toContain("已连接");
  expect(textOf(v.container)).toContain("http://127.0.0.1:1234/v1");
  expect(textOf(v.container)).toContain("对话当前正在使用");
  await v.click("断开");
  expect(calls).toContain("disconnect");
  expect(textOf(v.container)).toContain("未连接");
  await v.unmount();
});
