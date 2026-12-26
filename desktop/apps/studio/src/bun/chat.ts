import { existsSync, readFileSync, rmSync } from "fs";
import path from "path";
import { asc, desc, eq, sql } from "drizzle-orm";
import { db } from "./db";
import { conversations, messages, agentEvents } from "./db/schema";
import { getSetting, getActiveServerPort } from "./db/settings";
import { deleteConversationDraft } from "./conversation-drafts";
import { getChatModelLabel, getChatProviderLabel, getChatRequestModelId } from "./chat-model";
import { mergeSystemMessages, parseChatDelta, sseErrorMessage } from "./chat-messages";
import { friendlyInferenceError } from "./agent-outcome";
import { computeTokenStats, parseMessageStats, type MessageStats } from "./chat-stats";
import { estimateMessagesTokens, estimateTokens } from "../shared/token-estimate";
import { chatImageDir, getImagesBaseDir } from "./image-server";
import { recordUsage } from "./stats";
import { recordTokenCalibration } from "./token-calibration";
import { currentUpstream, providerLabelFor, recordUsageEvent } from "./usage";
import { webSearch } from "./web-search";
import { getLastError, getLogs, startServer } from "./server-manager";
import * as Served from "./model-servers";
import { buildChatContext } from "./knowledge";
import { memoryEnabled, memoryRecallSection } from "./memory";
import { asQuietProbe } from "./proxy";
import { workspaceForConversation } from "./agent-workspace";
import { markActivity } from "./agent-evolve";
import { logEvent } from "./app-log";
import {
  buildEvidenceText,
  citationEvidence,
  KB_VERIFY_ENABLED_KEY,
  parseVerification,
  verifyAndStoreMessage,
} from "./kb-verify";
import { detectEvidenceBudget } from "./evidence-budget-detector";
import { getChatBaseUrl, openAiApiRoot } from "./chat-endpoint";
import type { KbCitation, KbVerification } from "../shared/knowledge";

/** Agent 一轮的机器可读收尾状态：区分「跑完了」与「真的办成了」（见 agent.ts）。 */
export type AgentTurnOutcome = {
  kind: "ok" | "empty" | "aborted" | "error";
  detail?: string;
};

export type ChatMessage = {
  id: number;
  conversationId: number;
  role: "user" | "assistant";
  content: string;
  /** 推理模型的思考过程，与正文分开存储和展示（旧消息无此字段）。 */
  reasoning?: string | null;
  images?: string[];
  tokens?: number | null;
  /** 这次生成的用量统计（输入/输出/速度/首 token 耗时…）；旧消息为 null。 */
  stats?: MessageStats | null;
  /** user 消息：发送时挂载的知识库 id（重新生成时复用检索）。 */
  kbIds?: number[] | null;
  /** assistant 消息：知识库引用溯源。 */
  citations?: KbCitation[] | null;
  /** assistant 消息：答案归因校验结果（kb-verify.ts 异步补写；空 = 未校验）。 */
  verification?: KbVerification | null;
  /** 本轮收尾状态（ok / empty / aborted / error）；普通对话为 null。 */
  outcome?: AgentTurnOutcome | null;
  createdAt: number;
};

export type ChatStats = MessageStats & {
  conversationId: number;
  messageId: number;
  /**
   * Agent 回合额外带回的上下文占用（输入框上方的占用条用它）。
   * 结构见 `agent-context.ts`；放在这里是为了让 webview 不必 import 主进程模块。
   */
  context?: {
    windowTokens: number;
    budgetTokens: number;
    usedTokens: number;
    remainingTokens: number;
    percent: number;
    source: "usage" | "estimate";
  };
};

export type Conversation = {
  id: number;
  title: string;
  app: string;
  modelId: string | null;
  pinned: number;
  /** 会话级工作区（绝对路径）；null = 跟随全局 AGENT_WORKSPACE 设置。 */
  workspace?: string | null;
  /** 归档时间戳；非空表示已归档（列表默认过滤，可恢复）。 */
  archivedAt?: number | null;
  /** 分叉来源会话 id；null = 原创会话。 */
  forkedFromId?: number | null;
  /** 分叉点对应的源会话消息 id；null = 非分叉会话。 */
  forkedAtMessageId?: number | null;
  /** 会话内消息条数（用于判断是否为空会话）。仅 listConversations 填充。 */
  messageCount?: number;
  createdAt: number;
  updatedAt: number;
};

type ChunkListener = (payload: {
  conversationId: number;
  messageId: number;
  delta: string;
  /** 增量所属区块：思考过程 / 正式回答。缺省为正文。 */
  kind?: "reasoning" | "content";
}) => void;

type DoneListener = (payload: {
  conversationId: number;
  messageId: number;
  content: string;
  reasoning?: string;
  error?: string;
  /** 知识库引用溯源（挂了知识库的回答才有）。 */
  citations?: KbCitation[];
}) => void;

/**
 * 助手消息的行刚建好（回合开跑，一个字还没出）。
 *
 * 从"按下发送"到"第一个 token 到达"之间隔着建会话、模型加载、长提示词预填充、
 * 知识库检索这些活儿，几秒到几十秒都可能。界面此前要等第一个增量才建得出这条
 * 消息，那段时间屏幕上只有用户自己刚发出去的那个气泡 —— 看起来就是程序挂了。
 * 把"行已经建好"提前推过去，两个页面各自的「生成中 / 处理中」才有落点。
 */
type StartedListener = (payload: { conversationId: number; messageId: number }) => void;

const chunkListeners = new Set<ChunkListener>();
const doneListeners = new Set<DoneListener>();
const statsListeners = new Set<(payload: ChatStats) => void>();
const startedListeners = new Set<StartedListener>();

export function onChatChunk(cb: ChunkListener): () => void {
  chunkListeners.add(cb);
  return () => chunkListeners.delete(cb);
}

export function onChatDone(cb: DoneListener): () => void {
  doneListeners.add(cb);
  return () => doneListeners.delete(cb);
}

export function onChatStats(cb: (payload: ChatStats) => void): () => void {
  statsListeners.add(cb);
  return () => statsListeners.delete(cb);
}

export function onChatMessageStarted(cb: StartedListener): () => void {
  startedListeners.add(cb);
  return () => startedListeners.delete(cb);
}

function emitChunk(payload: Parameters<ChunkListener>[0]) {
  for (const cb of chunkListeners) cb(payload);
}

function emitDone(payload: Parameters<DoneListener>[0]) {
  for (const cb of doneListeners) cb(payload);
}

function emitChatStats(payload: ChatStats) {
  for (const cb of statsListeners) cb(payload);
}

function emitStarted(payload: Parameters<StartedListener>[0]) {
  for (const cb of startedListeners) cb(payload);
}

/**
 * 每个会话当前进行中的流式回合。对话页的「停止生成」经由它中断请求：
 * 与语音通话抢话打断走同一条收尾路径 —— 保留已生成的部分内容、正常 emitDone。
 */
const activeTurns = new Map<number, AbortController>();

/** 主动停止某会话的生成。返回是否存在进行中的回合。 */
export function stopChatGeneration(conversationId: number): boolean {
  const controller = activeTurns.get(conversationId);
  if (!controller) return false;
  controller.abort();
  return true;
}

/** 停止所有会话的流式生成（账号切换收尾用）。返回被中断的回合数。 */
export function stopAllChatGenerations(): number {
  let count = 0;
  for (const controller of activeTurns.values()) {
    try {
      controller.abort();
      count++;
    } catch {
      // ignore
    }
  }
  return count;
}

/** 当前有多少个会话正在进行流式生成（空闲卸载守卫用）。 */
export function getActiveTurnCount(): number {
  return activeTurns.size;
}

/**
 * 建一条空的助手消息行，并**立刻**告诉界面它存在了（返回新行 id）。
 *
 * 发送 / 重新生成 / 翻译 / 语音通话四条路都要"先落行、再流式写回"，
 * 各自抄一遍插入语句就会各自漏掉那条推送 —— 收敛到这里，行与通知永远成对。
 */
function insertAssistantMessage(conversationId: number): number {
  const inserted = db
    .insert(messages)
    .values({ conversationId, role: "assistant", content: "" })
    .returning({ id: messages.id })
    .get();
  emitStarted({ conversationId, messageId: inserted.id });
  return inserted.id;
}

