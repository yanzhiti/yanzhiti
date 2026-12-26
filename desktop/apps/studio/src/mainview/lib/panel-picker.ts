/**
 * 面板浏览器的「选择元素模式」注入脚本（每个文档生命周期都重新注入一次）。
 *
 * 与 panel-guard.ts 同一模式：脚本常驻（`window.__yanzhitiPanelPicker` 防重复），
 * 通过 `window.__yanzhitiPanelPickerSet(on)` 开关；开启后悬停高亮、点击拦截，
 * 把元素信息（URL / 选择器 / 文本 / outerHTML 摘要）通过 host-message 上报，
 * 由浏览器面板交给 Agent 输入框（pendingQuote 引用胶囊）。
 *
 * 拾取是只读操作：只取页面里用户能看到的结构信息，不提交、不导航；点击被
 * preventDefault 拦下，页面自身不会响应这次点击。iframe 内不拾取 —— 脚本只
 * 注入顶层文档，与 guard 一致。
 */

/**
 * 为元素生成一条尽量唯一的 CSS 选择器：有唯一 id 直接用 id；否则自下而上拼
 * `tag:nth-of-type(n)` 路径，每拼一层就用 querySelectorAll 验证唯一，唯一即停。
 * 纯 DOM 实现、不引用任何模块外变量 —— 会被 toString() 嵌进注入脚本，单测也在
 * happy-dom 里直接跑这一份。
 */
export function buildUniqueSelector(el: Element): string {
  if (!(el instanceof Element) || !el.ownerDocument) return "";
  const doc = el.ownerDocument;

  // id 优先：页面里唯一才用（重复 id 的脏页面不保证能定位）。
  const id = el.getAttribute("id");
  if (id) {
    const escaped = `#${id.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}`;
    try {
      if (doc.querySelectorAll(escaped).length === 1) return escaped;
    } catch {
      // 非法 id（如纯数字开头）交给路径回退。
    }
  }

  const segments: string[] = [];
  let node: Element | null = el;
  while (node && node !== doc.documentElement) {
    const tag = node.tagName.toLowerCase();
    const parent: Element | null = node.parentElement;
    if (!parent) {
      segments.unshift(tag);
      break;
    }
    // nth-of-type 只在同标签兄弟 > 1 时才需要。
    const sameTag = Array.from(parent.children).filter((c) => c.tagName === node!.tagName);
    segments.unshift(sameTag.length > 1 ? `${tag}:nth-of-type(${sameTag.indexOf(node) + 1})` : tag);
    const candidate = segments.join(" > ");
    try {
      if (doc.querySelectorAll(candidate).length === 1) return candidate;
    } catch {
      // 理论上不会发生；继续向上拼。
    }
    node = parent;
  }
  // 兜底：整条路径（html > body > …）。
  return segments.join(" > ");
}

/** 拾取脚本回传给面板的元素信息。 */
export type PanelPickPayload = {
  url: string;
  tag: string;
  selector: string;
  /** 元素可见文本（截断到 500 字符）。 */
  text: string;
  /** outerHTML 摘要（截断到 2000 字符）。 */
  html: string;
};

const TEXT_LIMIT = 500;
const HTML_LIMIT = 2000;

// buildUniqueSelector 不引用模块外变量，序列化进脚本后可在页面里独立运行。
const PICKER_FN_SOURCE = buildUniqueSelector.toString();

