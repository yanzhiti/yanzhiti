/**
 * 对话导出为 Markdown 的纯函数。不依赖数据库 / electrobun，可独立测试。
 *
 * 格式参考 LibreChat / ChatGPT 导出：YAML 风格元数据头 + 按消息角色分节，
 * 保留推理过程、token 用量、模型、知识库引用溯源等审计信息。
 */
// ChatMessage/Conversation 的类型来自主进程的 chat.ts：仅类型导入，编译后抹除，
// webview 运行时不会加载该模块（webview 导入守卫只拦值导入）。
import type { ChatMessage, Conversation } from "../bun/chat";
import type { KbCitation } from "./knowledge";
import { chatImageUrl } from "./server-info";

export type ExportableAgentEvent = {
  kind: string;
  messageId: number | null;
  toolName: string | null;
  args: string | null;
  output: string | null;
  isError: number;
  subagentId: string | null;
  toolCallId: string | null;
  createdAt: string;
};

export function toExportableAgentEvents(
  events: {
    kind: string;
    messageId: number | null;
    toolName: string | null;
    args: string | null;
    output: string | null;
    isError: number;
    subagentId: string | null;
    toolCallId: string | null;
    createdAt: number;
  }[],
): ExportableAgentEvent[] {
  return events.map((e) => ({
    kind: e.kind,
    messageId: e.messageId,
    toolName: e.toolName,
    args: e.args,
    output: e.output,
    isError: e.isError,
    subagentId: e.subagentId,
    toolCallId: e.toolCallId,
    createdAt: iso(e.createdAt),
  }));
}

function iso(ts: number): string {
  return new Date(ts).toISOString();
}

