/**
 * 纯 DOM 的导出片段清理 / 选区提取。
 *
 * 与 export-html.ts 分开：这个文件不 import React / Streamdown，
 * 可以在 happy-dom 里独立单测（脚本、事件属性、图片外壳、选区越界都要有回归测试）。
 *
 * 导出的 HTML 会脱离应用 CSP 单独打开，所以清理规则是安全边界，不是美化。
 */

const DROP_SELECTOR = [
  "script",
  "iframe",
  "object",
  "embed",
  "link",
  "meta",
  "style",
  "noscript",
  "template",
  "button",
  "input",
  "select",
  "textarea",
  "form",
  "video",
  "audio",
  "canvas",
].join(",");

function isUnsafeUrl(value: string): boolean {
  const v = value.trim().toLowerCase();
  return (
    v.startsWith("javascript:") ||
    v.startsWith("vbscript:") ||
    v.startsWith("data:text/html") ||
    v.includes("\0")
  );
}

/**
 * 把 DOM 清成「纯文档」：删交互控件、事件属性、危险 URL、Streamdown 的图片外壳。
 * 保留 KaTeX（MathML + annotation）、Shiki（inline color）、Mermaid（SVG）与所有正文结构。
 */
export function cleanFragment(source: Element): string {
  const clone = source.cloneNode(true) as HTMLElement;

  // 图片组件在界面上是「wrapper + hover 遮罩 + 下载按钮 + alt 说明」，导出只留 <img>。
  for (const wrapper of Array.from(clone.querySelectorAll('[data-streamdown="image-wrapper"]'))) {
    const img = wrapper.querySelector("img");
    if (img) {
      const pure = document.createElement("img");
      for (const attr of ["src", "alt", "width", "height"]) {
        const value = img.getAttribute(attr);
        if (value) pure.setAttribute(attr, value);
      }
      wrapper.replaceWith(pure);
    } else {
      wrapper.remove();
    }
  }
  for (const fallback of Array.from(clone.querySelectorAll('[data-streamdown="image-fallback"]'))) {
    fallback.remove();
  }

  // Streamdown 把表格 / 代码块包在带复制按钮与工具栏的卡片里。导出只保留 table / pre
  // 本身：否则会带出一排空壳 div 和一个孤立的「js」语言标签，而 Tailwind 类又已失效。
  for (const wrapper of Array.from(clone.querySelectorAll('[data-streamdown="table-wrapper"]'))) {
    const table = wrapper.querySelector("table");
    if (table) wrapper.replaceWith(table.cloneNode(true));
  }
  for (const wrapper of Array.from(clone.querySelectorAll('[data-streamdown="code-block"]'))) {
    const pre = wrapper.querySelector("pre");
    if (pre) wrapper.replaceWith(pre.cloneNode(true));
  }

  for (const node of Array.from(clone.querySelectorAll(DROP_SELECTOR))) node.remove();
  for (const svg of Array.from(clone.querySelectorAll("svg"))) {
    for (const node of Array.from(svg.querySelectorAll(DROP_SELECTOR))) node.remove();
  }

  for (const el of Array.from(clone.querySelectorAll("*"))) {
    for (const attr of Array.from(el.attributes)) {
      const name = attr.name.toLowerCase();
      if (
        name.startsWith("on") ||
        name === "srcdoc" ||
        name === "formaction" ||
        name === "srcset" ||
        name === "poster"
      ) {
        el.removeAttribute(attr.name);
        continue;
      }
      if (name === "style") {
        // Shiki 把前景色写进 CSS 变量 --sdm-c，靠 Tailwind 的 text-[var(...)] 生效；
        // 导出的文件没有 Tailwind，直接把变量值固化成 color。
        const color = /--sdm-c:\s*([^;]+)/.exec(attr.value)?.[1]?.trim();
        if (color && !/(?:^|;)\s*color\s*:/i.test(attr.value)) {
          el.setAttribute("style", `${attr.value}; color: ${color}`);
        }
        continue;
      }
      if ((name === "href" || name === "src" || name === "xlink:href") && isUnsafeUrl(attr.value)) {
        el.removeAttribute(attr.name);
        continue;
      }
      if (name === "class" && /group-hover|animate-pulse|animate-spin/.test(attr.value)) {
        // 只删这些工具类，保留 shiki / katex / mermaid 的类名。
        const kept = attr.value
          .split(/\s+/)
          .filter((c) => !/group-hover|animate-pulse|animate-spin/.test(c));
        if (kept.length > 0) el.setAttribute("class", kept.join(" "));
        else el.removeAttribute("class");
      }
    }
  }
  return clone.innerHTML;
}

/**
 * 取当前选区的 HTML 片段（保留表格 / 代码块等结构，不用 toString() 拍扁）。
 *
 * **必须校验选区两端都属于 root**，否则在别处留的选区会被误当成这条消息的内容导出。
 * root 为空时不校验归属（编辑器 / 会话导出直接给 null）。
 */
export function selectionFragment(root: Element | null): { html: string; selection: true } | null {
  const sel = window.getSelection();
  if (!sel || sel.isCollapsed || sel.rangeCount === 0) return null;
  const range = sel.getRangeAt(0);
  if (root && (!root.contains(range.startContainer) || !root.contains(range.endContainer)))
    return null;
  const holder = document.createElement("div");
  holder.appendChild(range.cloneContents());
  if (!(holder.textContent ?? "").trim()) return null;
  return { html: cleanFragment(holder), selection: true };
}

/** 轻量版：只判断「当前有没有属于 root 的选区」，供按钮标题实时切换，不克隆内容。 */
export function hasSelectionIn(root: Element | null): boolean {
  const sel = window.getSelection();
  if (!sel || sel.isCollapsed || sel.rangeCount === 0) return false;
  if (!root) return true;
  const range = sel.getRangeAt(0);
  return root.contains(range.startContainer) && root.contains(range.endContainer);
}