export const PANEL_PICKER_SCRIPT = String.raw`
(function () {
  if (window.__yanzhitiPanelPicker) return;
  window.__yanzhitiPanelPicker = true;

  var buildUniqueSelector = ${PICKER_FN_SOURCE};

  var send = function (payload) {
    try {
      if (typeof window.__electrobunSendToHost === "function") {
        window.__electrobunSendToHost(payload);
        return true;
      }
    } catch (error) {
      /* 通道不可用：本次拾取静默丢弃 */
    }
    return false;
  };

  var state = { on: false, overlay: null };

  var ensureOverlay = function () {
    if (state.overlay && state.overlay.ownerDocument) return state.overlay;
    var div = document.createElement("div");
    div.setAttribute("data-yanzhiti-pick-overlay", "");
    var style = div.style;
    style.position = "fixed";
    style.left = "0";
    style.top = "0";
    style.width = "0";
    style.height = "0";
    style.border = "2px solid #6366f1";
    style.background = "rgba(99,102,241,0.15)";
    style.borderRadius = "2px";
    style.pointerEvents = "none";
    style.zIndex = "2147483647";
    style.display = "none";
    (document.body || document.documentElement).appendChild(div);
    state.overlay = div;
    return div;
  };

  var hideOverlay = function () {
    if (state.overlay) state.overlay.style.display = "none";
  };

  var showOverlayFor = function (el) {
    try {
      var rect = el.getBoundingClientRect();
      if (!rect || (rect.width <= 0 && rect.height <= 0)) {
        hideOverlay();
        return;
      }
      var div = ensureOverlay();
      div.style.left = rect.left + "px";
      div.style.top = rect.top + "px";
      div.style.width = rect.width + "px";
      div.style.height = rect.height + "px";
      div.style.display = "block";
    } catch (error) {
      hideOverlay();
    }
  };

  var extract = function (el) {
    var text = "";
    var html = "";
    try {
      text = String(el.innerText || el.textContent || "").trim().slice(0, ${TEXT_LIMIT});
    } catch (error) {
      text = "";
    }
    try {
      html = String(el.outerHTML || "").slice(0, ${HTML_LIMIT});
    } catch (error) {
      html = "";
    }
    return {
      kind: "panel-pick",
      url: location.href,
      tag: String(el.tagName || "").toLowerCase(),
      selector: buildUniqueSelector(el),
      text: text,
      html: html,
    };
  };

  // 拾取期间的所有交互都在捕获阶段截住：高亮跟随悬停，点击只产出引用。
  var onMouseMove = function (event) {
    if (!state.on) return;
    var node = event.target;
    if (!node || node.nodeType !== 1 || node === document.documentElement || node === document.body) {
      hideOverlay();
      return;
    }
    showOverlayFor(node);
  };

  var onClick = function (event) {
    if (!state.on) return;
    event.preventDefault();
    event.stopPropagation();
    event.stopImmediatePropagation();
    var node = event.target;
    if (!node || node.nodeType !== 1 || node === document.documentElement || node === document.body) return;
    send(extract(node));
    // 保持模式：连续拾取，退出靠 Esc / 工具栏开关（参考 Trae 的元素选择）。
  };

  var onKeyDown = function (event) {
    if (!state.on || event.key !== "Escape") return;
    event.preventDefault();
    event.stopPropagation();
    setEnabled(false);
    send({ kind: "panel-pick-cancel" });
  };

  var onScrollOrResize = function () {
    // 布局变了的高亮框是误导：先藏掉，鼠标再动时会重画。
    hideOverlay();
  };

  function setEnabled(on) {
    var next = on === true;
    if (state.on === next) return;
    state.on = next;
    if (next) {
      window.addEventListener("mousemove", onMouseMove, true);
      window.addEventListener("click", onClick, true);
      window.addEventListener("keydown", onKeyDown, true);
      window.addEventListener("scroll", onScrollOrResize, true);
      window.addEventListener("resize", onScrollOrResize, true);
    } else {
      window.removeEventListener("mousemove", onMouseMove, true);
      window.removeEventListener("click", onClick, true);
      window.removeEventListener("keydown", onKeyDown, true);
      window.removeEventListener("scroll", onScrollOrResize, true);
      window.removeEventListener("resize", onScrollOrResize, true);
      hideOverlay();
    }
  }

  window.__yanzhitiPanelPickerSet = setEnabled;
})();
`;

/**
 * 生成传给 `__yanzhitiPanelPickerSet` 的开关语句。注入脚本每次导航后都会
 * 重新注入，开关状态由面板侧在注入后重新同步。
 */
export function pickerSetExpression(on: boolean): string {
  return `typeof window.__yanzhitiPanelPickerSet === "function" && window.__yanzhitiPanelPickerSet(${on ? "true" : "false"});`;
}

/**
 * 把拾取结果格式化成插入会话的 Markdown 文本（会被 formatQuote 逐行加 "> "，
 * 代码块在引用块内正常渲染）。
 */
export function formatPickQuote(payload: PanelPickPayload): string {
  const lines = [
    `网页元素引用 · ${payload.url}`,
    `- 标签: \`${payload.tag}\``,
    `- 选择器: \`${payload.selector}\``,
  ];
  if (payload.text) lines.push(`- 文本: ${payload.text.replace(/\s+/g, " ").slice(0, TEXT_LIMIT)}`);
  if (payload.html) {
    lines.push("- outerHTML:");
    lines.push("```html");
    lines.push(payload.html);
    lines.push("```");
  }
  return lines.join("\n");
}

/**
 * host-message detail 里的拾取上报（可能是 JSON 字符串或对象），与
 * parsePanelPopupMessage 同一容错模式。
 */
export function parsePanelPickMessage(detail: unknown): PanelPickPayload | "cancel" | null {
  let raw: unknown = detail;
  if (typeof raw === "string") {
    try {
      raw = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  if (!raw || typeof raw !== "object") return null;
  const payload = raw as { kind?: unknown; url?: unknown; tag?: unknown; selector?: unknown; text?: unknown; html?: unknown };
  if (payload.kind === "panel-pick-cancel") return "cancel";
  if (payload.kind !== "panel-pick") return null;
  if (typeof payload.url !== "string" || typeof payload.selector !== "string") return null;
  return {
    url: payload.url,
    tag: typeof payload.tag === "string" ? payload.tag : "",
    selector: payload.selector,
    text: typeof payload.text === "string" ? payload.text : "",
    html: typeof payload.html === "string" ? payload.html : "",
  };
}
