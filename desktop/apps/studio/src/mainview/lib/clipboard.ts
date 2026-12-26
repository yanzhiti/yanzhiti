/**
 * 主视图共享剪贴板通道：navigator → 主进程 RPC 桥双通道。
 *
 * 为什么需要这个模块：views:// 下 navigator.clipboard 可能因非安全上下文 /
 * 权限策略不可用（见 rpc/index.ts webviewClipboardWrite 的注释），任何只调
 * navigator.clipboard 且静默 catch 的复制按钮都会表现为"点了没反应"。
 * 之前消息复制（message.tsx）就是这样坏的：用户点复制没有任何反馈。
 *
 * 顺序约定（与 edit-context-menu 原实现一致）：
 * - **写**：navigator 优先（WebView2 对 clipboard-write 默认放行，不弹窗），
 *   失败 / 不存在再回落主进程桥（复用 agent-clipboard 的跨平台实现）；
 * - **读**：桥优先 —— navigator.clipboard.readText() 会触发 WebView2 的
 *   「读取剪贴板」权限弹窗，主进程桥走 clip.exe（同步、无弹窗），失败再回落
 *   navigator 兜底。
 */

import { rpcClient } from "@lib/rpc";

/** 写文本到系统剪贴板。navigator 失败 / 不存在时回落主进程桥；都失败返回 false。 */
export async function writeClipboardText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // 回落到主进程桥
  }
  try {
    const res = await rpcClient.webviewClipboardWrite({ text });
    return res.ok;
  } catch {
    return false;
  }
}

/** 读系统剪贴板文本。桥优先（避免权限弹窗），失败回落 navigator；都失败返回 null。 */
export async function readClipboardText(): Promise<string | null> {
  try {
    const res = await rpcClient.webviewClipboardRead();
    if (res.ok) return res.text ?? "";
  } catch {
    // 桥不可用（非桌面 webview / RPC 未连）→ 走浏览器 API。
  }
  try {
    if (navigator.clipboard?.readText) {
      const text = await navigator.clipboard.readText();
      if (text != null) return text;
    }
  } catch {
    // 无权限 / 非安全上下文 → 放弃。
  }
  return null;
}
