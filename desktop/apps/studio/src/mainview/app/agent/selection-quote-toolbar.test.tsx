import { afterAll, afterEach, beforeEach, expect, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 划词引用浮动工具条的回归测试。
 *
 * 显示 / 隐藏完全由 document 的 selectionchange 驱动（组件挂载时登记监听），
 * 测试里用手动 dispatch 模拟选区变化；Selection 用可控假对象替掉 —— 与
 * lib/selection-quote.test.ts 同一套写法（happy-dom 不提供可编程的选区）。
 * 钉住的行为：
 *   1. 选区落在 [data-quote-root] 里 → 浮出两个按钮，文案取 i18n 中文词条；
 *   2. 点「添加到会话」→ 回调收到 { text, messageId } 且工具条随后隐藏（另一按钮同理）；
 *      测试环境无 [data-message-id] 祖先时 messageId 为 null，有则透传属性值；
 *   3. 折叠选区（selectionQuoteTarget 为 null）→ 不渲染；
 *   4. 滚动 / Esc 也会隐藏。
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
  "Element",
  "Node",
  "Text",
  "DocumentFragment",
  "SVGElement",
  "Event",
  "CustomEvent",
  "MouseEvent",
  "PointerEvent",
  "KeyboardEvent",
  "MutationObserver",
  "ResizeObserver",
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

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { SelectionQuoteToolbar } = await import("./selection-quote-toolbar");
const { useUILang } = await import("@stores/ui-lang");
const { translate } = await import("../../../shared/i18n");

/** happy-dom 的 navigator.language 不是中文，渲染语言必须显式拨到 zh 再断言中文词条。 */
const zh = (key: string) => translate("zh", key);

/** 用可控的假 Selection 替掉 happy-dom 的实现（与 selection-quote.test.ts 相同）。 */
function stubSelection(start: Node, end: Node, text: string, collapsed = false) {
  const fake = {
    isCollapsed: collapsed,
    rangeCount: 1,
    toString: () => text,
    getRangeAt: () => ({
      startContainer: start,
      endContainer: end,
      commonAncestorContainer: start,
      // 测试环境没有布局引擎：零值 rect 形状对象，定位断言不在这里做。
      getBoundingClientRect: () => ({
        x: 0, y: 0, width: 0, height: 0, top: 0, right: 0, bottom: 0, left: 0,
        toJSON: () => ({}),
      }),
    }),
  };
  (dom.window as unknown as { getSelection: () => unknown }).getSelection = () => fake;
}

/** 一条会话消息的壳：外层可带 data-message-id（消息根），内层带 data-quote-root。 */
function quoteRoot(html: string, messageId?: string): HTMLElement {
  const el = document.createElement("div");
  if (messageId !== undefined) el.setAttribute("data-message-id", messageId);
  const root = document.createElement("div");
  root.setAttribute("data-quote-root", "");
  root.innerHTML = html;
  el.appendChild(root);
  document.body.appendChild(el);
  return el;
}

let container: HTMLElement;
let root: ReturnType<typeof createRoot> | null = null;
type QuotePayload = { text: string; messageId: string | null };
const added: QuotePayload[] = [];
const fresh: QuotePayload[] = [];

async function setup() {
  for (const el of Array.from(document.body.children)) el.remove();
  added.length = 0;
  fresh.length = 0;
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
}

async function renderToolbar() {
  await act(async () => {
    root!.render(
      createElement(SelectionQuoteToolbar, {
        onAddToConversation: (quote: QuotePayload) => added.push(quote),
        onAddToNewSession: (quote: QuotePayload) => fresh.push(quote),
      }),
    );
  });
}

/** 组件监听 document 的 selectionchange：手动 dispatch 触发一次取选区。 */
async function fireSelectionChange() {
  await act(async () => {
    document.dispatchEvent(new Event("selectionchange"));
  });
}

function toolbarButtons(): HTMLButtonElement[] {
  return Array.from(container.querySelectorAll<HTMLButtonElement>("button"));
}

beforeEach(() => {
  useUILang.getState().setLang("zh");
});

afterEach(async () => {
  // 必须卸载：组件的 document 级监听不能在 DOM 全局还原之后还活着。
  if (root) {
    const r = root;
    root = null;
    await act(async () => {
      r.unmount();
    });
  }
  for (const el of Array.from(document.body.children)) el.remove();
  (dom.window as unknown as { getSelection: () => unknown }).getSelection = () => ({
    isCollapsed: true,
    rangeCount: 0,
    getRangeAt: () => null,
  });
});

test("选区落在消息里：浮出两个按钮，文案是 i18n 中文词条", async () => {
  await setup();
  const messageRoot = quoteRoot("<p>第一段内容</p>");
  const node = messageRoot.querySelector("p")!.firstChild!;
  stubSelection(node, node, "第一段内容");
  await renderToolbar();

  // 还没收到 selectionchange：不显示
  expect(toolbarButtons()).toHaveLength(0);

  await fireSelectionChange();
  const buttons = toolbarButtons();
  expect(buttons).toHaveLength(2);
  expect(buttons[0]!.textContent!.trim()).toBe(zh("agent.quote.addToConversation"));
  expect(buttons[1]!.textContent!.trim()).toBe(zh("agent.quote.addToNewConversation"));
});

test("点「添加到会话」回调收到 { text, messageId }，工具条随后隐藏", async () => {
  await setup();
  const messageRoot = quoteRoot("<p>第一段内容</p>");
  const node = messageRoot.querySelector("p")!.firstChild!;
  stubSelection(node, node, "第一段内容");
  await renderToolbar();
  await fireSelectionChange();

  await act(async () => {
    toolbarButtons()[0]!.click();
  });
  // 测试环境里消息壳没有 [data-message-id] 祖先：messageId 为 null
  expect(added).toEqual([{ text: "第一段内容", messageId: null }]);
  expect(fresh).toEqual([]);
  // 点击后隐藏（点过就消失，避免同一个引用被重复添加）
  expect(toolbarButtons()).toHaveLength(0);
});

test("点「添加到新会话」同理收到 { text, messageId }", async () => {
  await setup();
  const messageRoot = quoteRoot("<p>第二段内容</p>");
  const node = messageRoot.querySelector("p")!.firstChild!;
  stubSelection(node, node, "第二段内容");
  await renderToolbar();
  await fireSelectionChange();

  await act(async () => {
    toolbarButtons()[1]!.click();
  });
  expect(fresh).toEqual([{ text: "第二段内容", messageId: null }]);
  expect(added).toEqual([]);
  expect(toolbarButtons()).toHaveLength(0);
});

test("有 [data-message-id] 祖先时回调透传来源消息 id", async () => {
  await setup();
  const messageRoot = quoteRoot("<p>第一段内容</p>", "msg-7");
  const node = messageRoot.querySelector("p")!.firstChild!;
  stubSelection(node, node, "第一段内容");
  await renderToolbar();
  await fireSelectionChange();

  await act(async () => {
    toolbarButtons()[0]!.click();
  });
  expect(added).toEqual([{ text: "第一段内容", messageId: "msg-7" }]);
});

test("折叠选区（selectionQuoteTarget 返回 null）工具条不渲染", async () => {
  await setup();
  const messageRoot = quoteRoot("<p>第一段内容</p>");
  const node = messageRoot.querySelector("p")!.firstChild!;
  stubSelection(node, node, "第一段内容", true);
  await renderToolbar();
  await fireSelectionChange();
  expect(toolbarButtons()).toHaveLength(0);
});

test("滚动与 Esc 也会隐藏工具条", async () => {
  await setup();
  const messageRoot = quoteRoot("<p>第一段内容</p>");
  const node = messageRoot.querySelector("p")!.firstChild!;
  stubSelection(node, node, "第一段内容");
  await renderToolbar();
  await fireSelectionChange();
  expect(toolbarButtons()).toHaveLength(2);

  // 滚动（capture 监听 .thread-scroll 等内层容器的滚动）→ 隐藏
  await act(async () => {
    document.dispatchEvent(new Event("scroll"));
  });
  expect(toolbarButtons()).toHaveLength(0);

  // 再次浮出后按 Esc → 隐藏
  await fireSelectionChange();
  expect(toolbarButtons()).toHaveLength(2);
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  });
  expect(toolbarButtons()).toHaveLength(0);
});
