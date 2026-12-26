import { afterAll, afterEach, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 会话输入区的剪贴板行为：键盘 Ctrl/Cmd+C/V 交给 webview 原生，混合剪贴板不能吞文字。
 *
 * 已发生的问题：从网页连图带说明一起复制时，handlePaste 见到 file item 就 preventDefault，
 * 把文件暂存成附件，但 text/plain 那半截被一起丢掉 —— 用户看到的是"粘贴没反应"。
 * 这里钉住：纯文本走原生；含文件时附件照旧暂存，文字必须补回输入框（光标处、替换选区）。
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
  "ClipboardEvent",
  "DataTransfer",
  "File",
  "FileReader",
  "Blob",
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
const calls: { method: string; params: unknown }[] = [];

mock.module("@lib/rpc", () => {
  const handler: ProxyHandler<Record<string, unknown>> = {
    get: (_target, prop: string) => async (params: unknown) => {
      calls.push({ method: prop, params });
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
      if (prop === "stageChatImageFromData") return { images: [] };
      if (prop === "sendAgentMessage") return { ok: true };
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
  calls.length = 0;
  useAgentStore.getState().setModelNotice(null);
  // 输入区会把草稿写进共享 store；不清掉的话下一个用例挂载时会把它当草稿恢复。
  useChatStore.getState().setDraft(CONVERSATION_ID, "");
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
  return { input, unmount: async () => act(async () => root.unmount()) };
}

/** 写值必须走原生 setter，否则 React 的 value tracker 看不见这次输入。 */
async function type(input: HTMLTextAreaElement, text: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set;
  await act(async () => {
    setter?.call(input, text);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

function image(name: string, type = "image/png") {
  return new File(["bytes"], name, { type });
}

/** 轮询等待异步链路完成：FileReader 的 onload 与附件 RPC 耗时随负载波动，
 * 固定 40ms 定时在全量跑时偶发不够用（曾出现过一次偶发失败）。 */
async function waitFor(ready: () => boolean, timeoutMs = 2000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!ready()) {
    if (Date.now() > deadline) throw new Error("waitFor 超时：异步粘贴链路未在期限内完成");
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
}

async function paste(
  input: HTMLTextAreaElement,
  text: string | null,
  files: File[] = [],
  ready?: () => boolean,
) {
  const data = new DataTransfer();
  if (text !== null) data.setData("text/plain", text);
  for (const file of files) data.items.add(file);
  const event = new ClipboardEvent("paste", {
    bubbles: true,
    cancelable: true,
    clipboardData: data,
  });
  await act(async () => {
    input.dispatchEvent(event);
    if (ready) await waitFor(ready);
    else await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return event;
}

async function pressKey(input: HTMLTextAreaElement, key: string, mods: KeyboardEventInit = {}) {
  const event = new KeyboardEvent("keydown", {
    key,
    bubbles: true,
    cancelable: true,
    ...mods,
  });
  await act(async () => {
    input.dispatchEvent(event);
  });
  return event;
}

test("纯文本粘贴不被拦截，交给 webview 默认行为（Win/Linux 和 macOS 同一条路）", async () => {
  const { input, unmount } = await mountComposer();
  await type(input, "abc");
  const event = await paste(input, "XYZ");
  expect(event.defaultPrevented).toBe(false);
  expect(input.value).toBe("abc");
  await unmount();
});

test("图片连说明文字一起粘贴：文字进输入框，图片照旧暂存为附件", async () => {
  const { input, unmount } = await mountComposer();
  const event = await paste(
    input,
    "这是图片说明",
    [image("shot.png")],
    () =>
      calls.some((call) => call.method === "stageChatImageFromData") &&
      input.value === "这是图片说明",
  );
  expect(event.defaultPrevented).toBe(true);
  expect(input.value).toBe("这是图片说明");
  expect(calls.filter((call) => call.method === "stageChatImageFromData")).toHaveLength(1);
  await unmount();
});

test("混合粘贴的文字落在光标处并替换选区，不追加到末尾", async () => {
  const { input, unmount } = await mountComposer();
  await type(input, "abcdef");
  await act(async () => {
    input.setSelectionRange(2, 4);
  });
  await paste(
    input,
    "XX",
    [image("shot.png")],
    () =>
      calls.some((call) => call.method === "stageChatImageFromData") && input.value === "abXXef",
  );
  expect(input.value).toBe("abXXef");
  await unmount();
});

test("不支持的图片格式不会连带吞掉说明文字", async () => {
  const { input, unmount } = await mountComposer();
  // 完成信号：拒绝路径以 modelNotice 弹出收尾，等它出现再断言「没有暂存调用」。
  await paste(input, "这段文字要留住", [image("scan.tiff", "image/tiff")], () =>
    Boolean(useAgentStore.getState().modelNotice),
  );
  expect(input.value).toBe("这段文字要留住");
  expect(calls.filter((call) => call.method === "stageChatImageFromData")).toHaveLength(0);
  expect(useAgentStore.getState().modelNotice).toBeTruthy();
  await unmount();
});

test("Ctrl/Cmd+C 与 Ctrl/Cmd+V 不被 keydown 拦截", async () => {
  const { input, unmount } = await mountComposer();
  for (const key of ["c", "v"]) {
    for (const mods of [{ ctrlKey: true }, { metaKey: true }]) {
      const event = await pressKey(input, key, mods);
      expect(event.defaultPrevented).toBe(false);
    }
  }
  await unmount();
});

test("Shift+Enter 不拦截（换行交给原生），普通 Enter 仍由输入区接管发送", async () => {
  const { input, unmount } = await mountComposer();
  expect((await pressKey(input, "Enter", { shiftKey: true })).defaultPrevented).toBe(false);
  expect((await pressKey(input, "Enter")).defaultPrevented).toBe(true);
  await unmount();
});

// ---------------------------------------------------------------------------
// 超大文件必须有提示（不能静默丢弃）：超过 512KB 的文本 / 文档文件暂不支持，
// 之前 `if (file.size > 512*1024) continue;` 直接跳过、界面上"粘贴没反应"。
// 规范：超限文件不暂存，但要像不支持图片那样弹 notice 报出被跳过的文件名；
// 未超限的文件照常暂存、不弹提示。
// ---------------------------------------------------------------------------

test("超过 512KB 的文本文件粘贴：不暂存，但弹 notice 报出文件名", async () => {
  const { input, unmount } = await mountComposer();
  const big = new File(["x".repeat(513 * 1024)], "big.txt", { type: "text/plain" });
  await paste(
    input,
    null,
    [big],
    () => Boolean(useAgentStore.getState().modelNotice),
  );
  expect(useAgentStore.getState().modelNotice).toContain("big.txt");
  expect(calls.some((call) => call.method === "stageChatImageFromData")).toBe(false);
  await unmount();
});

test("超过 512KB 的文档粘贴：同样弹 notice，不静默丢弃", async () => {
  const { input, unmount } = await mountComposer();
  const bigDoc = new File(["x".repeat(513 * 1024)], "big.pdf", {
    type: "application/pdf",
  });
  await paste(
    input,
    null,
    [bigDoc],
    () => Boolean(useAgentStore.getState().modelNotice),
  );
  expect(useAgentStore.getState().modelNotice).toContain("big.pdf");
  await unmount();
});

test("未超限的文本文件照常暂存，不弹 notice", async () => {
  const { input, unmount } = await mountComposer();
  const small = new File(["hello"], "small.txt", { type: "text/plain" });
  await paste(input, null, [small]);
  // 给异步链路一点时间，确认没有误报。
  await new Promise((resolve) => setTimeout(resolve, 100));
  expect(useAgentStore.getState().modelNotice).toBeNull();
  await unmount();
});