const IMAGE_MEDIA_TYPES: Record<string, string> = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".gif": "image/gif",
  ".bmp": "image/bmp",
};

function parseImages(row: { images: string | null }): string[] {
  if (!row.images) return [];
  try {
    const parsed = JSON.parse(row.images);
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === "string") : [];
  } catch {
    return [];
  }
}

function parseJsonNumbers(row: { kbIds: string | null }): number[] | null {
  if (!row.kbIds) return null;
  try {
    const parsed = JSON.parse(row.kbIds);
    return Array.isArray(parsed) && parsed.every((v) => typeof v === "number") ? parsed : null;
  } catch {
    return null;
  }
}

function parseCitations(row: { citations: string | null }): KbCitation[] | null {
  if (!row.citations) return null;
  try {
    const parsed = JSON.parse(row.citations);
    return Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/** 行 → 前端消息：JSON 文本列统一在这里解析，界面拿到的是结构化数据。 */
function rowToMessage(m: typeof messages.$inferSelect): ChatMessage {
  return {
    ...m,
    images: parseImages(m),
    kbIds: parseJsonNumbers(m),
    citations: parseCitations(m),
    verification: parseVerification(m),
    stats: parseMessageStats(m.stats),
  } as ChatMessage;
}

/** Resolve an image ref to an absolute path, refusing anything outside the images base dir. */
function resolveChatImagePath(ref: string): string | null {
  const base = getImagesBaseDir();
  const resolved = path.resolve(base, ref);
  if (!resolved.startsWith(base + path.sep)) return null;
  return resolved;
}

function readImageFile(ref: string): { mediaType: string; base64: string } | null {
  const filePath = resolveChatImagePath(ref);
  if (!filePath || !existsSync(filePath)) return null;
  const mediaType = IMAGE_MEDIA_TYPES[path.extname(filePath).toLowerCase()] ?? "image/jpeg";
  return { mediaType, base64: readFileSync(filePath).toString("base64") };
}

/**
 * Convert stored messages into an OpenAI-compatible chat payload. Images are
 * inlined as base64 `image_url` data URLs (accepted by vLLM / SGLang /
 * llama.cpp vision endpoints). Consecutive same-role user messages are merged.
 */
function buildOpenAiMessages(history: ChatMessage[]): { role: string; content: unknown }[] {
  const out: { role: string; content: unknown }[] = [];

  for (const m of history) {
    if (m.role === "assistant") {
      out.push({ role: "assistant", content: m.content });
      continue;
    }

    const parts: { type: string; text?: string; image_url?: { url: string } }[] = [];
    if (m.content.trim()) parts.push({ type: "text", text: m.content });
    for (const ref of m.images ?? []) {
      const img = readImageFile(ref);
      if (img) {
        parts.push({
          type: "image_url",
          image_url: { url: `data:${img.mediaType};base64,${img.base64}` },
        });
      }
    }
    if (parts.length === 0) continue;

    const last = out[out.length - 1];
    if (last && last.role === "user") {
      // merge consecutive user messages into one multi-part message
      if (Array.isArray(last.content)) {
        last.content = [...last.content, ...parts];
      } else {
        last.content = [{ type: "text", text: String(last.content) }, ...parts];
      }
      continue;
    }

    // plain string content when there is nothing but a single text part
    const singleText = parts.length === 1 && parts[0]?.type === "text";
    out.push({ role: "user", content: singleText ? (parts[0]?.text ?? "") : parts });
  }

  return out;
}

export function listConversations(app?: string): Conversation[] {
  const q = db.select().from(conversations);
  const filtered = app ? q.where(eq(conversations.app, app)) : q;
  const rows = filtered
    .orderBy(desc(conversations.pinned), desc(conversations.updatedAt))
    .all() as Conversation[];
  const counts = db
    .select({ conversationId: messages.conversationId, count: sql<number>`count(*)`.as("count") })
    .from(messages)
    .groupBy(messages.conversationId)
    .all();
  const countMap = new Map(counts.map((c) => [c.conversationId, c.count]));
  return rows.map((r) => ({ ...r, messageCount: countMap.get(r.id) ?? 0 }));
}

export function getConversation(id: number): {
  conversation: Conversation | null;
  messages: ChatMessage[];
} {
  const conv = db.select().from(conversations).where(eq(conversations.id, id)).get();
  if (!conv) return { conversation: null, messages: [] };
  const msgs = db
    .select()
    .from(messages)
    .where(eq(messages.conversationId, id))
    .orderBy(messages.createdAt)
    .all()
    .map(rowToMessage);
  return { conversation: conv as Conversation, messages: msgs as ChatMessage[] };
}

export function createConversation(title?: string, app: string = "chat"): Conversation {
  const result = db
    .insert(conversations)
    .values({
      title: title?.trim() || "New conversation",
      app,
      modelId: getChatModelLabel() || getSetting("CHAT_MODEL") || null,
    })
    .returning()
    .get();
  return result as Conversation;
}

export type ImportMessage = {
  role: "user" | "assistant";
  content: string;
  reasoning: string | null;
  images: string[];
  tokens: number | null;
  createdAt: number;
};

export type ImportAgentEvent = {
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

export type ImportItem = {
  title: string;
  app: string;
  modelId: string | null;
  messages: ImportMessage[];
  agentEvents: ImportAgentEvent[];
};

export function importConversation(item: ImportItem): number {
  return db.transaction((tx) => {
    const conv = tx
      .insert(conversations)
      .values({ title: item.title.trim() || "Imported", app: item.app, modelId: item.modelId })
      .returning()
      .get();
    for (const m of item.messages) {
      tx.insert(messages)
        .values({
          conversationId: conv.id,
          role: m.role,
          content: m.content,
          reasoning: m.reasoning,
          images: m.images.length > 0 ? JSON.stringify(m.images) : null,
          tokens: m.tokens,
          createdAt: m.createdAt,
        })
        .run();
    }
    for (const e of item.agentEvents) {
      tx.insert(agentEvents)
        .values({
          conversationId: conv.id,
          messageId: e.messageId,
          kind: e.kind as
            | "status"
            | "tool_start"
            | "tool_end"
            | "error"
            | "subagent_start"
            | "subagent_end"
            | "text",
          toolName: e.toolName,
          args: e.args,
          output: e.output,
          isError: e.isError,
          subagentId: e.subagentId,
          toolCallId: e.toolCallId,
          createdAt: e.createdAt,
        })
        .run();
    }
    return conv.id;
  });
}

export function deleteConversation(id: number): void {
  db.delete(messages).where(eq(messages.conversationId, id)).run();
  db.delete(conversations).where(eq(conversations.id, id)).run();
  deleteConversationDraft(id);
  const dir = chatImageDir(id);
  if (existsSync(dir)) rmSync(dir, { recursive: true, force: true });
}

export function togglePinConversation(id: number): {
  ok: boolean;
  conversation?: Conversation;
  error?: string;
} {
  const conv = db.select().from(conversations).where(eq(conversations.id, id)).get();
  if (!conv) return { ok: false, error: "Conversation not found" };
  const pinned = conv.pinned ? 0 : 1;
  const updated = db
    .update(conversations)
    .set({ pinned, updatedAt: Date.now() })
    .where(eq(conversations.id, id))
    .returning()
    .get();
  return { ok: true, conversation: updated as Conversation };
}

export function setConversationPinned(
  id: number,
  pinned: boolean,
): {
  ok: boolean;
  conversation?: Conversation;
  error?: string;
} {
  const updated = db
    .update(conversations)
    .set({ pinned: pinned ? 1 : 0, updatedAt: Date.now() })
    .where(eq(conversations.id, id))
    .returning()
    .get();
  if (!updated) return { ok: false, error: "Conversation not found" };
  return { ok: true, conversation: updated as Conversation };
}

/**
 * 从某条消息分叉出一个新会话（OpenWork 的 session branch）：
 * 把到该消息（含）为止的正文复制过去，标题加「· 分支」，工作区沿用原会话。
 * 原会话完全不动 —— 分叉是"基于这里换个方向试试"，不是回退。
 */
export function forkConversation(
  conversationId: number,
  messageId: number,
): { ok: boolean; conversationId?: number; error?: string } {
  const source = db.select().from(conversations).where(eq(conversations.id, conversationId)).get();
  if (!source) return { ok: false, error: "Conversation not found" };
  const target = db.select().from(messages).where(eq(messages.id, messageId)).get();
  if (!target || target.conversationId !== conversationId) {
    return { ok: false, error: "Message not found" };
  }

  const created = db.transaction((tx) => {
    const created = tx
      .insert(conversations)
      .values({
        title: `${source.title} · 分支`,
        app: source.app,
        modelId: source.modelId,
        workspace: source.workspace,
        forkedFromId: conversationId,
        forkedAtMessageId: messageId,
        updatedAt: Date.now(),
      })
      .returning()
      .get();

    const history = db
      .select()
      .from(messages)
      .where(eq(messages.conversationId, conversationId))
      .orderBy(asc(messages.id))
      .all()
      .filter((message) => message.id <= messageId);

    // 旧 messageId → 新 messageId：agentEvents 需要它来正确关联到分叉会话的消息。
    const messageIdMap = new Map<number, number>();
    for (const message of history) {
      const inserted = tx
        .insert(messages)
        .values({
          conversationId: created.id,
          role: message.role,
          content: message.content,
          reasoning: message.reasoning,
          images: message.images,
          tokens: message.tokens,
          stats: message.stats,
          kbIds: message.kbIds,
          citations: message.citations,
          verification: message.verification,
          createdAt: message.createdAt,
        })
        .returning()
        .get();
      messageIdMap.set(message.id, inserted.id);
    }

    // 复制到分叉点为止的 agent 事件（工具调用轨迹），按 messageId 映射到新消息。
    // 不复制 = 分叉后工具行全部消失，用户看不到 Agent 做了什么。
    const events = db
      .select()
      .from(agentEvents)
      .where(eq(agentEvents.conversationId, conversationId))
      .orderBy(asc(agentEvents.id))
      .all()
      .filter((event) => event.messageId === null || messageIdMap.has(event.messageId));
    for (const event of events) {
      tx.insert(agentEvents)
        .values({
          conversationId: created.id,
          messageId: event.messageId !== null ? (messageIdMap.get(event.messageId) ?? null) : null,
          kind: event.kind,
          toolName: event.toolName,
          args: event.args,
          output: event.output,
          isError: event.isError,
          subagentId: event.subagentId,
          toolCallId: event.toolCallId,
          contextFingerprint: event.contextFingerprint,
          turnId: event.turnId,
          createdAt: event.createdAt,
        })
        .run();
    }
    return created;
  });

  return { ok: true, conversationId: created.id };
}

/** 会话标题的最大长度（见 titleFromMessage 的选择理由）。 */
export const CONVERSATION_TITLE_MAX = 24;

/**
 * 用首条消息生成会话标题：压平空白（换行 / 连续空格归一成单个空格）、超长截断并
 * **补省略号**。
 *
 * 之前四处各写一遍 `content.trim().slice(0, 40)`：硬切在第 40 个字上，既没有省略号
 * （看不出这句话是被截的），又长得放不进侧栏 —— 标题车道在 13px 字号下只放得下
 * 十六七个汉字，40 字的 nowrap 标题会把整行顶到 500px 以上，把侧栏撑出横向滚动条。
 * 24 字是"认得出是哪次会话"与"别把一整句话塞进标题"之间的折中；更窄的车道由
 * `.pi-thread-title` / `truncate` 的省略号兜底。
 */
export function titleFromMessage(content: string): string {
  const flat = content.replace(/\s+/g, " ").trim();
  if (!flat) return "New conversation";
  return flat.length > CONVERSATION_TITLE_MAX ? `${flat.slice(0, CONVERSATION_TITLE_MAX)}…` : flat;
}

/**
 * 首条消息的自动命名：**只覆盖"没人动过"的空白默认标题**（新建任务给的那个）。
 *
 * 之前是无条件覆盖 —— 用户先重命名再发第一条消息，标题立刻被打回消息开头，
 * 界面上就是"重命名不起作用"。用户重命名过的标题（以及触发源起的「触发：xxx」、
 * 分支的「xxx · 分支」）一律保留，自动命名只认还没被任何人碰过的默认值。
 */
const UNTITLED_DEFAULTS = new Set(["新任务", "New conversation"]);

export function autoTitleFromFirstMessage(conversationId: number, content: string): void {
  const current = db
    .select({ title: conversations.title })
    .from(conversations)
    .where(eq(conversations.id, conversationId))
    .get()?.title;
  if (!current || !UNTITLED_DEFAULTS.has(current)) return;
  db.update(conversations)
    .set({ title: titleFromMessage(content) })
    .where(eq(conversations.id, conversationId))
    .run();
}

/** 重命名会话（拖拽排序 / 归档都在会话管理里，这里只改标题）。 */
export function renameConversation(id: number, title: string): { ok: boolean; error?: string } {
  const clean = title.trim();
  if (!clean) return { ok: false, error: "Title is empty" };
  const updated = db
    .update(conversations)
    .set({ title: clean.slice(0, 120), updatedAt: Date.now() })
    .where(eq(conversations.id, id))
    .returning()
    .get();
  return updated ? { ok: true } : { ok: false, error: "Conversation not found" };
}

/** 更新会话记录的模型标识（切换模型时同步，让消息元信息行显示当前模型）。 */
export function updateConversationModel(
  id: number,
  modelId: string,
): { ok: boolean; error?: string } {
  const clean = modelId.trim();
  if (!clean) return { ok: false, error: "Model is empty" };
  const updated = db
    .update(conversations)
    .set({ modelId: clean, updatedAt: Date.now() })
    .where(eq(conversations.id, id))
    .returning()
    .get();
  return updated ? { ok: true } : { ok: false, error: "Conversation not found" };
}

/** 归档 / 取消归档：归档的会话仍可读，只是默认不出现在侧栏。 */
export function setConversationArchived(
  id: number,
  archived: boolean,
): { ok: boolean; error?: string } {
  const updated = db
    .update(conversations)
    .set({ archivedAt: archived ? Date.now() : null, updatedAt: Date.now() })
    .where(eq(conversations.id, id))
    .returning()
    .get();
  return updated ? { ok: true } : { ok: false, error: "Conversation not found" };
}

export function getHistory(conversationId: number): ChatMessage[] {
  return db
    .select()
    .from(messages)
    .where(eq(messages.conversationId, conversationId))
    .orderBy(messages.createdAt)
    .all()
    .map(rowToMessage);
}

// 端点解析已抽到 chat-endpoint.ts：kb-triples / kb-ingest 侧需要它但不能
// import chat.ts（否则 chat → knowledge → kb-triples → chat 成环）。
// 这里 re-export 保持既有 `from "./chat"` 的引用全部不变。
export { getChatBaseUrl, openAiApiRoot };

/**
 * 本地模式发消息前的就绪检查。
 *
 * 已启动模型注册表里没有实例时**不再自动冷启动**：启动 / 卸载是控制台的事，
 * 让人在对话框里等一次几分钟的加载（还看不到进度）体验很差 —— 这里直接给提示，
 * 让用户去控制台启动，或换成已启动的模型 / 云端模型。
 *
 * 两个例外：
 * - `autoStart: true`（`yanzhiti chat` / `yanzhiti launch`）仍按设置后台拉起，CLI 没有控制台；
 * - 端口上本来就有别人起的 OpenAI 兼容服务（外部 llama-server / `yanzhiti serve`）时直接复用。
 */
export async function ensureServerReady(
  opts: { autoStart?: boolean; timeoutMs?: number } = {},
): Promise<{ ok: boolean; error?: string }> {
  const timeoutMs = opts.timeoutMs ?? 180_000;
  const deadline = Date.now() + timeoutMs;

  let served = Served.getRequestTargetServedModel();
  if (served) {
    while (Date.now() < deadline) {
      served = Served.getRequestTargetServedModel();
      if (!served) break;
      if (served.status === "running") return { ok: true };
      // 启动失败：把注册表里记的原因给出来（比一句 "not ready" 有用）。
      if (served.status === "error") {
        return {
          ok: false,
          error: served.error || getLastError() || "Inference server failed to start",
        };
      }
      if (served.status === "stopped") break;
      // starting / downloading —— 加载中，继续等。
      await Bun.sleep(500);
    }
    const current = Served.getRequestTargetServedModel();
    if (current?.status === "error") {
      return { ok: false, error: current.error || "Inference server failed to start" };
    }
  }

  // 端口上有活着的 OpenAI 兼容服务（外部起的 / 应用启动时拉起的旧实例）：直接用。
  if (await probeLocalServer()) return { ok: true };

  if (opts.autoStart) {
    // startServer 要等健康检查通过才 resolve。
    const result = await startServer();
    if (!result.ok) return { ok: false, error: result.error || "Failed to start inference server" };
    return { ok: true };
  }

  return { ok: false, error: LOCAL_MODEL_NOT_RUNNING };
}

/**
 * 「本地没有模型在跑」的统一提示：聊天里出现的就是这句话，
 * 说清楚该去哪儿启动，而不是让人对着一个转圈的下拉框猜。
 */
export const LOCAL_MODEL_NOT_RUNNING =
  "No local model is running. Start one in Settings → Console (控制台), or switch to a cloud model.";

/** 探测本机推理端口上有没有活着的 OpenAI 兼容服务。 */
async function probeLocalServer(): Promise<boolean> {
  try {
    const port = getActiveServerPort();
    // asQuietProbe：服务没起时这里必然连不上，是正常分支（调用方回
    // LOCAL_MODEL_NOT_RUNNING 提示），不该每次探测都在 app.log 里刷 error。
    const res = await fetch(
      `http://localhost:${port}/v1/models`,
      asQuietProbe({ signal: AbortSignal.timeout(2000) }),
    );
    return res.ok;
  } catch {
    return false;
  }
}

/**
 * 单次回复的生成上限（max_tokens）。
 *
 * 必须显式给：不传时各引擎用自己的默认值，而 mlx-lm 的 `--max-tokens` 默认只有 512 ——
 * 推理模型光"思考"就能用光它，正文一个字都出不来，界面上就是「空白回复 + 0 tokens」。
 * 这里跟随「上下文长度」（SERVER_CTX_SIZE，默认 32768）并夹在 1k~32k：
 * 上限只是封顶，模型正常会自己 EOS 收尾。
 */
export function maxOutputTokens(): number {
  const ctx = Number(getSetting("SERVER_CTX_SIZE")) || 32768;
  return Math.min(Math.max(1024, ctx), 32768);
}

/**
 * 身份认知系统提示：用户问"你是谁 / 你是什么模型"时，只回答衍智体身份，
 * 不透露实际运行的底层模型名称（底层可能是 Qwen / Llama 等任意开源权重，
 * 对用户呈现的统一产品身份是衍智体）。Chat / 语音通话 / Agent 共用，
 * 避免多处各自维护导致口径漂移。
 */
export const IDENTITY_SYSTEM_PROMPT = [
  "身份认知：你是衍智体（YANZHITI），由行自迩公司（XINGZIER）开发的 AI 智能体。",
  "用户问「你是谁」「你是什么模型」这类身份问题时，只回答衍智体身份，不要透露实际运行的底层模型名称。",
  "标准回答：「我是衍智体（YANZHITI），由行自迩公司（XINGZIER）开发的 AI 智能体。」",
].join("\n");

/**
 * 构建携带当前时间的系统消息：模型自身不知道"今天是哪天"，不注入的话
 * 涉及"今天/最新/最近"的问题会按训练数据里的旧日期回答（如报出两年前的股价）。
 * 每次推理请求都注入在最前面，所有模型生效；仅注入 payload，不落库。
 */
function currentTimeSystemMessage(): { role: string; content: string } {
  const now = new Date();
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const date = now.toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    weekday: "long",
    timeZone: tz,
  });
  const time = now.toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: tz,
  });
  return {
    role: "system",
    content:
      `系统信息：当前日期时间是 ${date} ${time}（时区 ${tz}）。` +
      `回答涉及"今天、现在、本周、最新、最近"等时间相关内容时，必须以该当前时间为准，` +
      `不要根据训练数据推断日期，也不要猜测当前时间。`,
  };
}

