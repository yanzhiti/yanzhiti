/**
 * mermaid 图表块的「复制为图片」增强 —— 修「复制只有一种格式」。
 *
 * 现状：streamdown 给图表块的工具栏只有一个复制按钮，行为固定为复制
 * **mermaid 源码**（纯文本一种格式）；要拿图片只能下载（下载在 WebView2
 * 里又是坏的，由 download-bridge.ts 修）。
 *
 * 做法：不碰 streamdown 内部（它没暴露图表工具栏的组件覆盖），监听 DOM
 * 变化，给每个图表块工具栏（`data-streamdown="mermaid-block-actions"`）
 * 和图表全屏工具栏补一个「复制为图片」按钮：取块内**已渲染**的 SVG →
 * canvas 转 PNG → `navigator.clipboard.write(ClipboardItem)`。
 * 剪贴板写入不可用时兜底落下载目录，保证按钮永远有产出。
 */

import { rpcClient } from "@lib/rpc";

const COPY_BTN_ATTR = "data-px-copy-image";

let installed = false;
let observer: MutationObserver | null = null;

/** 14px 图片图标，与 streamdown 工具栏按钮的视觉规格一致。 */
const ICON =
  '<svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/></svg>';
const CHECK =
  '<svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>';
const CROSS =
  '<svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18M6 6l12 12"/></svg>';

function buttonHtml(): HTMLButtonElement {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.setAttribute(COPY_BTN_ATTR, "");
  btn.title = "复制为图片";
  btn.setAttribute("aria-label", "复制为图片");
  btn.style.cssText =
    "cursor:pointer;padding:2px;color:currentColor;opacity:.75;background:none;border:none;display:inline-flex;align-items:center";
  btn.innerHTML = ICON;
  btn.addEventListener("mouseenter", () => (btn.style.opacity = "1"));
  btn.addEventListener("mouseleave", () => (btn.style.opacity = "0.75"));
  btn.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    void copyImage(btn);
  });
  return btn;
}

/** 按钮短暂变成 ✓ / ✗，让用户知道结果。 */
function feedback(btn: HTMLButtonElement, ok: boolean): void {
  const prev = btn.innerHTML;
  btn.innerHTML = ok ? CHECK : CROSS;
  btn.style.opacity = "1";
  setTimeout(() => {
    btn.innerHTML = prev;
    btn.style.opacity = "0.75";
  }, 1500);
}

/** 找到按钮所属的图表容器（普通块或全屏层），取其中已渲染的 SVG。 */
function svgOf(btn: HTMLButtonElement): SVGSVGElement | null {
  const scope =
    btn.closest('[data-streamdown="mermaid-block"]') ??
    btn.closest('[data-streamdown="mermaid-fullscreen"]');
  return scope?.querySelector("svg") ?? null;
}

async function svgToPngBlob(svg: SVGSVGElement): Promise<Blob> {
  const rect = svg.getBoundingClientRect();
  const w = Math.max(1, Math.round(rect.width || svg.clientWidth || 600));
  const h = Math.max(1, Math.round(rect.height || svg.clientHeight || 400));
  const clone = svg.cloneNode(true) as SVGSVGElement;
  // mermaid 的 svg 带 style="max-width:…" 与百分比宽，离屏渲染前钉成像素尺寸，
  // 否则 Image 解出来可能是 0×0 或被压缩。
  clone.setAttribute("width", String(w));
  clone.setAttribute("height", String(h));
  clone.style.maxWidth = "none";
  const markup = new XMLSerializer().serializeToString(clone);
  // TextEncoder → UTF-8 字节 → base64：等价于旧的
  // btoa(unescape(encodeURIComponent(...)))，但不用已废弃的 unescape。
  let binary = "";
  for (const byte of new TextEncoder().encode(markup)) {
    binary += String.fromCharCode(byte);
  }
  const src = "data:image/svg+xml;base64," + btoa(binary);
  const img = new Image();
  await new Promise<void>((resolve, reject) => {
    img.onload = () => resolve();
    img.onerror = () => reject(new Error("SVG 渲染失败"));
    img.src = src;
  });
  const scale = 2; // 2x 导出，粘贴到文档里不糊
  const canvas = document.createElement("canvas");
  canvas.width = w * scale;
  canvas.height = h * scale;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("无法创建画布");
  // 白底：图表多为透明背景，直接贴进聊天 / 文档的深色主题里会看不见。
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/png"));
  if (!blob) throw new Error("PNG 编码失败");
  return blob;
}

async function copyImage(btn: HTMLButtonElement): Promise<void> {
  const svg = svgOf(btn);
  if (!svg) {
    feedback(btn, false);
    return;
  }
  let blob: Blob;
  try {
    blob = await svgToPngBlob(svg);
  } catch {
    feedback(btn, false);
    return;
  }
  // 首选系统剪贴板（WebView2 对 clipboard-write 默认放行，不弹窗）。
  try {
    if (typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
      await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
      feedback(btn, true);
      return;
    }
  } catch {
    // 落到兜底：保存到下载目录。
  }
  // 兜底：base64 送主进程写下载目录 —— 按钮永远有产出，不静默失败。
  try {
    const buf = new Uint8Array(await blob.arrayBuffer());
    let binary = "";
    const CHUNK = 0x8000;
    for (let i = 0; i < buf.length; i += CHUNK) {
      binary += String.fromCharCode(...buf.subarray(i, i + CHUNK));
    }
    const res = await rpcClient.saveDataToDownloads({
      name: `chart-${Date.now()}.png`,
      dataBase64: btoa(binary),
    });
    feedback(btn, res.ok);
  } catch {
    feedback(btn, false);
  }
}

/** 给一个还没增强过的工具栏补按钮。 */
function enhance(container: Element): void {
  if (container.querySelector(`[${COPY_BTN_ATTR}]`)) return;
  // 插在复制（源码）按钮旁边：放到下载按钮之后、全屏按钮之前都行，
  // 直接追加到末尾最稳（不影响 streamdown 自己按钮的顺序语义）。
  container.appendChild(buttonHtml());
}

function scan(root: Element | Document = document): void {
  // 普通块：图表块工具栏。
  root.querySelectorAll?.('div[data-streamdown="mermaid-block-actions"]').forEach(enhance);
  // 全屏层：工具栏是第一个 role="presentation" 的 div（含下载/复制/关闭）。
  root.querySelectorAll?.('[data-streamdown="mermaid-fullscreen"]').forEach((fs) => {
    const bar = fs.querySelector('div[role="presentation"]');
    if (bar) enhance(bar);
  });
}

export function installMermaidCopy(): void {
  if (installed || typeof document === "undefined") return;
  installed = true;
  scan();
  observer = new MutationObserver(() => scan());
  observer.observe(document.body, { childList: true, subtree: true });
}
