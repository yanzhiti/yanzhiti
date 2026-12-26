import { afterAll, afterEach, expect, mock, test } from "bun:test";
import { readFileSync } from "node:fs";
import { Window } from "happy-dom";

/**
 * 会话输入框的“我能打字”反馈。
 *
 * 用户反馈：点进会话区看不到闪动的一杠（插入符），分不清是没聚焦还是卡死。
 * 这里钉住三件事：
 *   1. 进入会话时输入框自动聚焦，用户一进来就能打字；
 *   2. 点输入卡片里的空白处也会把焦点交给输入框；
 *   3. 插入符和焦点态是显式可见的，不依赖浏览器默认色/极淡的阴影。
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
  "HTMLTextAreaElement",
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

const CONVERSATION_ID = 7;

mock.module("@lib/rpc", () => {
  const handler: ProxyHandler<Record<string, unknown>> = {
    get: (_target, prop: string) => async (params: unknown) => {
      if (prop === "getSettings") return { settings: {} };
      if (prop === "getAgentWorkspace") return { workspace: "/tmp/ws" };
      if (prop === "getConversation") {
        return { conversation: { id: CONVERSATION_ID, title: "t", app: "agent" }, messages: [] };
      }
      if (prop === "getConversationDraft") return { content: "" };
      if (prop === "listAgentTools") return { tools: [] };
      if (prop === "listMounts") return { mounts: [] };
      if (prop === "listChatModels") return { models: [] };
      if (prop === "listWorkspaceFiles") return { nodes: [] };
      if (prop === "getAgentPermissions") return { mode: "auto" };
      if (prop === "getAgentContextUsage") return { usage: null };
      void params;
      return {};
    },
  };
  return { rpcClient: new Proxy({}, handler) };
});

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { AgentComposer } = await import("./composer");
const { useAgentStore } = await import("@stores/agent");
const { useChatStore } = await import("@stores/chat");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

afterEach(() => {
  for (const el of Array.from(document.body.children)) el.remove();
});

async function mountComposer() {
  useChatStore.getState().setActiveConversation(CONVERSATION_ID);
  useChatStore.getState().setActiveMessages([]);
  useChatStore.getState().setStreaming(false);
  useAgentStore.getState().setMode("agent");
  useAgentStore.getState().setRunning(false);

  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(
        QueryClientProvider,
        { client },
        createElement(AgentComposer, { conversationId: CONVERSATION_ID, mode: "agent" }),
      ),
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  const input = container.querySelector<HTMLTextAreaElement>("textarea.composer-input");
  if (!input) throw new Error("输入框没渲染出来");
  return { container, input, unmount: async () => act(async () => root.unmount()) };
}

test("打开会话后输入框自动聚焦，用户直接打字就有反应", async () => {
  const { input, unmount } = await mountComposer();
  expect(document.activeElement).toBe(input);
  await unmount();
});

test("点击输入框区域的空白处也会聚焦到输入框", async () => {
  const { container, input, unmount } = await mountComposer();
  await act(async () => {
    input.blur();
  });
  expect(document.activeElement).not.toBe(input);

  const wrap = container.querySelector<HTMLElement>(".composer-input-wrap");
  if (!wrap) throw new Error("输入框容器没渲染出来");
  await act(async () => {
    wrap.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
  });
  expect(document.activeElement).toBe(input);
  await unmount();
});

test("指针按下立刻聚焦，兼容 macOS WebView 不绘制原生 caret 的情况", async () => {
  const { container, input, unmount } = await mountComposer();
  await act(async () => {
    input.blur();
  });
  const wrap = container.querySelector<HTMLElement>(".composer-input-wrap");
  if (!wrap) throw new Error("输入框容器没渲染出来");

  await act(async () => {
    wrap.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, cancelable: true }));
  });
  expect(document.activeElement).toBe(input);
  await unmount();
});

test("插入符与焦点态显式可见，不靠浏览器默认值", () => {
  const css = readFileSync(new URL("../../styles/agent-pi.css", import.meta.url), "utf8");
  const inputRule = /\.composer-input\s*\{([^}]*)\}/.exec(css)?.[1] ?? "";
  const focusRule = /\.composer-shell:focus-within\s*\{([^}]*)\}/.exec(css)?.[1] ?? "";

  expect(inputRule).toMatch(/caret-color:\s*var\(--ds-text-primary\)/);
  expect(focusRule).toMatch(/box-shadow:[^;]*0 0 0 1px/);
});

test("聚焦且输入为空时隐藏占位提示，显示闪烁竖线", async () => {
  const { container, input, unmount } = await mountComposer();
  expect(input.value).toBe("");
  expect(document.activeElement).toBe(input);
  // macOS/WKWebView 上 :focus::placeholder 的绘制时机不可靠：聚焦时直接从 DOM 摘掉占位文案。
  expect(input.getAttribute("placeholder")).toBe("");

  const wrap = container.querySelector<HTMLElement>(".composer-input-wrap");
  if (!wrap) throw new Error("输入框容器没渲染出来");
  expect(wrap.classList.contains("composer-caret-visible")).toBe(true);

  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set;
  await act(async () => {
    setter?.call(input, "任务");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  expect(wrap.classList.contains("composer-caret-visible")).toBe(false);

  await act(async () => {
    input.blur();
  });
  expect(wrap.classList.contains("composer-caret-visible")).toBe(false);
  expect(input.getAttribute("placeholder")?.length ?? 0).toBeGreaterThan(0);
  await unmount();
});

test("聚焦态占位提示透明 + 竖线闪烁动画由样式兜底", () => {
  const css = readFileSync(new URL("../../styles/agent-pi.css", import.meta.url), "utf8");
  expect(css).toMatch(/\.composer-input:focus::placeholder\s*\{[^}]*color:\s*transparent/);
  expect(css).toMatch(
    /\.composer-caret-visible::after\s*\{[^}]*animation:[^;]*composer-caret-blink/,
  );
  expect(css).toMatch(/@keyframes composer-caret-blink/);
});
