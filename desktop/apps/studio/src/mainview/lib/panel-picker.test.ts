/**
 * 面板浏览器「选择元素」：选择器生成、引用格式化与 host-message 解析的回归测试。
 *
 * 与 selection-quote.test.ts 同一套脚手架：happy-dom 换 globalThis，纯 DOM 函数
 * 直接在测试环境里跑（注入脚本里嵌入的正是这份序列化源码）。
 */
import { afterAll, describe, expect, test } from "bun:test";
import { Window } from "happy-dom";

import {
  buildUniqueSelector,
  formatPickQuote,
  parsePanelPickMessage,
  pickerSetExpression,
} from "./panel-picker";

const dom = new Window({ url: "https://example.com/page" });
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

function mount(html: string): HTMLElement {
  const root = document.createElement("div");
  root.innerHTML = html;
  document.body.appendChild(root);
  return root;
}

describe("buildUniqueSelector", () => {
  test("唯一 id 直接命中", () => {
    const root = mount('<div id="login-submit">登录</div>');
    const el = root.querySelector("#login-submit")!;
    expect(buildUniqueSelector(el)).toBe("#login-submit");
  });

  test("重复 id 回退到路径", () => {
    const root = mount('<div><i id="dup"></i><i id="dup"></i></div>');
    const el = root.querySelectorAll("#dup")[1]!;
    const selector = buildUniqueSelector(el);
    expect(selector).not.toBe("#dup");
    expect(document.querySelectorAll(selector).length).toBe(1);
    expect(document.querySelectorAll(selector)[0]).toBe(el);
  });

  test("无 id 时按 tag 路径定位", () => {
    const root = mount("<div><p>只有一段</p><p>另一段</p></div>");
    const el = root.querySelectorAll("p")[0]!;
    const selector = buildUniqueSelector(el);
    expect(document.querySelectorAll(selector).length).toBe(1);
    expect(document.querySelectorAll(selector)[0]).toBe(el);
  });

  test("同标签兄弟用 nth-of-type 区分", () => {
    const root = mount("<ul><li>a</li><li>b</li><li>c</li></ul>");
    const el = root.querySelectorAll("li")[2]!;
    const selector = buildUniqueSelector(el);
    expect(selector).toContain("li:nth-of-type(3)");
    expect(document.querySelectorAll(selector)[0]).toBe(el);
  });

  test("生成的选择器都能唯一定位原元素", () => {
    const root = mount(`
      <section class="wrap">
        <div class="row"><span data-x="1">one</span><span>two</span></div>
        <div class="row"><button data-x="2">go</button></div>
      </section>
    `);
    for (const el of Array.from(root.querySelectorAll("span, button"))) {
      const selector = buildUniqueSelector(el);
      expect(selector).not.toBe("");
      expect(document.querySelectorAll(selector).length).toBe(1);
      expect(document.querySelectorAll(selector)[0]).toBe(el);
    }
  });

  test("非 Element 入参返回空串", () => {
    // happy-dom 的 document.body 跨文档判断：直接传字符串走健壮性分支。
    expect(buildUniqueSelector(null as unknown as Element)).toBe("");
  });
});

describe("formatPickQuote", () => {
  test("包含 URL / 标签 / 选择器 / 文本与 outerHTML 代码块", () => {
    const text = formatPickQuote({
      url: "https://example.com/page",
      tag: "button",
      selector: "#submit",
      text: " 提交\n订单 ",
      html: '<button id="submit">提交订单</button>',
    });
    expect(text).toContain("https://example.com/page");
    expect(text).toContain("`button`");
    expect(text).toContain("`#submit`");
    expect(text).toContain("提交 订单");
    expect(text).toContain("```html");
    expect(text).toContain('<button id="submit">提交订单</button>');
  });

  test("文本 / HTML 为空时省略对应段", () => {
    const text = formatPickQuote({
      url: "https://example.com/",
      tag: "img",
      selector: "img",
      text: "",
      html: "",
    });
    expect(text).not.toContain("文本:");
    expect(text).not.toContain("outerHTML");
    expect(text).not.toContain("```");
  });
});

describe("parsePanelPickMessage", () => {
  const payload = {
    kind: "panel-pick",
    url: "https://example.com/",
    tag: "div",
    selector: "#a",
    text: "hello",
    html: "<div id=a>hello</div>",
  };

  test("对象形式", () => {
    expect(parsePanelPickMessage(payload)).toEqual({
      url: "https://example.com/",
      tag: "div",
      selector: "#a",
      text: "hello",
      html: "<div id=a>hello</div>",
    });
  });

  test("JSON 字符串形式", () => {
    expect(parsePanelPickMessage(JSON.stringify(payload))).toEqual({
      url: "https://example.com/",
      tag: "div",
      selector: "#a",
      text: "hello",
      html: "<div id=a>hello</div>",
    });
  });

  test("取消事件", () => {
    expect(parsePanelPickMessage({ kind: "panel-pick-cancel" })).toBe("cancel");
    expect(parsePanelPickMessage(JSON.stringify({ kind: "panel-pick-cancel" }))).toBe("cancel");
  });

  test("其他 kind / 非法输入返回 null；缺字段降级为空串", () => {
    expect(parsePanelPickMessage({ kind: "panel-popup", url: "x" })).toBeNull();
    expect(parsePanelPickMessage("not json")).toBeNull();
    expect(parsePanelPickMessage(null)).toBeNull();
    const missing = parsePanelPickMessage({ kind: "panel-pick", url: "u", selector: "s" });
    expect(missing).toEqual({ url: "u", tag: "", selector: "s", text: "", html: "" });
  });
});

describe("pickerSetExpression", () => {
  test("生成安全布尔开关语句", () => {
    expect(pickerSetExpression(true)).toBe(
      'typeof window.__yanzhitiPanelPickerSet === "function" && window.__yanzhitiPanelPickerSet(true);',
    );
    expect(pickerSetExpression(false)).toContain("window.__yanzhitiPanelPickerSet(false)");
  });

  test("注入脚本模板内嵌的 buildUniqueSelector 源码可直接求值", () => {
    // 序列化（可能被压缩过）后仍必须是合法 JS：求值即验证。
    const fn = eval(`(${buildUniqueSelector.toString()})`) as typeof buildUniqueSelector;
    const root = mount('<p id="probe">ok</p>');
    const el = root.querySelector("#probe")!;
    expect(fn(el)).toBe("#probe");
  });
});