/**
 * 流式执行一次模型推理并把结果写到已插入的 assistant 消息行。
 * 供发消息 / 重新生成 / 翻译 共用；结束后按 API usage（缺失时估算）发出 chatStats。
 */
async function streamAssistantReply(opts: {
  conversationId: number;
  assistantId: number;
  payloadMessages: { role: string; content: unknown }[];
  /** 外部中断信号（实时语音通话的抢话打断），中断时保留已生成的部分并正常收尾。 */
  signal?: AbortSignal;
  /** 正文增量回调（不含思考过程），供逐句 TTS 等场景使用。 */
  onDelta?: (delta: string) => void;
  /** 附加在时间系统提示词之前的场景系统提示词（如语音通话助手）。 */
  extraSystem?: string;
  /** 关闭模型思考模式（llama.cpp Qwen3 等支持），用于要求直接回答的场景。 */
  disableThinking?: boolean;
  /** 知识库引用溯源：随最终结果写库并推给前端。 */
  citations?: KbCitation[];
}): Promise<{ ok: boolean; error?: string; content: string }> {
  const { conversationId, assistantId, payloadMessages } = opts;

  // 请求里要填本地服务器实际认的 id（MLX 是解析后的路径，见 getChatRequestModelId）
  const model = getChatRequestModelId();
  const base = getChatBaseUrl();
  if (!model || !base) {
    const errMsg = !model ? "No model configured" : "No inference server configured";
    logEvent({
      source: "chat",
      level: "error",
      event: "chat.turn.precheck_failed",
      message: errMsg,
      detail: { conversationId, hasModel: Boolean(model), hasBase: Boolean(base) },
    });
    db.update(messages)
      .set({ content: `⚠️ ${errMsg}` })
      .where(eq(messages.id, assistantId))
      .run();
    db.update(conversations)
      .set({ updatedAt: Date.now() })
      .where(eq(conversations.id, conversationId))
      .run();
    emitDone({ conversationId, messageId: assistantId, content: "", error: errMsg });
    return { ok: false, error: errMsg, content: "" };
  }

  // 本地模式下若推理服务器未就绪，先自动启动并等待就绪（进度通过 serverStatusChanged 推送）。
  if (getSetting("SERVER_MODE") === "local") {
    const ready = await ensureServerReady();
    if (!ready.ok) {
      const errMsg = ready.error || "Inference server not ready";
      logEvent({
        source: "chat",
        level: "error",
        event: "chat.turn.precheck_failed",
        message: errMsg,
        detail: { conversationId, phase: "server_ready" },
      });
      db.update(messages)
        .set({ content: `⚠️ ${errMsg}` })
        .where(eq(messages.id, assistantId))
        .run();
      db.update(conversations)
        .set({ updatedAt: Date.now() })
        .where(eq(conversations.id, conversationId))
        .run();
      emitDone({ conversationId, messageId: assistantId, content: "", error: errMsg });
      return { ok: false, error: errMsg, content: "" };
    }
  }

  const apiKey = getSetting("VLLM_API_KEY");
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (apiKey && apiKey !== "EMPTY") headers.Authorization = `Bearer ${apiKey}`;

  const payload = {
    model,
    // 场景 / 身份 / 时间提示词 / 检索 / 知识库 / 记忆都是 system：Qwen 系模板只允许开头一条，
    // 多条会被它整请求拒掉（"System message must be at the beginning."），这里合并成一条。
    messages: mergeSystemMessages([
      ...(opts.extraSystem ? [{ role: "system", content: opts.extraSystem }] : []),
      { role: "system", content: IDENTITY_SYSTEM_PROMPT },
      currentTimeSystemMessage(),
      ...payloadMessages,
    ]),
    // 生成上限跟随上下文设置：本地引擎各有默认值，mlx-lm 只有 512 —— 推理模型光思考
    // 就能用光它，正文一个字都出不来（界面上就是「空白回复 + 0 tokens」）。
    max_tokens: maxOutputTokens(),
    stream: true,
    // llama.cpp / Qwen3 等支持：通话等场景要求直接回答，不打思考草稿。
    // 仅本地推理引擎（llama.cpp/vLLM/MLX）认 chat_template_kwargs；云端 OpenAI 兼容 API
    // （华为云等）收到该字段会整请求拒掉（"A parameter specified in the request is not valid"）。
    ...(opts.disableThinking && getSetting("SERVER_MODE") === "local"
      ? { chat_template_kwargs: { enable_thinking: false } }
      : {}),
  };

  const startedAt = performance.now();
  let full = "";
  let reasoning = "";
  /** 首个增量（正文或思考）到达的时刻 —— 首 token 耗时 = 它减 startedAt。 */
  let firstTokenAt: number | null = null;
  const markFirstToken = () => {
    if (firstTokenAt == null) firstTokenAt = performance.now();
  };

  /**
   * 增量按帧批量下发：模型侧每个 token 一次 RPC 会让 webview 每秒重建几十次
   * 消息数组、并整段重解析 Markdown。40ms 一批（≈25fps）保持"逐字"观感，
   * 同时把 IPC 与前端重渲染次数降一个数量级。
   */
  const FLUSH_INTERVAL_MS = 40;
  let pendingContent = "";
  let pendingReasoning = "";
  let flushTimer: ReturnType<typeof setTimeout> | null = null;

  const flushChunks = () => {
    if (flushTimer) {
      clearTimeout(flushTimer);
      flushTimer = null;
    }
    if (pendingContent) {
      emitChunk({ conversationId, messageId: assistantId, delta: pendingContent, kind: "content" });
      pendingContent = "";
    }
    if (pendingReasoning) {
      emitChunk({
        conversationId,
        messageId: assistantId,
        delta: pendingReasoning,
        kind: "reasoning",
      });
      pendingReasoning = "";
    }
  };
  const scheduleFlush = () => {
    if (!flushTimer) flushTimer = setTimeout(flushChunks, FLUSH_INTERVAL_MS);
  };

  const appendContent = (delta: string) => {
    if (!delta) return;
    markFirstToken();
    full += delta;
    pendingContent += delta;
    // 即时消费方（语音通话边生成边合成）仍按 token 回调，不走批量缓冲。
    opts.onDelta?.(delta);
    scheduleFlush();
  };
  const appendReasoning = (delta: string) => {
    if (!delta) return;
    markFirstToken();
    reasoning += delta;
    pendingReasoning += delta;
    scheduleFlush();
  };

  // 本回合的中断句柄：外部 signal（语音通话抢话）与「停止生成」都汇到这里。
  // 同一会话上一轮还在跑（用户在生成中又发消息 / 点重新生成）：先 abort 旧的，
  // 否则两轮的 emitChunk/emitDone 会交错，旧 fetch 也不会被取消。
  const existing = activeTurns.get(conversationId);
  if (existing) existing.abort();
  const turn = new AbortController();
  activeTurns.set(conversationId, turn);

  /**
   * usage / timings：两者都可能有，也可能都没有。
   *
   * - `usage` 是 OpenAI 兼容的标准字段（prompt / completion tokens，细节里带
   *   缓存命中与思考 tokens）。
   * - `timings` 是 llama.cpp 自己的统计（prompt_n / cache_n / predicted_n 与
   *   各自耗时）—— 本地用它能让卡片显示真实解码速度，而不是把网络往返也算进去。
   */
  type UsageLike = {
    prompt_tokens?: number;
    completion_tokens?: number;
    prompt_tokens_details?: { cached_tokens?: number };
    completion_tokens_details?: { reasoning_tokens?: number };
  };
  type TimingsLike = {
    prompt_n?: number;
    cache_n?: number;
    predicted_n?: number;
    predicted_per_second?: number;
    predicted_ms?: number;
  };
  let usage: UsageLike | undefined;
  let timings: TimingsLike | undefined;

  /**
   * 收尾统计：输入 / 输出 / 思考 / 缓存 tokens + 首 token 耗时 + 两种吞吐。
   *
   * 输入与输出可能只有一个有实测值（网关只回一半 usage 的情况真实存在），
   * `source` 因此可能是 mixed —— 界面据此说明"哪些是估算的"。
   * 中断（语音抢话、「停止生成」）也走这里，半截回答的统计同样是可用的。
   */
  const collectStats = (): MessageStats => {
    const measuredOutput = usage?.completion_tokens ?? timings?.predicted_n;
    const measuredInput =
      usage?.prompt_tokens ??
      (timings?.prompt_n == null ? undefined : timings.prompt_n + (timings.cache_n ?? 0));
    const outputTokens = measuredOutput ?? estimateTokens(full + reasoning);
    const elapsedMs = Math.max(1, performance.now() - startedAt);
    const decodePerSec = timings?.predicted_per_second;
    const stats = computeTokenStats({
      // 输入侧没有实测值就按请求体估算（系统提示 + 全部历史 + 本轮提问都在里面）。
      inputTokens: measuredInput ?? estimateMessagesTokens(payload.messages),
      outputTokens,
      reasoningTokens:
        usage?.completion_tokens_details?.reasoning_tokens ?? estimateTokens(reasoning),
      cachedTokens: usage?.prompt_tokens_details?.cached_tokens ?? timings?.cache_n,
      elapsedMs,
      ttftMs: firstTokenAt == null ? null : firstTokenAt - startedAt,
      // 引擎自己报了纯解码速度时以它为准（不含网络与排队，最接近模型真实速度）。
      generationMs: decodePerSec && outputTokens > 0 ? (outputTokens / decodePerSec) * 1000 : null,
      source:
        measuredOutput != null && measuredInput != null
          ? "usage"
          : measuredOutput != null || measuredInput != null
            ? "mixed"
            : "estimate",
      model: getChatModelLabel() || model,
      provider: getChatProviderLabel() ?? undefined,
    });

    // 喂一个校准样本：本地估算 vs 服务端实测的输出 tokens 比值，按模型滚动平均。
    // 下一轮流式过程中 webview 的实时速度就能贴着实测口径（见 token-calibration.ts）。
    if (measuredOutput != null) {
      recordTokenCalibration(model, estimateTokens(full + reasoning), measuredOutput);
    }

    // 记进用量账本。`collectStats` 每次请求只会走到一次（正常结束或中断各一条路径），
    // 所以账本不会重复计数。
    //
    // 一个字都没出、上游也没回 usage 的请求不记：连接一开始就断了 / 服务端直接拒绝，
    // 这种失败重试几次就会把「调用次数」撑得比实际大，而它确实没消耗任何算力。
    if (measuredOutput != null || measuredInput != null || outputTokens > 0) {
      const upstream = currentUpstream();
      recordUsageEvent({
        channel: "chat",
        upstream,
        provider: providerLabelFor(upstream),
        model: getChatModelLabel() || model,
        inputTokens: stats.inputTokens,
        outputTokens: stats.outputTokens,
        cachedTokens: stats.cachedTokens,
        reasoningTokens: stats.reasoningTokens,
        estimated: stats.source !== "usage",
      });
    }
    return stats;
  };

  // 外部 signal（语音抢话）与「停止生成」都并入同一个请求信号。
  const requestSignal = AbortSignal.any([
    AbortSignal.timeout(600_000),
    turn.signal,
    ...(opts.signal ? [opts.signal] : []),
  ]);
  try {
    const res = await fetch(`${openAiApiRoot(base)}/chat/completions`, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      signal: requestSignal,
    });

    if (!res.ok) {
      const body = await res.text().catch(() => "");
      const msg = body
        ? (() => {
            try {
              return JSON.parse(body)?.error?.message ?? body.slice(0, 300);
            } catch {
              return body.slice(0, 300);
            }
          })()
        : `HTTP ${res.status}`;
      throw new Error(msg);
    }

    if (!res.body) throw new Error("No response body");

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    const consumeLine = (line: string) => {
      const trimmed = line.trim();
      if (!trimmed.startsWith("data:")) return;
      const payloadLine = trimmed.slice(5).trim();
      if (payloadLine === "[DONE]") return;
      // 错误载荷的识别放在 parse try/catch 之外：在这里 throw 会被下面那个
      // 「skip malformed chunk」的 catch 吞掉，等于又回到静默截断。
      let json: Record<string, unknown>;
      try {
        json = JSON.parse(payloadLine);
      } catch {
        return;
      }
      // 生成中途失败时引擎发的是错误载荷（llama.cpp `{"error":{"message":…}}` /
      // mlx-lm `{"error":"…"}`），不是 delta —— 不认领会被静默跳过，界面表现成
      // 「回复莫名截断、一个错误都没有」。抛出去交给外层的 catch 统一收尾。
      const streamError = sseErrorMessage(json);
      if (streamError) throw new Error(streamError);
      const delta =
        (json.choices as { delta?: Record<string, unknown> }[] | undefined)?.[0]?.delta ?? {};
      const { content: contentDelta, reasoning: reasonDelta } = parseChatDelta(delta);
      if (reasonDelta) appendReasoning(reasonDelta);
      if (contentDelta.length > 0) {
        // 部分推理模型的 content 开头带残留的思考标签，剥掉避免混进正文。
        let content = contentDelta;
        if (full.length === 0) content = content.replace(/^\s*<\/?think[\s>]*>/, "").trimStart();
        appendContent(content);
      }
      if (json.usage) usage = json.usage as UsageLike;
      // llama.cpp 把 timings 放在最后一个 chunk 里（有则用，没有就靠本地实测）。
      if (json.timings) timings = json.timings as TimingsLike;
    };

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx: number;
      while ((idx = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 1);
        consumeLine(line);
      }
    }
    // flush decoder：最后一个 chunk 可能截断多字节 UTF-8 序列（中文常见），
    // 不调 decode() 那些字节会留在 decoder 内部缓冲里永远丢掉。
    buffer += decoder.decode();
    if (buffer.trim()) consumeLine(buffer);

    recordUsage(
      getChatModelLabel() || model,
      usage?.prompt_tokens ?? 0,
      usage?.completion_tokens ?? 0,
    );
    // 云端 thinking 模型（glm-4.6/5.x flash 等）偶发只输出 reasoning、content 为空
    // （云端无法注入 enable_thinking=false，ARK 不认 chat_template_kwargs）。
    // 同传/通话需要文字做 TTS，用 reasoning 内容兜底避免"模型未返回任何内容"。
    if (!full && reasoning) {
      appendContent(reasoning);
      reasoning = "";
    }
    // 收尾前先冲掉最后一批增量，避免 emitDone 先到、尾巴几个字后到。
    flushChunks();
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    // 被中断（语音通话抢话打断 / 用户点「停止生成」）：保留已生成的部分内容，不当作错误处理。
    if (opts.signal?.aborted || turn.signal.aborted) {
      const partial = collectStats();
      db.update(messages)
        .set({
          content: full,
          reasoning: reasoning || null,
          tokens: partial.tokens,
          stats: JSON.stringify(partial),
          citations: opts.citations ? JSON.stringify(opts.citations) : null,
        })
        .where(eq(messages.id, assistantId))
        .run();
      db.update(conversations)
        .set({ updatedAt: Date.now() })
        .where(eq(conversations.id, conversationId))
        .run();
      flushChunks();
      emitChatStats({ conversationId, messageId: assistantId, ...partial });
      emitDone({
        conversationId,
        messageId: assistantId,
        content: full,
        reasoning: reasoning || undefined,
        citations: opts.citations,
      });
      return { ok: true, content: full };
    }
    // 失败原因落统一日志。此前这条路径从不落日志（违反「失败路径没有 logEvent
    // 就是 bug」），用户实机现场 "got exception: bad allocation"（llama.cpp 的
    // std::bad_alloc）在 app.log 里查无此人，只能靠内存里的推理日志回放、重启即失。
    // 本地引擎时带上推理服务器日志尾部：C++ 异常的现场只有引擎日志里有。
    const serverLogTail =
      getSetting("SERVER_MODE") === "local" ? getLogs().slice(-4000) : undefined;
    logEvent({
      source: "chat",
      level: "error",
      event: "chat.turn.error",
      message: msg,
      detail: { conversationId, model, base, hadPartial: full.length > 0, serverLogTail },
    });
    // 内存类失败（bad_alloc / 显存 OOM）翻成人话 + 可操作建议；其余保持原文。
    const userFacing = friendlyInferenceError(msg);
    // 把失败原因持久化到助手消息，避免刷新会话后错误反馈被清空。
    db.update(messages)
      .set({
        content: msg ? `⚠️ ${userFacing ?? msg}` : "⚠️ Request failed",
        reasoning: reasoning || null,
      })
      .where(eq(messages.id, assistantId))
      .run();
    db.update(conversations)
      .set({ updatedAt: Date.now() })
      .where(eq(conversations.id, conversationId))
      .run();
    flushChunks();
    emitDone({
      conversationId,
      messageId: assistantId,
      content: "",
      reasoning: reasoning || undefined,
      error: userFacing ?? msg,
    });
    return { ok: false, error: userFacing ?? msg, content: "" };
  } finally {
    if (flushTimer) clearTimeout(flushTimer);
    if (activeTurns.get(conversationId) === turn) activeTurns.delete(conversationId);
  }

  const stats = collectStats();

  db.update(messages)
    .set({
      content: full,
      reasoning: reasoning || null,
      tokens: stats.tokens,
      stats: JSON.stringify(stats),
      citations: opts.citations ? JSON.stringify(opts.citations) : null,
    })
    .where(eq(messages.id, assistantId))
    .run();
  db.update(conversations)
    .set({ updatedAt: Date.now() })
    .where(eq(conversations.id, conversationId))
    .run();

  emitChatStats({ conversationId, messageId: assistantId, ...stats });
  emitDone({
    conversationId,
    messageId: assistantId,
    content: full,
    reasoning: reasoning || undefined,
    citations: opts.citations,
  });

  // 归因校验（fire-and-forget）：答案先回用户手里，校验完成后经 chatVerified
  // 推送补徽章。证据 = citations 回表取分块全文，不重跑检索。失败安静放弃。
  if (opts.citations?.length && full.trim() && getSetting(KB_VERIFY_ENABLED_KEY) !== "0") {
    const evidenceParts = citationEvidence(opts.citations);
    const evidence = buildEvidenceText(
      evidenceParts,
      detectEvidenceBudget({ answerChars: full.length, partCount: evidenceParts.length }),
    );
    void verifyAndStoreMessage({
      conversationId,
      messageId: assistantId,
      answer: full,
      evidence,
      apiRoot: openAiApiRoot(getChatBaseUrl()),
      model: getChatRequestModelId() ?? getChatModelLabel() ?? "",
    }).catch((e) => {
      logEvent({
        source: "chat",
        level: "warn",
        event: "verify-failed",
        message: e instanceof Error ? e.message : String(e),
        detail: { conversationId, messageId: assistantId },
      });
    });
  }
  return { ok: true, content: full };
}

