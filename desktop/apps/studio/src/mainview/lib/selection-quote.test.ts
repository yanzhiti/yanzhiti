/**
 * 划词引用的格式化与选区归属回归测试。
 *
 * 与 export-dom.test.ts 同一套脚手架：happy-dom 换 globalThis；selection 用
 * 可控的假对象替掉（happy-dom 不提供可编程的选区），getBoundingClientRect
 * 给零值 rect 即可——函数不在这里做布局校验。
 */
import { afterAll, beforeEach, expect, test } from "bun:test";
import { Window } from "happy-dom";

import { findScrollParent, formatQuote, highlightQuotedText, quotePreview, selectionQuoteTarget } from "./selection-quote";

const dom = new Window({ url: "http://localhost/" });
const GLOBALS = ["window", "document", "Element", "HTMLElement", "Node", "Text", "DocumentFragment", "SVGElement"] as const;
const saved = new Map<string, unknown>();
for (const key of GLOBALS) {
  saved.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = (dom as unknown as Record<string, unknown>)[key];
}
afterAll(() => {
  for (const [key, value] of saved) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
});

/** 用可控的假 Selection 替掉 happy-dom 的实现（它不提供可编程的选区）。 */
function stubSelection(start: Node, end: Node, text: string, collapsed = false) {
  const fake = {
    isCollapsed: collapsed,
    rangeCount: 1,
    toString: () => text,
    getRangeAt: () => ({
      startContainer: start,
      endContainer: end,
      commonAncestorContainer: start,
      // 测试环境没有布局引擎：零值 rect 形状对象，调用方不在这里校验。
      getBoundingClientRect: () => ({
        x: 0, y: 0, width: 0, height: 0, top: 0, right: 0, bottom: 0, left: 0,
        toJSON: () => ({}),
      }),
    }),
  };
  (dom.window as unknown as { getSelection: () => unknown }).getSelection = () => fake;
}

/**
 * 一条会话消息的壳：外层可带 data-message-id（消息根），内层带 data-quote-root
 * （正文根），与真实消息 DOM 的嵌套关系一致。
 */
function message(html: string, messageId?: string): HTMLElement {
  const el = document.createElement("div");
  if (messageId !== undefined) el.setAttribute("data-message-id", messageId);
  const root = document.createElement("div");
  root.setAttribute("data-quote-root", "");
  root.innerHTML = html;
  el.appendChild(root);
  return el;
}

beforeEach(() => {
  document.body.innerHTML = "";
  (dom.window as unknown as { getSelection: () => unknown }).getSelection = () => ({
    isCollapsed: true,
    rangeCount: 0,
    getRangeAt: () => null,
  });
});

test("formatQuote：单行 / 多行加 > 前缀，末尾单个换行", () => {
  expect(formatQuote("abc")).toBe("> abc\n");
  expect(formatQuote("a\nb")).toBe("> a\n> b\n");
});

test("formatQuote：空串与纯空白不产出空引用", () => {
  expect(formatQuote("")).toBe("");
  expect(formatQuote("   ")).toBe("");
});

test("selectionQuoteTarget：同一消息内的选区返回文本与定位矩形", () => {
  const a = message("<p>第一段内容</p>");
  const b = message("<p>第二段内容</p>");
  document.body.append(a, b);
  const node = a.querySelector("p")!.firstChild!;
  stubSelection(node, node, "第一段内容");
  const picked = selectionQuoteTarget();
  expect(picked).not.toBeNull();
  expect(picked!.text).toBe("第一段内容");
  expect(picked!.rect.width).toBe(0);
});

test("selectionQuoteTarget：跨两条消息的选区必须拒绝", () => {
  // 归属校验是真实 bug 边界：在别的消息里留的选区不能被当成这条消息的引用。
  const a = message("<p>第一段内容</p>");
  const b = message("<p>第二段内容</p>");
  document.body.append(a, b);
  const start = a.querySelector("p")!.firstChild!;
  const end = b.querySelector("p")!.firstChild!;
  stubSelection(start, end, "第一段内容第二段内容");
  expect(selectionQuoteTarget()).toBeNull();
});

test("selectionQuoteTarget：折叠选区 / 无 range 返回 null", () => {
  const a = message("<p>第一段内容</p>");
  document.body.append(a);
  const node = a.querySelector("p")!.firstChild!;

  stubSelection(node, node, "第一段内容", true);
  expect(selectionQuoteTarget()).toBeNull();

  (dom.window as unknown as { getSelection: () => unknown }).getSelection = () => ({
    isCollapsed: false,
    rangeCount: 0,
    getRangeAt: () => null,
    toString: () => "第一段内容",
  });
  expect(selectionQuoteTarget()).toBeNull();
});

