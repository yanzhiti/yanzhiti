/**
 * 文档导出的共享契约（主进程 / webview 都能 import，禁止依赖 electrobun 与 DOM）。
 *
 * 一条统一管线：Markdown → 渲染后的 HTML 片段 → canonical HTML → HTML / PDF / DOCX。
 * 聊天消息条、会话导出、MD 编辑器三个入口都调同一个 RPC，避免三套渲染结果。
 */

export type ExportDocumentFormat = "html" | "pdf" | "docx";

/** 会话级导出保留原有 markdown / json，新增三种文档格式。 */
export type ConversationExportFormat = "markdown" | "json" | ExportDocumentFormat;

/** 消息条 / 编辑器共用的按钮顺序：用户拍板 PDF → HTML → Word。 */
export const EXPORT_DOCUMENT_FORMATS: readonly ExportDocumentFormat[] = ["pdf", "html", "docx"];

export const EXPORT_EXTENSION: Record<ExportDocumentFormat, string> = {
  html: "html",
  pdf: "pdf",
  docx: "docx",
};

/** 来源标记：只用于日志与成功提示，不影响生成逻辑。 */
export type ExportDocumentSource = "message" | "selection" | "conversation" | "editor";

export function isExportDocumentFormat(value: unknown): value is ExportDocumentFormat {
  return value === "html" || value === "pdf" || value === "docx";
}

export function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * 文件名净化：只取 basename、去掉 Windows / POSIX 非法字符、控制字符与首尾空白，
 * 截断到 60 字。空标题退回 "document"，绝不返回空串或带路径的名字。
 */
export function sanitizeExportTitle(raw: string, fallback = "document"): string {
  const base = typeof raw === "string" ? raw : "";
  const cleaned = base
    .replace(/[\r\n\t]+/g, " ")
    .replace(/[\\/:*?"<>|]/g, "_")
    .replace(/[\u0000-\u001f\u007f]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 60)
    .trim();
  return cleaned || fallback;
}

/** 带时间戳的文件名：同标题反复导出不会互相覆盖。 */
export function exportFileName(
  title: string,
  format: ExportDocumentFormat,
  now = new Date(),
): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  return `${sanitizeExportTitle(title)}-${stamp}.${EXPORT_EXTENSION[format]}`;
}

/**
 * RPC 入参：HTML 片段由 webview 侧用**与界面同一个 Markdown 渲染器**产出并清理过；
 * 主进程负责图片内联、包壳、三种格式落盘。前端不跨进程传大二进制。
 */
export type ExportDocumentParams = {
  /** 已渲染并剥离脚本 / 事件属性的 HTML 片段（不含 html/head/body）。 */
  html: string;
  /** 文档标题（文件名 + HTML <title> + PDF 页脚留用）。 */
  title: string;
  format: ExportDocumentFormat;
  /** 关联会话：给了才登记成产出物并自动打开预览。 */
  conversationId?: number;
  /** 关联消息：产物归属到这条消息下面。 */
  messageId?: number;
  source?: ExportDocumentSource;
};

/**
 * 登记出来的产出物（结构与 bun/agent-artifacts.ts 的 ArtifactItem 一致，
 * 这里在 shared 里重复一份形状，避免 shared 反向 import bun 层）。
 */
export type ExportArtifact = {
  id: number;
  conversationId: number;
  messageId: number | null;
  path: string;
  absPath: string;
  title: string;
  kind: string;
  size: number | null;
  tool: string | null;
  createdAt: number;
};

export type ExportDocumentResult = {
  ok: boolean;
  path?: string;
  artifactId?: number;
  /** 完整产物：前端直接塞进 store，不必等异步推送，也不必再查一次。 */
  artifact?: ExportArtifact;
  /** PDF 引擎不可用时降级成 HTML，前端据此提示「已改为导出 HTML」。 */
  fallback?: boolean;
  error?: string;
};

/** 会话级导出结果（扩展原返回结构，保持 ok/path/error 兼容）。 */
export type ConversationDocumentExportResult = {
  ok: boolean;
  path?: string;
  artifactId?: number;
  count?: number;
  fallback?: boolean;
  error?: string;
};