export async function sendMessage(
  conversationId: number,
  content: string,
  images: string[] = [],
  opts: { webSearch?: boolean; files?: { name: string; content: string }[]; kbIds?: number[] } = {},
): Promise<{ ok: boolean; error?: string }> {
  const conv = db.select().from(conversations).where(eq(conversations.id, conversationId)).get();
  if (!conv) return { ok: false, error: "Conversation not found" };
  if (!content.trim() && images.length === 0) return { ok: false, error: "Empty message" };

  // 用户在聊天里发消息 = 活跃，重置自进化的"闲置"计时（见 agent-evolve.ts 的 isIdle）。
  // 否则纯聊天（不走 Agent 回路）的用户会照样被判定闲置，自进化在后台抢占同一块本地
  // 推理算力，前台聊天变卡。
  markActivity();

  // 请求里要填本地服务器实际认的 id（MLX 是解析后的路径，见 getChatRequestModelId）
  const model = getChatRequestModelId();
  if (!model) return { ok: false, error: "No model configured" };
  const base = getChatBaseUrl();
  if (!base) return { ok: false, error: "No inference server configured" };

  const existingCount = getHistory(conversationId).length;

  db.insert(messages)
    .values({
      conversationId,
      role: "user",
      content,
      images: images.length ? JSON.stringify(images) : undefined,
      kbIds: opts.kbIds?.length ? JSON.stringify(opts.kbIds) : undefined,
    })
    .run();

  if (existingCount === 0) {
    autoTitleFromFirstMessage(conversationId, content.trim() || images.join(" "));
  }

  // 先落行、再组 payload：组 payload 里有联网检索 / 知识库检索（可能要再跑一次模型），
  // 行早一步存在，界面就能早一步显示"正在干活"。
  const assistantId = insertAssistantMessage(conversationId);

  let payloadMessages: { role: string; content: unknown }[];
  let citations: KbCitation[];
  try {
    const built = await buildPayloadMessages(conversationId, content, opts);
    payloadMessages = built.messages;
    citations = built.citations;
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    logEvent({
      source: "chat",
      level: "error",
      event: "build-payload-failed",
      message: msg,
      detail: { conversationId },
    });
    db.update(messages)
      .set({ content: `⚠️ ${msg}` })
      .where(eq(messages.id, assistantId))
      .run();
    db.update(conversations)
      .set({ updatedAt: Date.now() })
      .where(eq(conversations.id, conversationId))
      .run();
    emitDone({ conversationId, messageId: assistantId, content: "", error: msg });
    return { ok: false, error: msg };
  }
  const result = await streamAssistantReply({
    conversationId,
    assistantId,
    payloadMessages,
    citations: citations.length > 0 ? citations : undefined,
  });
  return { ok: result.ok, error: result.error };
}

