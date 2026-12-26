// ---------------------------------------------------------------------------
// 对话导出（Markdown）
//
// 纯逻辑、无 React 依赖：把聊天消息序列化成一份 Markdown 文档，并可触发下载。
// 与 RuntimeWebUI 的渲染/搜索口径保持一致（同样的消息卡片形态），
// 但本模块自带一份精简的文本提取，便于独立单测、避免与 UI 层耦合。
// ---------------------------------------------------------------------------

import type { IAgentScopeRuntimeWebUIMessage } from "./types";

/** 文案标签（由 UI 层注入 t(...)，保证导出文档随界面语言）。 */
export interface ExportLabels {
  /** 用户角色名。 */
  user: string;
  /** 助手角色名。 */
  assistant: string;
  /** 「思考过程」小节标题。 */
  thinking: string;
  /** 「工具调用」前缀。 */
  toolCall: string;
  /** 「导出时间」前缀。 */
  exportedAt: string;
  /** 文档默认标题（无会话名时）。 */
  docTitle: string;
}

export interface ExportOptions {
  /** 文档标题（通常为会话名）。 */
  title?: string;
  labels: ExportLabels;
  /** 是否包含助手思考过程，默认 true。 */
  includeThinking?: boolean;
  /** 是否包含工具调用/结果，默认 true。 */
  includeTools?: boolean;
  /** 导出时间；缺省则不写入时间行。 */
  exportedAt?: number | Date;
  /** 时间格式化，默认本地 `YYYY-MM-DD HH:mm`。 */
  formatTime?: (d: Date) => string;
}

/** 一条可导出的消息（已归一化）。 */
export interface ExportEntry {
  role: "user" | "assistant";
  text: string;
  thinking?: string;
  tools: Array<{ name: string; body: string }>;
}

// --- 文本提取（镜像 RuntimeWebUI 的宽松口径） ------------------------------

const TEXTUAL_TYPES = new Set([
  "text",
  "reasoning",
  "thinking",
  "output_text",
  "message",
]);

function extractFromItem(p: unknown): string {
  if (p == null) return "";
  if (typeof p === "string") return p;
  if (Array.isArray(p)) return extractParts(p);
  if (typeof p !== "object") return String(p);
  const o = p as Record<string, unknown>;
  if (Array.isArray(o.content)) return extractParts(o.content);
  if (typeof o.content === "string") return o.content;
  if (Array.isArray(o.output)) return extractParts(o.output);
  if (typeof o.output === "string") return o.output;
  const type = o.type;
  if (type == null || (typeof type === "string" && TEXTUAL_TYPES.has(type))) {
    if (typeof o.text === "string") return o.text;
    if (typeof o.thinking === "string") return o.thinking;
    if (typeof o.delta === "string") return o.delta;
  }
  if (typeof o.text === "string" && o.text) return o.text;
  if (typeof o.message === "string" && o.message) return o.message;
  if (typeof o.thinking === "string" && o.thinking) return o.thinking;
  return "";
}

/** 从 `string | array | object` 形态的消息内容提取纯文本，多段用换行连接。 */
export function extractParts(parts: unknown): string {
  if (typeof parts === "string") return parts;
  if (Array.isArray(parts)) {
    return parts
      .map((p) => extractFromItem(p))
      .filter(Boolean)
      .join("\n");
  }
  return "";
}

/** 工具对象 → `{ name, body }`；body 为可读的入参/结果文本。 */
function toolFromData(d: Record<string, any>): { name: string; body: string } {
  const name = String(d.name ?? d.tool ?? d.tool_name ?? d.function?.name ?? "unknown");
  const raw = d.input ?? d.arguments ?? d.args;
  let body = "";
  if (typeof raw === "string") {
    try {
      body = JSON.stringify(JSON.parse(raw), null, 2);
    } catch {
      body = raw;
    }
  } else if (raw && typeof raw === "object") {
    body = JSON.stringify(raw, null, 2);
  }
  const out =
    d.result != null || d.output != null
      ? extractParts(d.output ?? d.result)
      : "";
  return { name, body: [body, out].filter(Boolean).join("\n") };
}

/**
 * 把运行时消息归一化为可导出条目。
 * 覆盖 UserCard / AgentScopeRuntimeRequestCard（用户）、
 * ResponseCard（助手正文 + 思考）、ToolCard / ToolCall（工具调用与结果）。
 * 无任何可导出文本的消息会被丢弃。
 */
