import { afterAll, afterEach, beforeEach, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 会话内划词引用 v2：pendingQuote 消费成「引用 chip」。
 *
 * 与 pendingPrompt（提示词库「去试试」，整体替换输入框）语义互补：
 *   - pendingQuote = **不动输入框文字**，收成输入框上方的紧凑胶囊 chip
 *     （💬 图标 + 序号 + 单行预览 + hover 关闭 ×），支持多条；
 *   - 双击带 messageId 的 chip：滚动定位回来源消息并高亮（quote-flash）；
 *   - 发送时才把引用块（formatQuote）拼进正文 —— 引用永远不进输入框、不进草稿；
 *   - 消费即清（pendingQuote 回 null）；切会话清空 chips（引用不跨会话保留）；
 *   - 草稿恢复 effect 在 pendingQuote 待消费时必须让路，否则挂载竞态会用
 *     旧草稿/DB 草稿把刚注入的引用竞态覆盖掉。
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
const calls: { method: string; params: unknown }[] = [];
/** DB 里的会话草稿（getConversationDraft 返回值），按用例改。 */
let dbDraft = "";
/** sendAgentMessage 的返回值，失败回填用例改成 ok:false。 */
let sendResult: { ok: boolean; error?: string } = { ok: true };

mock.module("@lib/rpc", () => {
  const handler: ProxyHandler<Record<string, unknown>> = {
    get: (_target, prop: string) => async (params: unknown) => {
      calls.push({ method: prop, params });
      if (prop === "getSettings") return { settings: {} };
      if (prop === "getConversationDraft") return { content: dbDraft };
      if (prop === "getConversation") {
        return { conversation: { id: CONVERSATION_ID, title: "t", app: "agent" }, messages: [] };
      }
      if (prop === "sendAgentMessage") return sendResult;
      if (prop === "listChatModels") return { models: [] };
      if (prop === "getAgentPermissions") return { mode: "auto" };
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
const { useUILang } = await import("@stores/ui-lang");
const { translate } = await import("../../../shared/i18n");
const { formatQuote, quotePreview } = await import("@lib/selection-quote");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

beforeEach(() => {
  dbDraft = "";
  sendResult = { ok: true };
  useChatStore.getState().setPendingPrompt(null);
  useChatStore.getState().setPendingQuote(null);
  useChatStore.getState().clearDraft(CONVERSATION_ID);
  useChatStore.getState().setActiveConversation(CONVERSATION_ID);
  useChatStore.getState().setActiveMessages([]);
  useChatStore.getState().setStreaming(false);
  useAgentStore.getState().setMode("agent");
  useAgentStore.getState().setRunning(false);
});

afterEach(() => {
  for (const el of Array.from(document.body.children)) el.remove();
  calls.length = 0;
});

/** 写值必须走原生 setter，否则 React 的 value tracker 看不见这次输入。 */
async function type(input: HTMLTextAreaElement, text: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set;
  await act(async () => {
    setter?.call(input, text);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

/** 模拟划词引用注入：与 agent-screen 的 addQuoteToConversation 同一形状。 */
async function injectQuote(text: string, messageId?: string) {
  await act(async () => {
    useChatStore.getState().setPendingQuote({
      text,
      sourceConversationId: CONVERSATION_ID,
      messageId,
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

async function mount() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  const render = (conversationId: number) =>
    createElement(
      QueryClientProvider,
      { client },
      createElement(AgentComposer, { conversationId, mode: "agent" }),
    );
  await act(async () => {
    root.render(render(CONVERSATION_ID));
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  const input = container.querySelector<HTMLTextAreaElement>("textarea.composer-input");
  if (!input) throw new Error("输入框没渲染出来");
  return {
    container,
    input,
    /** 同一根下切会话（不走重挂载，专门压切会话清空 chips 的 effect 路径）。 */
    rerender: async (conversationId: number) => {
      await act(async () => {
        root.render(render(conversationId));
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
    },
    unmount: async () => act(async () => root.unmount()),
  };
}

const sentContents = () =>
  calls
    .filter((call) => call.method === "sendAgentMessage")
    .map((call) => (call.params as { content?: string }).content ?? "");
const locateHint = () => translate(useUILang.getState().lang, "agent.quote.locateHint");

async function clickSend(container: HTMLElement) {
  const sendBtn = container.querySelector<HTMLButtonElement>("button.send-btn");
  if (!sendBtn) throw new Error("发送按钮没渲染出来");
  await act(async () => {
    sendBtn.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return sendBtn;
}

test("引用注入：输入框文字不变，收成 chip（预览/序号正确）；再加一条变「2.」", async () => {
  const { container, input, unmount } = await mount();
  await type(input, "帮我解释");
  await injectQuote("配置步骤\n第二步");
  // v2 关键差异：引用不再写进输入框
  expect(input.value).toBe("帮我解释");
  const chips = container.querySelectorAll<HTMLElement>(".quote-chip");
  expect(chips.length).toBe(1);
  expect(chips[0]!.querySelector(".quote-chip-index")!.textContent).toBe("1.");
  expect(chips[0]!.querySelector(".quote-chip-preview")!.textContent).toBe(
    quotePreview("配置步骤\n第二步"),
  );
  await injectQuote("第二条引用");
  const chips2 = container.querySelectorAll<HTMLElement>(".quote-chip");
  expect(chips2.length).toBe(2);
  expect(chips2[1]!.querySelector(".quote-chip-index")!.textContent).toBe("2.");
  expect(chips2[1]!.querySelector(".quote-chip-preview")!.textContent).toBe(quotePreview("第二条引用"));
  await unmount();
});

test("点 × 删第一条：剩余 chip 编号自动前移成「1.」", async () => {
  const { container, unmount } = await mount();
  await injectQuote("第一条引用");
  await injectQuote("第二条引用");
  const firstX = container.querySelector<HTMLElement>(".quote-chip .quote-chip-x");
  expect(firstX).toBeTruthy();
  await act(async () => {
    firstX!.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  const chips = container.querySelectorAll<HTMLElement>(".quote-chip");
  expect(chips.length).toBe(1);
  expect(chips[0]!.querySelector(".quote-chip-index")!.textContent).toBe("1.");
  expect(chips[0]!.querySelector(".quote-chip-preview")!.textContent).toBe(quotePreview("第二条引用"));
  await unmount();
});

test("有 chip 时发送：sendAgentMessage 收到引用块 + 空行 + 输入文字；发送后 chips 清空", async () => {
  const { container, input, unmount } = await mount();
  await type(input, "帮我看看");
  await injectQuote("配置步骤");
  await clickSend(container);
  // formatQuote 末尾自带 \n，引用块与正文之间恰好空一行
  expect(sentContents()).toEqual([`${formatQuote("配置步骤")}\n帮我看看`]);
  // 乐观插入的用户气泡用的就是合并后的内容
  const msgs = useChatStore.getState().activeMessages;
  expect(msgs[msgs.length - 1]?.content).toBe(`${formatQuote("配置步骤")}\n帮我看看`);
  expect(container.querySelectorAll(".quote-chip").length).toBe(0);
  expect(input.value).toBe("");
  await unmount();
});

test("发送失败回填：输入框恢复原文字（不带引用），chips 恢复", async () => {
  sendResult = { ok: false, error: "boom" };
  const { container, input, unmount } = await mount();
  await type(input, "帮我看看");
  await injectQuote("配置步骤");
  await clickSend(container);
  expect(input.value).toBe("帮我看看");
  const chips = container.querySelectorAll<HTMLElement>(".quote-chip");
  expect(chips.length).toBe(1);
  expect(chips[0]!.querySelector(".quote-chip-preview")!.textContent).toBe(quotePreview("配置步骤"));
  sendResult = { ok: true };
  await unmount();
});

test("只有引用 chip、输入框为空：canSend 成立，发送内容就是引用块", async () => {
  const { container, unmount } = await mount();
  await injectQuote("配置步骤");
  const sendBtn = await clickSend(container);
  expect(sendBtn.disabled).toBe(false);
  expect(sentContents()).toEqual([formatQuote("配置步骤").trim()]);
  expect(container.querySelectorAll(".quote-chip").length).toBe(0);
  await unmount();
});

test("双击带 messageId 的 chip：滚动定位到原文消息并加 quote-flash（1.6s 后摘掉）", async () => {
  const { container, unmount } = await mount();
  const anchor = document.createElement("div");
  anchor.setAttribute("data-message-id", "42");
  document.body.appendChild(anchor);
  let scrolled = false;
  (anchor as unknown as { scrollIntoView?: () => void }).scrollIntoView = () => {
    scrolled = true;
  };
  await injectQuote("原文引用内容", "42");
  const chip = container.querySelector<HTMLElement>(".quote-chip");
  expect(chip).toBeTruthy();
  expect(chip!.title).toBe(`原文引用内容 · ${locateHint()}`);
  await act(async () => {
    chip!.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(scrolled).toBe(true);
  expect(anchor.classList.contains("quote-flash")).toBe(true);
  // 1600ms 定时器到点：高亮类被摘掉（定时器清理正确，不残留）
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 1700));
  });
  expect(anchor.classList.contains("quote-flash")).toBe(false);
  await unmount();
});

test("无 messageId 的 chip（如来自旧会话）双击无动作", async () => {
  const { container, unmount } = await mount();
  await injectQuote("旧会话引用");
  const chip = container.querySelector<HTMLElement>(".quote-chip");
  await act(async () => {
    chip!.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(document.querySelector(".quote-flash")).toBeNull();
  await unmount();
});

test("切换会话：引用 chips 清空（引用不跨会话保留，草稿才恢复）", async () => {
  const { container, rerender, unmount } = await mount();
  await injectQuote("配置步骤");
  expect(container.querySelectorAll(".quote-chip").length).toBe(1);
  await rerender(8);
  expect(container.querySelectorAll(".quote-chip").length).toBe(0);
  await unmount();
});

test("消费后 pendingQuote 清回 null（不会重复注入）", async () => {
  const { container, unmount } = await mount();
  await injectQuote("配置步骤");
  expect(useChatStore.getState().pendingQuote).toBeNull();
  expect(container.querySelectorAll(".quote-chip").length).toBe(1);
  await unmount();
});

test("挂载时已有 pendingQuote：草稿恢复让路，DB 草稿不覆盖刚注入的引用", async () => {
  dbDraft = "数据库里的旧草稿";
  await act(async () => {
    useChatStore.getState().setPendingQuote({
      text: "配置步骤",
      sourceConversationId: CONVERSATION_ID,
      messageId: "42",
    });
  });
  const { container, input, unmount } = await mount();
  // 引用不写输入框：输入框保持空，引用只出现在 chip 上
  expect(input.value).toBe("");
  expect(container.querySelectorAll(".quote-chip").length).toBe(1);
  const draftCalls = calls.filter((call) => call.method === "getConversationDraft");
  expect(draftCalls).toEqual([]);
  await unmount();
});

test("pendingPrompt 语义不受影响：仍是整体替换", async () => {
  const { input, unmount } = await mount();
  await type(input, "帮我解释");
  await act(async () => {
    useChatStore.getState().setPendingPrompt("替换后的整段提示词");
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(input.value).toBe("替换后的整段提示词");
  await unmount();
});
