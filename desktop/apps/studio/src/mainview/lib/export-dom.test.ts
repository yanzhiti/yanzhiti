/**
 * DOM 片段清理与选区归属的回归测试。
 *
 * 导出文件会脱离应用 CSP，所以「脚本 / 事件属性 / 危险 URL 必须消失」是安全边界；
 * 选区归属是另一个真实 bug：旧 copy 直接读全局 selection，在别处留的选区会被误复制。
 */
import { afterAll, beforeEach, expect, test } from "bun:test";
import { Window } from "happy-dom";

import { cleanFragment, hasSelectionIn, selectionFragment } from "./export-dom";

const dom = new Window({ url: "http://localhost/" });
const GLOBALS = [
  "window",
  "document",
  "Element",
  "HTMLElement",
  "Node",
  "Text",
  "DocumentFragment",
  "SVGElement",
] as const;
const saved = new Map<string, unknown>();
for (const key of GLOBALS) {
  saved.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = (
    dom as unknown as Record<string, unknown>
  )[key];
}
afterAll(() => {
  for (const [key, value] of saved) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
});

/** 用一个可控的假 Selection 替掉 happy-dom 的实现（它不实现 cloneContents）。 */
function stubSelection(start: Node, end: Node, fragment: DocumentFragment, collapsed = false) {
  const fake = {
    isCollapsed: collapsed,
    rangeCount: 1,
    getRangeAt: () => ({
      startContainer: start,
      endContainer: end,
      commonAncestorContainer: start,
      // 每次给新的克隆：selectionFragment 会 appendChild 移走节点，
      // 复用同一个 fragment 会让第二次调用拿到空内容。
      cloneContents: () => fragment.cloneNode(true),
    }),
  };
  (dom.window as unknown as { getSelection: () => unknown }).getSelection = () => fake;
}

function host(html: string): HTMLElement {
  const el = document.createElement("div");
  el.innerHTML = html;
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

test("cleanFragment：剥脚本 / iframe / 事件属性 / javascript: URL / 交互控件", () => {
  const html = cleanFragment(
    host(`
      <h2>标题</h2>
      <p onclick="evil()">正文 <a href="javascript:evil()">坏链接</a></p>
      <script>evil()</script>
      <iframe src="https://evil.example"></iframe>
      <button type="button">下载</button>
      <img src="https://cdn.example/a.png" onload="evil()" alt="图">
    `),
  );
  expect(html).toContain("<h2>标题</h2>");
  expect(html).not.toContain("<script");
  expect(html).not.toContain("<iframe");
  expect(html).not.toContain("<button");
  expect(html).not.toContain("onclick");
  expect(html).not.toContain("onload");
  expect(html).not.toContain("javascript:");
});

test("cleanFragment：Streamdown 图片外壳只留纯 img，KaTeX/Shiki 类名保留", () => {
  const html = cleanFragment(
    host(`
      <div data-streamdown="image-wrapper">
        <div class="group relative">
          <img data-streamdown="image" src="http://127.0.0.1:19782/chat/a.webp" alt="示意图" width="320">
          <button>下载</button>
        </div>
        <span data-streamdown="image-fallback">示意图</span>
      </div>
      <span class="katex"><annotation encoding="application/x-tex">x^2</annotation></span>
      <pre class="shiki github-dark"><code><span class="line">const a = 1;</span></code></pre>
    `),
  );
  expect(html).toContain('<img src="http://127.0.0.1:19782/chat/a.webp" alt="示意图" width="320"');
  expect(html).not.toContain("data-streamdown");
  expect(html).not.toContain("group-hover");
  expect(html).not.toContain("下载");
  expect(html).toContain("katex");
  expect(html).toContain("shiki");
});

test("cleanFragment：内联 SVG 里的脚本被删除，viewBox 保留", () => {
  // happy-dom 解析 <svg><script>…</script> 时会吞掉后面的兄弟节点，
  // 所以 SVG 单独测（浏览器里不会这样）。
  const html = cleanFragment(host('<svg viewBox="0 0 10 10"><script>evil()</script></svg>'));
  expect(html).toContain("viewBox");
  expect(html).not.toContain("<script");
  expect(html).not.toContain("evil()");
});

test("selectionFragment：保留结构，且只接受属于本消息的选区", () => {
  const mine = host("<table><tr><td>数据</td></tr></table><p>说明</p>");
  const others = host("<p>别处</p>");
  document.body.append(mine, others);
  const inside = mine.querySelector("td")!.firstChild!;
  const outside = others.firstChild!.firstChild!;
  const fragment = document.createDocumentFragment();
  const table = document.createElement("table");
  const tr = document.createElement("tr");
  const td = document.createElement("td");
  td.textContent = "数据";
  tr.appendChild(td);
  table.appendChild(tr);
  fragment.appendChild(table);

  stubSelection(inside, inside, fragment);
  const picked = selectionFragment(mine);
  expect(picked).not.toBeNull();
  expect(picked!.html).toContain("<table");
  expect(picked!.html).toContain("数据");
  expect(picked!.selection).toBe(true);
  expect(hasSelectionIn(mine)).toBe(true);

  // 选区落在别的消息里：必须拒绝，不能把别人的内容导出去。
  stubSelection(outside, outside, fragment);
  expect(selectionFragment(mine)).toBeNull();
  expect(hasSelectionIn(mine)).toBe(false);
  expect(selectionFragment(null)).not.toBeNull();
});

test("selectionFragment：折叠选区 / 空白选区返回 null", () => {
  const mine = host("<p>内容</p>");
  document.body.append(mine);
  const node = mine.firstChild!.firstChild!;
  const empty = document.createDocumentFragment();
  empty.appendChild(document.createTextNode("   "));
  stubSelection(node, node, empty);
  expect(selectionFragment(mine)).toBeNull();

  stubSelection(node, node, document.createDocumentFragment(), true);
  expect(selectionFragment(mine)).toBeNull();
});

test("cleanFragment：表格 / 代码块卡片拆成纯 table / pre，Shiki 颜色固化", () => {
  const html = cleanFragment(
    host(`
      <div data-streamdown="table-wrapper">
        <div class="flex"><div class="relative"></div><button>复制</button></div>
        <div><table><tr><th>A</th></tr><tr><td>1</td></tr></table></div>
      </div>
      <div data-streamdown="code-block">
        <div data-streamdown="code-block-header"><span>js</span></div>
        <div data-streamdown="code-block-actions"></div>
        <div><pre><code><span style="--sdm-c: #D73A49;">const</span></code></pre></div>
      </div>
    `),
  );
  expect(html).toContain("<table");
  expect(html).toContain("<pre>");
  expect(html).not.toContain("table-wrapper");
  expect(html).not.toContain("code-block-header");
  expect(html).not.toContain("复制");
  expect(html).not.toContain(">js<");
  expect(html).toContain("color: #D73A49");
});