export function collectExportEntries(
  messages: IAgentScopeRuntimeWebUIMessage[],
  options: Pick<ExportOptions, "includeThinking" | "includeTools"> = {},
): ExportEntry[] {
  const { includeThinking = true, includeTools = true } = options;
  const out: ExportEntry[] = [];
  for (const m of messages ?? []) {
    const text: string[] = [];
    const thinking: string[] = [];
    const tools: Array<{ name: string; body: string }> = [];
    for (const c of m.cards ?? []) {
      const d = c.data ?? {};
      if (c.code === "UserCard" || c.code === "AgentScopeRuntimeRequestCard") {
        const t = extractParts(d.input);
        if (t) text.push(t);
      } else if (c.code === "ResponseCard") {
        const t = extractParts(d.output);
        if (t) text.push(t);
        if (includeThinking && d.thought) thinking.push(String(d.thought));
      } else if (c.code === "ToolCard" || c.code === "ToolCall") {
        if (includeTools) tools.push(toolFromData(d));
      }
    }
    const role: ExportEntry["role"] =
      m.role === "user" ||
      (m.cards ?? []).some(
        (c) => c.code === "UserCard" || c.code === "AgentScopeRuntimeRequestCard",
      )
        ? "user"
        : "assistant";
    const entry: ExportEntry = {
      role,
      text: text.join("\n\n").trim(),
      tools,
    };
    if (thinking.length) entry.thinking = thinking.join("\n\n").trim();
    const hasContent =
      entry.text || entry.thinking || (includeTools && entry.tools.length > 0);
    if (hasContent) out.push(entry);
  }
  return out;
}

// --- Markdown 生成 ---------------------------------------------------------

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

/** 默认时间格式：本地 `YYYY-MM-DD HH:mm`。 */
export function formatTimeDefault(d: Date): string {
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(
    d.getHours(),
  )}:${pad2(d.getMinutes())}`;
}

/**
 * 为内容选择合适的代码围栏：内容里已有的反引号串越长，围栏就越长，
 * 避免内容中的 ``` 提前闭合代码块。
 */
export function fenceFor(text: string): string {
  let max = 2;
  const re = /`+/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    if (m[0].length > max) max = m[0].length;
  }
  return "`".repeat(max + 1);
}

/**
 * 生成 Markdown 文档。空内容消息被跳过；返回串以单个换行结尾。
 */
export function buildMarkdownDoc(
  messages: IAgentScopeRuntimeWebUIMessage[],
  options: ExportOptions,
): string {
  const {
    title,
    labels,
    includeThinking = true,
    includeTools = true,
    exportedAt,
    formatTime = formatTimeDefault,
  } = options;

  const entries = collectExportEntries(messages, {
    includeThinking,
    includeTools,
  });
  const blocks: string[] = [];
  blocks.push(`# ${title?.trim() || labels.docTitle}`);

  if (exportedAt != null) {
    const d = exportedAt instanceof Date ? exportedAt : new Date(exportedAt);
    if (!Number.isNaN(d.getTime())) {
      blocks.push(`> ${labels.exportedAt}：${formatTime(d)}`);
    }
  }

  for (const e of entries) {
    const icon = e.role === "user" ? "👤" : "🤖";
    const name = e.role === "user" ? labels.user : labels.assistant;
    blocks.push(`## ${icon} ${name}`);
    if (e.thinking) {
      const f = fenceFor(e.thinking);
      blocks.push(
        `<details>\n<summary>${labels.thinking}</summary>\n\n${f}\n${e.thinking}\n${f}\n\n</details>`,
      );
    }
    if (e.text) blocks.push(e.text);
    for (const tool of e.tools) {
      const body = tool.body || "";
      const f = fenceFor(body);
      blocks.push(
        `**${labels.toolCall}：${tool.name}**\n\n${f}\n${body}\n${f}`,
      );
    }
  }

  return `${blocks.join("\n\n")}\n`;
}

// --- 文件名与下载 ----------------------------------------------------------

/**
 * 生成安全的文件名（去掉路径分隔符、控制字符与 Windows 保留字符）。
 * 空白折叠为 `-`，超长截断；结果为空时回退到 `fallback`。
 */
export function sanitizeFilename(name: string, fallback = "conversation"): string {
  const cleaned = (name ?? "")
    .replace(/[\u0000-\u001f\u007f]/g, "")
    .replace(/[\\/:*?"<>|]/g, " ")
    .replace(/\s+/g, "-")
    .replace(/^[.\-]+/, "")
    .replace(/[.\-]+$/, "")
    .slice(0, 80);
  return cleaned || fallback;
}

/** 由会话名 + 时间拼出文件名（含 `.md` 后缀）。 */
export function makeExportFilename(
  sessionName: string | undefined,
  at: Date = new Date(),
  fallback = "conversation",
): string {
  const base = sanitizeFilename(sessionName || "", fallback);
  const stamp = `${at.getFullYear()}${pad2(at.getMonth() + 1)}${pad2(
    at.getDate(),
  )}-${pad2(at.getHours())}${pad2(at.getMinutes())}`;
  return `${base}-${stamp}.md`;
}

/** 触发浏览器下载；环境不支持时返回 false（不抛错，便于测试/SSR）。 */
export function downloadMarkdownFile(
  filename: string,
  content: string,
): boolean {
  if (
    typeof document === "undefined" ||
    typeof Blob === "undefined" ||
    typeof URL === "undefined" ||
    typeof URL.createObjectURL !== "function"
  ) {
    return false;
  }
  const url = URL.createObjectURL(
    new Blob([content], { type: "text/markdown;charset=utf-8" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.rel = "noopener";
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  if (typeof window !== "undefined" && typeof window.setTimeout === "function") {
    window.setTimeout(() => {
      try {
        URL.revokeObjectURL(url);
      } catch {
        /* ignore */
      }
    }, 0);
  }
  return true;
}
