/**
 * webview 全局下载桥 —— 修「会话里图表下载不了」这一类问题的**流程级**入口。
 *
 * 根因：WebView2（views:// 源）没有下载管理器，streamdown 的下载按钮
 * （图表 SVG/PNG/MMD、代码文件、表格 CSV/MD、图片）全部走
 * `URL.createObjectURL(blob)` + `<a download>.click()` —— 在这个环境里
 * 点击后什么都不发生。同款问题此前已在翻译页 / 记忆页逐点修过（各自
 * 显式调 saveTextToDownloads），但 markdown 渲染的第三方按钮修不完。
 *
 * 这里的修法是**在源头接管**：document 捕获阶段拦截所有 `a[download]` 的
 * 点击，href 是 blob:/data: 时阻止默认行为，取回内容经 RPC
 * `saveDataToDownloads` 落到系统下载目录，并给一个自动消失的轻提示。
 * 捕获阶段 + stopPropagation 可以在 React 合成事件（挂在根节点）之前
 * 生效，streamdown 内部逻辑完全不用动。
 *
 * 只有 `a[download]` 才接管：普通链接跳转、程序化 `window.open` 不受影响。
 */

import { rpcClient } from "@lib/rpc";
import { useAgentStore } from "@stores/agent";
import { useAppStore } from "@stores/app";

/** 已装过桥就不再装（App 双分支都可能渲染，模块级幂等）。 */
let installed = false;

/** 轻提示的单例 DOM：复用同一个节点，避免每次下载都造一个。 */
let toastEl: HTMLDivElement | null = null;
let toastTimer: ReturnType<typeof setTimeout> | null = null;

/** 全局轻提示（自动消失）：下载桥自己用，会话导出等旁路操作也复用它。 */
export function showToast(text: string, ok: boolean): void {
  if (!toastEl) {
    toastEl = document.createElement("div");
    toastEl.style.cssText = [
      "position:fixed",
      "left:50%",
      "bottom:32px",
      "transform:translateX(-50%)",
      "z-index:2147483647",
      "padding:8px 14px",
      "border-radius:8px",
      "font-size:12px",
      "line-height:1.4",
      "pointer-events:none",
      "box-shadow:0 4px 16px rgba(0,0,0,.18)",
      "transition:opacity .25s ease",
      "opacity:0",
    ].join(";");
    document.body.appendChild(toastEl);
  }
  toastEl.textContent = text;
  toastEl.style.background = ok ? "rgba(22,101,52,.92)" : "rgba(153,27,27,.92)";
  toastEl.style.color = "#fff";
  toastEl.style.opacity = "1";
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    if (toastEl) toastEl.style.opacity = "0";
  }, 2600);
}

async function blobToBase64(blob: Blob): Promise<string> {
  const buf = new Uint8Array(await blob.arrayBuffer());
  let binary = "";
  const CHUNK = 0x8000;
  for (let i = 0; i < buf.length; i += CHUNK) {
    binary += String.fromCharCode(...buf.subarray(i, i + CHUNK));
  }
  return btoa(binary);
}

async function saveAnchor(target: HTMLAnchorElement): Promise<void> {
  const href = target.getAttribute("href") ?? "";
  const name = target.download || "download";
  try {
    const blob = await (await fetch(href)).blob();
    const dataBase64 = await blobToBase64(blob);
    // 只有正看着的 Agent 会话才登记产出物：主进程落盘后按会话 id 挂进右侧
    // 「产出物」面板并自动切页签。chat 等其它页面没有产出物面板，不带 id。
    const conversationId =
      useAppStore.getState().activeApp === "agent"
        ? (useAgentStore.getState().conversationId ?? undefined)
        : undefined;
    const res = await rpcClient.saveDataToDownloads({ name, dataBase64, conversationId });
    if (res.ok) {
      const file = res.path?.split(/[\\/]/).pop() ?? name;
      showToast(
        conversationId ? `已保存到下载目录，并加入产出物：${file}` : `已保存到下载目录：${file}`,
        true,
      );
    } else {
      showToast(`下载失败：${res.error ?? "未知错误"}`, false);
    }
  } catch (e) {
    showToast(`下载失败：${e instanceof Error ? e.message : String(e)}`, false);
  }
}

function onClick(event: MouseEvent): void {
  // composedPath 兼容 shadow DOM（streamdown 没用，但顺手覆盖）。
  const target = event
    .composedPath()
    .find(
      (n): n is HTMLAnchorElement => n instanceof HTMLAnchorElement && n.hasAttribute("download"),
    );
  if (!target) return;
  const href = target.getAttribute("href") ?? "";
  if (!href.startsWith("blob:") && !href.startsWith("data:")) return;
  event.preventDefault();
  event.stopPropagation();
  void saveAnchor(target);
}

export function installDownloadBridge(): void {
  if (installed || typeof document === "undefined") return;
  installed = true;
  document.addEventListener("click", onClick, { capture: true });
}