function localTime(ts: number): string {
  const d = new Date(ts);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function safeTitle(title: string): string {
  return title.replace(/[\r\n]+/g, " ").trim() || "Untitled";
}

function filenameFromTitle(title: string, id: number): string {
  const base = safeTitle(title)
    .replace(/[\\/:*?"<>|]/g, "_")
    .slice(0, 60)
    .trim();
  return `${base || "conversation"}-${id}.md`;
}

function renderCitations(citations?: KbCitation[] | null): string {
  if (!citations || citations.length === 0) return "";
  const lines = citations.map((c) => {
    const src = `${c.kbName}/${c.docName}`;
    return `- [${c.n}] ${c.snippet ?? ""} — ${src}`;
  });
  return `\n\n**引用:**\n${lines.join("\n")}`;
}

export type MarkdownRenderOptions = {
  /**
   * 图片写成 markdown 图片语法（本地回环 URL）而不是只列文件名。
   * 文档导出用：主进程的 build-document 会把这个 URL 换成 data URL 内联进文件；
   * 普通 .md 导出保持旧行为，避免改变既有导出内容。
   */
  inlineImages?: boolean;
};

function renderMessage(
  m: ChatMessage,
  modelId: string | null,
  options?: MarkdownRenderOptions,
): string {
  const roleLabel = m.role === "user" ? "## 👤 User" : "## 🤖 Assistant";
  const header = `${roleLabel} · ${localTime(m.createdAt)}`;
  const parts: string[] = [header, ""];

  if (m.reasoning && m.reasoning.trim()) {
    parts.push("> **思考过程**", ">", ...m.reasoning.split("\n").map((l) => `> ${l}`), "");
  }

  parts.push(m.content || "_(空消息)_");

  if (m.images && m.images.length > 0) {
    if (options?.inlineImages) {
      parts.push(
        "",
        ...m.images.map((ref) => `![${ref.split("/").pop() ?? "image"}](${chatImageUrl(ref)})`),
      );
    } else {
      parts.push("", `**附件图片:** ${m.images.join(", ")}`);
    }
  }

  const meta: string[] = [];
  if (modelId) meta.push(modelId);
  if (m.tokens && m.tokens > 0) meta.push(`${m.tokens} tokens`);
  if (meta.length > 0) parts.push("", `*${meta.join(" · ")}*`);

  if (m.role === "assistant") {
    const cit = renderCitations(m.citations);
    if (cit) parts.push(cit);
  }

  return parts.join("\n");
}

export function conversationToMarkdown(
  conversation: Conversation,
  messages: ChatMessage[],
  options?: MarkdownRenderOptions,
): string {
  const title = safeTitle(conversation.title);
  const meta = [
    `app: ${conversation.app}`,
    `model: ${conversation.modelId ?? "—"}`,
    `created: ${iso(conversation.createdAt)}`,
    `updated: ${iso(conversation.updatedAt)}`,
    `messages: ${messages.length}`,
  ];
  if (conversation.archivedAt) meta.push(`archived: ${iso(conversation.archivedAt)}`);

  const header = [`# ${title}`, "", `> ${meta.join(" · ")}`, "", "---", ""].join("\n");
  const body = messages
    .map((m) => renderMessage(m, conversation.modelId, options))
    .join("\n\n---\n\n");
  return body ? `${header}${body}\n` : `${header}_(无消息)_\n`;
}

export function conversationsToMarkdown(
  items: { conversation: Conversation; messages: ChatMessage[] }[],
  options?: MarkdownRenderOptions,
): string {
  const now = new Date().toISOString();
  const header = [
    "# 衡智 EDA 对话导出",
    "",
    `> Exported: ${now} · Conversations: ${items.length}`,
    "",
    "---",
    "",
  ].join("\n");
  if (items.length === 0) return `${header}_(无对话)_\n`;
  const bodies = items.map((it) => conversationToMarkdown(it.conversation, it.messages, options));
  return `${header}${bodies.join("\n---\n\n")}`;
}

export function conversationFilename(conversation: Conversation): string {
  return filenameFromTitle(conversation.title, conversation.id);
}

export function conversationFilenameJSON(conversation: Conversation): string {
  return filenameFromTitle(conversation.title, conversation.id).replace(/\.md$/, ".json");
}

export function allConversationsFilename(): string {
  const ts = new Date().toISOString().slice(0, 10);
  return `yanzhiti-conversations-${ts}.md`;
}

export function allConversationsFilenameJSON(): string {
  const ts = new Date().toISOString().slice(0, 10);
  return `yanzhiti-conversations-${ts}.json`;
}

export function conversationToJSON(
  conversation: Conversation,
  messages: ChatMessage[],
  agentEvents?: ExportableAgentEvent[],
): string {
  return JSON.stringify(
    {
      conversation: {
        id: conversation.id,
        title: conversation.title,
        app: conversation.app,
        modelId: conversation.modelId,
        pinned: conversation.pinned,
        workspace: conversation.workspace ?? null,
        archivedAt: conversation.archivedAt ?? null,
        createdAt: iso(conversation.createdAt),
        updatedAt: iso(conversation.updatedAt),
      },
      messages: messages.map((m) => ({
        id: m.id,
        role: m.role,
        content: m.content,
        reasoning: m.reasoning ?? null,
        images: m.images ?? [],
        tokens: m.tokens ?? null,
        kbIds: m.kbIds ?? null,
        citations: m.citations ?? null,
        createdAt: iso(m.createdAt),
      })),
      agentEvents: agentEvents ?? [],
    },
    null,
    2,
  );
}

export type ParsedMessage = {
  role: "user" | "assistant";
  content: string;
  reasoning: string | null;
  images: string[];
  tokens: number | null;
  createdAt: number;
};

export type ParsedAgentEvent = {
  kind: string;
  messageId: number | null;
  toolName: string | null;
  args: string | null;
  output: string | null;
  isError: number;
  subagentId: string | null;
  toolCallId: string | null;
  createdAt: number;
};

export type ParsedConversation = {
  title: string;
  app: string;
  modelId: string | null;
  messages: ParsedMessage[];
  agentEvents: ParsedAgentEvent[];
};

export type ParseResult = { ok: true; items: ParsedConversation[] } | { ok: false; error: string };

function parseIsoToTs(s: string): number {
  const ts = new Date(s).getTime();
  if (Number.isNaN(ts)) throw new Error(`Invalid date: ${s}`);
  return ts;
}

function parseAgentEvents(raw: unknown): ParsedAgentEvent[] {
  if (!Array.isArray(raw)) return [];
  const out: ParsedAgentEvent[] = [];
  for (const e of raw) {
    if (!e || typeof e.kind !== "string") continue;
    out.push({
      kind: e.kind,
      messageId: typeof e.messageId === "number" ? e.messageId : null,
      toolName: typeof e.toolName === "string" ? e.toolName : null,
      args: typeof e.args === "string" ? e.args : null,
      output: typeof e.output === "string" ? e.output : null,
      isError: typeof e.isError === "number" ? e.isError : 0,
      subagentId: typeof e.subagentId === "string" ? e.subagentId : null,
      toolCallId: typeof e.toolCallId === "string" ? e.toolCallId : null,
      createdAt: typeof e.createdAt === "string" ? parseIsoToTs(e.createdAt) : Date.now(),
    });
  }
  return out;
}

export function parseConversationsJSON(text: string): ParseResult {
  try {
    const data = JSON.parse(text);
    const items: ParsedConversation[] = [];

    const convs = Array.isArray(data?.conversations) ? data.conversations : [data];
    for (const item of convs) {
      const c = item?.conversation;
      if (!c || typeof c.title !== "string" || typeof c.app !== "string") {
        return { ok: false, error: "Invalid conversation structure" };
      }
      const msgs: ParsedMessage[] = [];
      const rawMsgs = Array.isArray(item?.messages) ? item.messages : [];
      for (const m of rawMsgs) {
        if (m.role !== "user" && m.role !== "assistant") {
          return { ok: false, error: `Invalid message role: ${m.role}` };
        }
        msgs.push({
          role: m.role,
          content: typeof m.content === "string" ? m.content : "",
          reasoning: typeof m.reasoning === "string" ? m.reasoning : null,
          images: Array.isArray(m.images)
            ? m.images.filter((v: unknown) => typeof v === "string")
            : [],
          tokens: typeof m.tokens === "number" ? m.tokens : null,
          createdAt: typeof m.createdAt === "string" ? parseIsoToTs(m.createdAt) : Date.now(),
        });
      }
      items.push({
        title: c.title,
        app: c.app,
        modelId: typeof c.modelId === "string" ? c.modelId : null,
        messages: msgs,
        agentEvents: parseAgentEvents(item?.agentEvents),
      });
    }
    return { ok: true, items };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

export function conversationsToJSON(
  items: {
    conversation: Conversation;
    messages: ChatMessage[];
    agentEvents?: ExportableAgentEvent[];
  }[],
): string {
  return JSON.stringify(
    {
      exportedAt: new Date().toISOString(),
      count: items.length,
      conversations: items.map((it) => ({
        conversation: {
          id: it.conversation.id,
          title: it.conversation.title,
          app: it.conversation.app,
          modelId: it.conversation.modelId,
          pinned: it.conversation.pinned,
          workspace: it.conversation.workspace ?? null,
          archivedAt: it.conversation.archivedAt ?? null,
          createdAt: iso(it.conversation.createdAt),
          updatedAt: iso(it.conversation.updatedAt),
        },
        messages: it.messages.map((m) => ({
          id: m.id,
          role: m.role,
          content: m.content,
          reasoning: m.reasoning ?? null,
          images: m.images ?? [],
          tokens: m.tokens ?? null,
          kbIds: m.kbIds ?? null,
          citations: m.citations ?? null,
          createdAt: iso(m.createdAt),
        })),
        agentEvents: it.agentEvents ?? [],
      })),
    },
    null,
    2,
  );
}