test("selectionQuoteTarget：全空白选中文本返回 null", () => {
  const a = message("<p>   </p>");
  document.body.append(a);
  const node = a.querySelector("p")!.firstChild!;
  stubSelection(node, node, "   ");
  expect(selectionQuoteTarget()).toBeNull();
});

test("selectionQuoteTarget：起锚点没有 data-quote-root 祖先返回 null", () => {
  // 比如选到了输入框 / 侧栏：那里不在任何消息里，不提供引用。
  const plain = document.createElement("div");
  plain.innerHTML = "<p>普通文本</p>";
  document.body.append(plain);
  const node = plain.querySelector("p")!.firstChild!;
  stubSelection(node, node, "普通文本");
  expect(selectionQuoteTarget()).toBeNull();
});

test("selectionQuoteTarget：messageId 取 [data-message-id] 祖先的属性值", () => {
  const a = message("<p>第一段内容</p>", "msg-42");
  document.body.append(a);
  const node = a.querySelector("p")!.firstChild!;
  stubSelection(node, node, "第一段内容");
  const picked = selectionQuoteTarget();
  expect(picked).not.toBeNull();
  expect(picked!.messageId).toBe("msg-42");
  expect(picked!.text).toBe("第一段内容");
});

test("selectionQuoteTarget：没有 [data-message-id] 祖先时 messageId 为 null", () => {
  const a = message("<p>第二段内容</p>");
  document.body.append(a);
  const node = a.querySelector("p")!.firstChild!;
  stubSelection(node, node, "第二段内容");
  const picked = selectionQuoteTarget();
  expect(picked).not.toBeNull();
  expect(picked!.messageId).toBeNull();
});

test("quotePreview：短文本 trim 后原样返回", () => {
  expect(quotePreview("hello 世界")).toBe("hello 世界");
  expect(quotePreview("  hi  ")).toBe("hi");
});

test("quotePreview：换行（含 \\r）与连续空白折叠为单个空格", () => {
  expect(quotePreview("第一行\n第二行")).toBe("第一行 第二行");
  expect(quotePreview("a\r\nb\rc")).toBe("a b c");
  expect(quotePreview("a \t  b")).toBe("a b");
  expect(quotePreview("第一行\n\n\n第二行")).toBe("第一行 第二行");
});

test("quotePreview：超过 max 字符截断加省略号（中英文都按字符数）", () => {
  expect(quotePreview("abcdefghij", 5)).toBe("abcde…");
  expect(quotePreview("一二三四五六七八九十甲乙丙丁", 10)).toBe("一二三四五六七八九十…");
  // 恰好等于 max 不截断；默认 max 为 32
  expect(quotePreview("abcde", 5)).toBe("abcde");
  expect(quotePreview("a".repeat(33))).toBe(`${"a".repeat(32)}…`);
});

test("highlightQuotedText：命中后返回覆盖原文的 Range（跨文本节点也连续）", () => {
  const host = dom.document.createElement("div");
  host.innerHTML = "<p>你好 世界</p><p>这是一段<b>很长的</b>文字</p>";
  dom.document.body.appendChild(host);
  // 选区带空白差异：归一化匹配应命中"这是一段很长的文字"。
  // happy-dom 元素与全局 DOM lib 类型不同，跨 lib 调用点用 as unknown 桥接。
  const range = highlightQuotedText(host as unknown as Element, "这是一段  很长的文字");
  expect(range).not.toBeNull();
  expect(range!.toString().replace(/\s+/g, "")).toBe("这是一段很长的文字");
  // 找不到的文本返回 null
  expect(highlightQuotedText(host as unknown as Element, "不存在的引用内容")).toBeNull();
  host.remove();
});

test("findScrollParent：向上找最近的可滚动祖先，找不到返回 null", () => {
  const outer = dom.document.createElement("div");
  outer.style.overflowY = "auto";
  const inner = dom.document.createElement("div");
  const leaf = dom.document.createElement("p");
  inner.appendChild(leaf);
  outer.appendChild(inner);
  dom.document.body.appendChild(outer);
  expect(findScrollParent(leaf as unknown as Element)).toBe(outer as unknown as HTMLElement);
  const plain = dom.document.createElement("p");
  dom.document.body.appendChild(plain);
  expect(findScrollParent(plain as unknown as Element)).toBeNull();
  plain.remove();
  outer.remove();
});