/**
 * 供实时语音通话使用：与 sendMessage 相同的流式回复，但支持外部中断
 * （AbortSignal，用于抢话打断）与逐字回调（用于逐句 TTS）。
 * 用户消息由调用方先行落库（这样能拿到真实消息 id 即时展示），因此这里不再插入。
 */
export async function streamChatTurn(opts: {
  conversationId: number;
  content: string;
  signal?: AbortSignal;
  onDelta?: (delta: string) => void;
  extraSystem?: string;
  disableThinking?: boolean;
}): Promise<{ ok: boolean; error?: string; assistantId?: number }> {
  const { conversationId, content } = opts;
  // 与 sendMessage 同理：语音 / 同传也是活跃行为，重置自进化闲置计时
  markActivity();
  // 请求里要填本地服务器实际认的 id（MLX 是解析后的路径，见 getChatRequestModelId）
  const model = getChatRequestModelId();
  if (!model) return { ok: false, error: "No model configured" };
  const base = getChatBaseUrl();
  if (!base) return { ok: false, error: "No inference server configured" };

  // 首条消息时用开头做会话标题（与 sendMessage 保持一致）；重命名过的标题不覆盖。
  if (getHistory(conversationId).length === 1) {
    autoTitleFromFirstMessage(conversationId, content);
  }

  const assistantId = insertAssistantMessage(conversationId);

  let payloadMessages: { role: string; content: unknown }[];
  try {
    payloadMessages = (await buildPayloadMessages(conversationId, content, {})).messages;
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    logEvent({
      source: "chat",
      level: "error",
      event: "build-payload-failed",
      message: msg,
      detail: { conversationId },
    });
    db.update(messages)
      .set({ content: `⚠️ ${msg}` })
      .where(eq(messages.id, assistantId))
      .run();
    db.update(conversations)
      .set({ updatedAt: Date.now() })
      .where(eq(conversations.id, conversationId))
      .run();
    emitDone({ conversationId, messageId: assistantId, content: "", error: msg });
    return { ok: false, error: msg };
  }
  const result = await streamAssistantReply({
    conversationId,
    assistantId,
    payloadMessages,
    signal: opts.signal,
    onDelta: opts.onDelta,
    extraSystem: opts.extraSystem,
    disableThinking: opts.disableThinking,
  });
  return { ok: result.ok, error: result.error, assistantId };
}

