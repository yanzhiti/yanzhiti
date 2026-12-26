/**
 * webview 侧：把 Markdown 变成一份干净的 HTML 片段，交给主进程包壳导出。
 *
 * 关键约束：**复用界面上同一个 <Markdown/> 渲染器**（Streamdown + math/code/mermaid/cjk）。
 * 这里用离屏 React root 临时渲染完整 Markdown 再取 DOM，而不是另起一套解析，
 * 所以「预览里看到什么」和「导出得到什么」一致，也不会丢被时间轴分段的那部分正文
 * （Agent 消息界面只渲染 tail = content.slice(flushedTextChars(events))）。
 *
 * DOM 清理与选区逻辑拆在 export-dom.ts（不依赖 React，可独立单测）。
 */
import { createElement } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";

import { Markdown } from "@components/markdown";
import { cleanFragment } from "./export-dom";

export { cleanFragment, selectionFragment, hasSelectionIn } from "./export-dom";

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Mermaid / Shiki 是异步渲染的：等 DOM 连续稳定，而不是固定 sleep。 */
async function waitForRender(host: HTMLElement): Promise<void> {
  const deadline = Date.now() + 4000;
  let previous = "";
  let stable = 0;
  // 至少给 effect 一次执行机会。
  await sleep(60);
  while (Date.now() < deadline) {
    const current = host.innerHTML;
    const pending = host.querySelector(
      '.animate-pulse, [data-streamdown="mermaid-loading"], [data-loading="true"]',
    );
    if (current === previous && !pending) {
      stable += 1;
      if (stable >= 3) return;
    } else {
      stable = 0;
    }
    previous = current;
    await sleep(110);
  }
}

/** 完整 Markdown → 清理后的 HTML 片段。 */
export async function renderMarkdownToFragment(markdown: string): Promise<string> {
  if (!markdown.trim()) return "";
  const host = document.createElement("div");
  // opacity:0 而不是 visibility/display:none：Mermaid 需要真实布局尺寸才能画出 SVG。
  host.style.cssText =
    "position:fixed;left:0;top:0;width:820px;min-height:1px;z-index:-1;pointer-events:none;opacity:0;";
  host.setAttribute("data-export-host", "1");
  document.body.appendChild(host);

  const root = createRoot(host);
  try {
    flushSync(() => root.render(createElement(Markdown, { content: markdown })));
    await waitForRender(host);
    return cleanFragment(host);
  } finally {
    try {
      flushSync(() => root.unmount());
    } catch {
      // 宿主已被移除时忽略。
    }
    host.remove();
  }
}