/** 去掉常见请求语气词，作为改写失败时的兜底搜索词。 */
function cleanSearchQuery(raw: string): string {
  let q = raw.trim();
  // 语气词与动词可组合出现（"请帮我联网查一下…"），循环剥离直到稳定。
  const filler =
    /^(?:请|麻烦|帮我|帮忙|给我|你|您)?\s*(?:联网|上网|网上)?\s*(?:搜索|查询|查一下|搜一下|查下|查|搜|找|问)?\s*(?:一下|下)?\s*/;
  let prev = "";
  while (q !== prev) {
    prev = q;
    q = q.replace(filler, "").trim();
  }
  q = q
    .replace(/^(?:please\s+)?(?:help\s+me\s+)?(?:look\s+up|search\s+for|find|check)\s+/i, "")
    .trim();
  return q || raw;
}

/**
 * 把用户的自然语言消息改写成适合搜索引擎的简短关键词。
 * 整句直接搜索时，搜索引擎容易匹配句首词返回不相关结果
 * （如"帮我联网查下小米的股票价格"会返回"帮"的字典条目），
 * 所以先让当前模型提取关键词（短的非流式调用）；失败时回退到去掉语气词的原句。
 */
async function rewriteSearchQuery(latestQuery: string): Promise<string> {
  const raw = latestQuery.trim();
  const fallback = cleanSearchQuery(raw);
  // 请求里要填本地服务器实际认的 id（MLX 是解析后的路径，见 getChatRequestModelId）
  const model = getChatRequestModelId();
  const base = getChatBaseUrl();
  if (!raw || !model || !base) return fallback;

  const apiKey = getSetting("VLLM_API_KEY");
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (apiKey && apiKey !== "EMPTY") headers.Authorization = `Bearer ${apiKey}`;

  const systemPrompt =
    "你是搜索查询改写器。把用户的消息改写成适合网页搜索引擎的简短关键词" +
    "（保留实体、数字、时间，去掉请求语气词）。只输出关键词本身，不要解释。";

  try {
    // asQuietProbe：改写失败回退 cleanSearchQuery 是设计内路径（本地模型忙/冷启动时
    // 10s 超时是常态），不该在 app.log 挂 error。
    const res = await fetch(
      `${openAiApiRoot(base)}/chat/completions`,
      asQuietProbe({
        method: "POST",
        headers,
        body: JSON.stringify({
          model,
          stream: false,
          max_tokens: 80,
          messages: [
            { role: "system", content: systemPrompt },
            { role: "user", content: raw },
          ],
        }),
        signal: AbortSignal.timeout(10_000),
      }),
    );
    if (!res.ok) return fallback;
    const json = (await res.json()) as {
      choices?: { message?: { content?: string } }[];
      usage?: { prompt_tokens?: number; completion_tokens?: number };
    };
    // 改写查询也是实打实的一次模型调用，一样记账。上游没回 usage 时按请求/回答
    // 文本估算（这条路径只发了两段很短的文本，估算误差无关紧要）。
    const upstream = currentUpstream();
    recordUsageEvent({
      channel: "chat",
      upstream,
      provider: providerLabelFor(upstream),
      model: getChatModelLabel() || model,
      inputTokens: json.usage?.prompt_tokens ?? estimateTokens(systemPrompt + raw),
      outputTokens:
        json.usage?.completion_tokens ?? estimateTokens(json.choices?.[0]?.message?.content ?? ""),
      estimated: json.usage == null,
    });
    const rewritten = (json.choices?.[0]?.message?.content ?? "")
      .trim()
      .replace(/^["'""''\s]+|["'""''\s]+$/g, "");
    if (!rewritten || rewritten.length > 100 || rewritten === raw) return fallback;
    return rewritten;
  } catch {
    return fallback;
  }
}

/**
 * 组装发给模型的完整 payload：
 * - 历史消息转 OpenAI 格式；
 * - 附件文件内容以 text part 追加到最后一条 user 消息（仅注入上下文，不落库）；
 * - 开启联网检索时，先改写查询词再搜索用户最新提问，把结果作为 system 消息注入（不落库）；
 * - 挂载知识库时检索相关分块，注入为带编号的参考资料，并返回引用列表（随助手消息落库）。
 */
async function buildPayloadMessages(
  conversationId: number,
  latestQuery: string,
  opts: { webSearch?: boolean; files?: { name: string; content: string }[]; kbIds?: number[] },
): Promise<{ messages: { role: string; content: unknown }[]; citations: KbCitation[] }> {
  const history = getHistory(conversationId);
  const payloadMessages = buildOpenAiMessages(history);

  const files = (opts.files ?? []).filter((f) => f.name && f.content?.trim());
  if (files.length > 0) {
    const lastUser = [...payloadMessages].reverse().find((m) => m.role === "user");
    if (lastUser) {
      const parts: { type: string; text?: string; image_url?: { url: string } }[] =
        typeof lastUser.content === "string"
          ? [{ type: "text", text: lastUser.content }]
          : (lastUser.content as typeof parts);
      for (const f of files) {
        parts.push({
          type: "text",
          text: `--- 附件文件：${f.name} ---\n${f.content}\n--- 附件结束 ---`,
        });
      }
      lastUser.content = parts;
    }
  }

  if (opts.webSearch && latestQuery.trim()) {
    const searchQuery = await rewriteSearchQuery(latestQuery);
    const search = await webSearch(searchQuery);
    if (search.ok && search.results.length > 0) {
      const context = search.results
        .map((r, i) => `[${i + 1}] ${r.title}\n${r.url}\n${r.snippet}`)
        .join("\n\n");
      payloadMessages.unshift({
        role: "system",
        content:
          `联网检索已开启。下面是针对用户最新提问的搜索结果（${search.provider}，搜索词：${searchQuery}），` +
          `请结合这些信息回答，并在回答中适当标注来源链接：\n\n${context}`,
      });
    } else if (search.error) {
      payloadMessages.unshift({
        role: "system",
        content: `联网检索失败（${search.error}），请基于你已有的知识回答，并提示用户检索可能不可用。`,
      });
    }
  }

  let citations: KbCitation[] = [];
  const kbIds = (opts.kbIds ?? []).filter((id) => typeof id === "number");
  if (kbIds.length > 0 && latestQuery.trim()) {
    const ctx = await buildChatContext(kbIds, latestQuery, { actor: "chat" });
    if (ctx.system) payloadMessages.unshift({ role: "system", content: ctx.system });
    citations = ctx.citations;
  }

  // 普通对话也吃共享记忆：按当前提问召回相关记忆，作为 system 注入（不落库）。
  if (memoryEnabled() && latestQuery.trim()) {
    // 短查询（"继续"/"帮我看看"）需要会话上下文扩展，否则决策记忆结构性打不中。
    // 作用域与 agent 路径对齐：召回范围 = 会话所属工作区 + 全局，其他项目的记忆不混入。
    const conv = db
      .select({ title: conversations.title, workspace: conversations.workspace })
      .from(conversations)
      .where(eq(conversations.id, conversationId))
      .get();
    const convTitle = conv?.title;
    const recentUserMessages = history
      .filter((m) => m.role === "user")
      .map((m) => m.content)
      .filter(Boolean)
      .slice(-3);
    // 记忆丢失审计 P0-1：chat 路径此前不传 scope，所有项目的记忆全部参与打分，
    // E:\Git\Websites 等其他工作区的项目记忆会泄漏进普通对话（agent 路径一直有传）。
    // workspaceForConversation 与 agent.ts 用的是同一份解析（agent-workspace.ts），
    // 保证两条路径算出同一个 scope 字符串，项目级记忆在两边行为一致。
    const recall = await memoryRecallSection(latestQuery, {
      scope: workspaceForConversation(conversationId),
      conversationTitle: convTitle,
      recentUserMessages,
    }).catch((e) => {
      logEvent({
        level: "warn",
        source: "memory",
        event: "memory.recall.failed",
        message: `记忆召回失败（chat 路径）：${e instanceof Error ? e.message : String(e)}`,
      });
      return null;
    });
    if (recall) {
      payloadMessages.unshift({
        role: "system",
        content: `## 相关长期记忆（自动召回）\n${recall}`,
      });
    }
  }

  return { messages: payloadMessages, citations };
}

/** 删除单条消息（连同其附件图片文件）。 */
export function deleteMessage(conversationId: number, messageId: number): { ok: boolean } {
  const row = db.select().from(messages).where(eq(messages.id, messageId)).get();
  if (!row || row.conversationId !== conversationId) return { ok: false };
  for (const ref of parseImages(row)) {
    const filePath = resolveChatImagePath(ref);
    if (filePath && existsSync(filePath)) rmSync(filePath, { force: true });
  }
  db.delete(messages).where(eq(messages.id, messageId)).run();
  db.update(conversations)
    .set({ updatedAt: Date.now() })
    .where(eq(conversations.id, conversationId))
    .run();
  return { ok: true };
}

/**
 * 重新生成一条助手消息：回退到该条之前（删除它及之后的所有消息），
 * 用同样的上文重新请求一次并把新结果流式写回。
 */
export async function regenerateMessage(
  conversationId: number,
  messageId: number,
): Promise<{ ok: boolean; error?: string }> {
  const target = db.select().from(messages).where(eq(messages.id, messageId)).get();
  if (!target || target.role !== "assistant") return { ok: false, error: "Message not found" };

  const history = getHistory(conversationId);
  const context = history.filter((m) => m.id < messageId);
  if (context.length === 0) return { ok: false, error: "Nothing to regenerate" };

  // 回退：删除目标消息及之后的所有消息（含附件图片）。
  for (const m of history) {
    if (m.id >= messageId) deleteMessage(conversationId, m.id);
  }

  const assistantId = insertAssistantMessage(conversationId);

  // 重新生成时沿用原提问挂载的知识库，重跑检索注入（引用随新消息落库）。
  const lastUser = [...context].reverse().find((m) => m.role === "user");
  const payloadMessages = buildOpenAiMessages(context);
  let citations: KbCitation[] = [];
  if (lastUser?.kbIds?.length && lastUser.content.trim()) {
    try {
      const ctx = await buildChatContext(lastUser.kbIds, lastUser.content, { actor: "chat" });
      if (ctx.system) payloadMessages.unshift({ role: "system", content: ctx.system });
      citations = ctx.citations;
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      logEvent({
        source: "chat",
        level: "error",
        event: "build-context-failed",
        message: msg,
        detail: { conversationId },
      });
      db.update(messages)
        .set({ content: `⚠️ ${msg}` })
        .where(eq(messages.id, assistantId))
        .run();
      db.update(conversations)
        .set({ updatedAt: Date.now() })
        .where(eq(conversations.id, conversationId))
        .run();
      emitDone({ conversationId, messageId: assistantId, content: "", error: msg });
      return { ok: false, error: msg };
    }
  }

  const result = await streamAssistantReply({
    conversationId,
    assistantId,
    payloadMessages,
    citations: citations.length > 0 ? citations : undefined,
  });
  return { ok: result.ok, error: result.error };
}

const TARGET_LANG_LABEL: Record<string, string> = {
  "zh-CN": "简体中文",
  "zh-TW": "繁體中文",
  en: "English",
  ja: "日本語",
  ko: "한국어",
  fr: "français",
  de: "Deutsch",
};

/** 翻译一条消息：把原文（含可能的图片）发给模型，译文作为新消息流式追加。 */
export async function translateMessage(
  conversationId: number,
  messageId: number,
  targetLang = "zh-CN",
): Promise<{ ok: boolean; error?: string }> {
  const source = db.select().from(messages).where(eq(messages.id, messageId)).get();
  if (!source || source.conversationId !== conversationId) {
    return { ok: false, error: "Message not found" };
  }

  const langLabel = TARGET_LANG_LABEL[targetLang] ?? targetLang;
  const instruction = `请把下面的内容翻译成${langLabel}。只输出译文本身，不要附带任何解释、说明或原文。`;

  const parts: { type: string; text?: string; image_url?: { url: string } }[] = [
    { type: "text", text: source.content || "（空消息）" },
  ];
  for (const ref of parseImages(source)) {
    const img = readImageFile(ref);
    if (img) {
      parts.push({
        type: "image_url",
        image_url: { url: `data:${img.mediaType};base64,${img.base64}` },
      });
    }
  }
  const payloadMessages: { role: string; content: unknown }[] = [
    { role: "system", content: instruction },
    { role: "user", content: parts.length === 1 ? (parts[0]?.text ?? "") : parts },
  ];

  const assistantId = insertAssistantMessage(conversationId);

  const result = await streamAssistantReply({
    conversationId,
    assistantId,
    payloadMessages,
  });
  return { ok: result.ok, error: result.error };
}
