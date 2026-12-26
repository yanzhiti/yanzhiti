/**
 * 会话巩固（离线记忆挖掘）—— 治「失忆」的写入侧缺口。
 *
 * 现状：记忆唯一的写入入口是模型在回合里**主动**调 memory_save，而系统提示还
 * 劝它"只记结论、别记流水账"——小模型十有八九不调，会话里出现的稳定事实
 * （用户的环境/偏好/拍板/教训）当场蒸发。人脑的记忆恰恰是**事后**自动巩固的
 * （海马 → 新皮层的 systems consolidation）：先照单全收，睡一觉再筛。
 *
 * 本模块补上这一步：Agent 回合跑完后（fire-and-forget，绝不阻塞收尾），把最近的
 * 对话轨迹交给 LLM 提炼候选记忆，走 saveAgentMemory 落库（判重 / 冲突检测 /
 * 审计 / provenance 全部复用既有规则）。MEMORY_REVIEW_MODE=1 时落 pending
 * 等用户确认，否则直接 active —— 想要零污染就把审查模式打开。
 *
 * 护栏：
 * - 限频：同一会话两次巩固至少间隔 CONSOLIDATION_MIN_INTERVAL_MS，
 *   且自上次巩固后要有足够多的新消息才再跑（不反复挖同一段轨迹）；
 * - 消息数下限：不足一轮完整问答对的不挖（单条"你好"挖不出稳定事实）；
 * - 候选上限：单次最多 MAX_CANDIDATES 条，宁缺毋滥；
 * - 超时走 inferenceTimeoutMs（本地模型 + 免超时模式下放行长推理）；
 * - no_raise：任何失败只 logEvent，绝不影响回合收尾。
 */

import { desc, eq } from "drizzle-orm";

import { db } from "./db";
import { messages } from "./db/schema";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { getChatBaseUrl, openAiApiRoot } from "./chat-endpoint";
import { getChatModelLabel, getChatRequestModelId } from "./chat-model";
import { inferenceTimeoutMs } from "./inference-timeout-policy";
import { memoryEnabled, saveAgentMemory, validateMemoryContent } from "./memory";
import type { MemoryCategory } from "../shared/memory";

/** 开关（默认开；设 "0" 关闭巩固）。 */
export const MEMORY_CONSOLIDATION_ENABLED_KEY = "MEMORY_CONSOLIDATION_ENABLED";

/** 同一会话两次巩固的最小间隔。 */
export const CONSOLIDATION_MIN_INTERVAL_MS = 20 * 60 * 1000;

/** 自上次巩固后，至少要有这么多条新消息才值得再挖一次。 */
export const CONSOLIDATION_MIN_NEW_MESSAGES = 4;

/** 参与提炼的轨迹最多取最近多少条消息。 */
export const CONSOLIDATION_MAX_MESSAGES = 24;

/** 轨迹拼进提示词的字符上限（超出从最旧的一端丢）。 */
export const CONSOLIDATION_MAX_CHARS = 6000;

/** 单条消息在轨迹里的截断长度。 */
const PER_MESSAGE_MAX_CHARS = 600;

/** 单次巩固最多写入多少条候选。 */
export const MAX_CANDIDATES = 5;

/** 触发巩固的最小消息构成：至少两轮完整问答。 */
const MIN_USER_MESSAGES = 2;
const MIN_ASSISTANT_MESSAGES = 2;

/** 提炼输出的最大 token 数。 */
const EXTRACT_MAX_TOKENS = 1024;

/** 提炼基础超时（轨迹比单条记忆长得多，比图谱抽取的 20-60s 放得更宽）。 */
const EXTRACT_BASE_TIMEOUT_MS = 60_000;

// ---------------------------------------------------------------------------
// 纯函数（可单测，不依赖 db / 网络）
// ---------------------------------------------------------------------------

export interface ConsolidationCandidate {
  content: string;
  category: MemoryCategory;
  confidence: number;
}

const VALID_CATEGORIES: MemoryCategory[] = ["fact", "preference", "experience", "skill", "other"];

/** 解析巩固 LLM 的输出；格式不合 / 字段缺失的条目直接丢弃。 */
export function parseConsolidationCandidates(raw: string): ConsolidationCandidate[] {
  if (!raw) return [];
  const start = raw.indexOf("{");
  const end = raw.lastIndexOf("}");
  if (start < 0 || end <= start) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw.slice(start, end + 1));
  } catch {
    return [];
  }
  const arr = (parsed as { memories?: unknown })?.memories;
  if (!Array.isArray(arr)) return [];
  const out: ConsolidationCandidate[] = [];
  for (const item of arr) {
    if (!item || typeof item !== "object") continue;
    const { content, category, confidence } = item as Record<string, unknown>;
    if (typeof content !== "string" || !content.trim()) continue;
    const cat =
      typeof category === "string" && (VALID_CATEGORIES as string[]).includes(category)
        ? (category as MemoryCategory)
        : "fact";
    const conf =
      typeof confidence === "number" && confidence >= 0 && confidence <= 1 ? confidence : 0.6;
    out.push({ content: content.trim(), category: cat, confidence: conf });
  }
  return out.slice(0, MAX_CANDIDATES);
}

export interface TranscriptRow {
  role: string;
  content: string;
}

/**
 * 把最近消息拼成轨迹：`[用户] / [助手]` 前缀、单条截断、整体从最旧一端截断。
 * 空内容 / 已停止占位（`_（已停止）_`）不进轨迹。
 */
export function buildConsolidationTranscript(
  rows: TranscriptRow[],
  maxChars = CONSOLIDATION_MAX_CHARS,
): string {
  const lines: string[] = [];
  for (const row of rows) {
    const text = (row.content ?? "").replace(/\s+/g, " ").trim();
    if (!text || text === "_（已停止）_") continue;
    const prefix = row.role === "user" ? "[用户]" : "[助手]";
    const body =
      text.length > PER_MESSAGE_MAX_CHARS ? `${text.slice(0, PER_MESSAGE_MAX_CHARS)}…` : text;
    lines.push(`${prefix} ${body}`);
  }
  // 从最旧一端丢，保住最近的对话（最近的话往往承载最新的拍板）。
  let used = 0;
  let first = 0;
  for (let i = 0; i < lines.length; i++) {
    used += lines[i]!.length + 1;
    while (used > maxChars && first <= i) {
      used -= lines[first]!.length + 1;
      first++;
    }
  }
  return lines.slice(first).join("\n");
}

// ---------------------------------------------------------------------------
// 限频状态（进程内即可：重启丢了最多把同一段轨迹多挖一次，判重兜底）
// ---------------------------------------------------------------------------

interface ConsolidationState {
  at: number;
  lastMessageId: number;
}

const stateByConversation = new Map<number, ConsolidationState>();

/** 纯判定（可单测）：是否满足「距上次足够久 + 有足够多新消息」。 */
export function shouldRunConsolidation(
  state: ConsolidationState | undefined,
  latestMessageId: number,
  newMessagesSince: number,
  now = Date.now(),
): boolean {
  if (!state) return true;
  if (now - state.at < CONSOLIDATION_MIN_INTERVAL_MS) return false;
  if (latestMessageId <= state.lastMessageId) return false;
  return newMessagesSince >= CONSOLIDATION_MIN_NEW_MESSAGES;
}

/**
 * 推进限频状态的唯一入口。
 *
 * `completed=true` 只在真正开始/完成一次巩固时用：此时才写入时间戳，启动 20 分钟间隔。
 * 护栏未通过、提炼失败时 `completed=false`：只推进消息游标，**不**写时间戳
 * （at=0 表示"还没成功巩固过"）。否则新会话第 1 轮就会把间隔顶满 20 分钟，
 * 每次护栏失败还会再推后 20 分钟，会话永远等不到巩固。
 */
export function markConsolidationState(
  conversationId: number,
  latestMessageId: number,
  completed: boolean,
  now = Date.now(),
): void {
  stateByConversation.set(conversationId, {
    at: completed ? now : 0,
    lastMessageId: latestMessageId,
  });
}

/** 测试隔离用：读取指定会话的状态。 */
export function consolidationStateForTests(conversationId: number): ConsolidationState | undefined {
  return stateByConversation.get(conversationId);
}

/** 测试隔离用：清空限频状态。 */
export function resetConsolidationStateForTests(): void {
  stateByConversation.clear();
}

// ---------------------------------------------------------------------------
// LLM 提炼
// ---------------------------------------------------------------------------

const CONSOLIDATE_SYSTEM_PROMPT = [
  "你是记忆巩固器。从对话轨迹中提炼值得写入用户长期记忆的候选（会被所有 Agent 共享）。",
  "只提炼这些：关于用户/项目/环境的稳定事实、偏好、拍板的决策、经验教训、技能要点。",
  "不要提炼：一次性任务细节、寒暄、当场已解决无需记住的临时问题、密钥/凭据。",
  "每条一句话（≤200 字）、自包含（不看原文也能懂）；标注 category(fact|preference|experience|skill|other)",
  "与 confidence(0..1，对这条记忆长期有效性的把握)。",
  "最多 5 条，宁缺毋滥；没有值得记的就返回空数组。",
  '只输出 JSON：{"memories":[{"content":"...","category":"fact","confidence":0.8}]}',
].join("\n");

function chatEndpoint(): { apiRoot: string; model: string; apiKey: string } | null {
  const base = getChatBaseUrl();
  if (!base) return null;
  const model = getChatRequestModelId() ?? getChatModelLabel() ?? "";
  if (!model) return null;
  const apiKey = getSetting("VLLM_API_KEY");
  return { apiRoot: openAiApiRoot(base), model, apiKey };
}

async function extractCandidates(
  transcript: string,
): Promise<{ raw: string; candidates: ConsolidationCandidate[] }> {
  const endpoint = chatEndpoint();
  if (!endpoint) throw new Error("chat endpoint unavailable");
  const headers: Record<string, string> = { "content-type": "application/json" };
  if (endpoint.apiKey && endpoint.apiKey !== "EMPTY")
    headers.Authorization = `Bearer ${endpoint.apiKey}`;
  const res = await fetch(`${endpoint.apiRoot}/chat/completions`, {
    method: "POST",
    headers,
    body: JSON.stringify({
      model: endpoint.model,
      temperature: 0,
      max_tokens: EXTRACT_MAX_TOKENS,
      stream: false,
      messages: [
        { role: "system", content: CONSOLIDATE_SYSTEM_PROMPT },
        { role: "user", content: transcript },
      ],
    }),
    signal: AbortSignal.timeout(inferenceTimeoutMs(EXTRACT_BASE_TIMEOUT_MS)),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = (await res.json()) as { choices?: { message?: { content?: string } }[] };
  const raw = data.choices?.[0]?.message?.content ?? "";
  return { raw, candidates: parseConsolidationCandidates(raw) };
}

// ---------------------------------------------------------------------------
// 入口
// ---------------------------------------------------------------------------

export interface ConsolidateOptions {
  conversationId: number;
  /** 当前工作区（项目作用域写入用；缺省 = 全局）。 */
  workspace?: string | null;
}

export interface ConsolidationResult {
  ran: boolean;
  extracted: number;
  saved: number;
  merged: number;
  pending: number;
  rejected: number;
}

/**
 * 会话巩固入口：限频检查 → 取轨迹 → LLM 提炼 → 逐条 saveAgentMemory。
 *
 * 调用方应 `void maybeConsolidateConversation(...).catch(() => {})` fire-and-forget。
 * 返回 null = 本次没跑（限频 / 护栏未过 / 无 LLM）。
 */
export async function maybeConsolidateConversation(
  opts: ConsolidateOptions,
): Promise<ConsolidationResult | null> {
  if (!memoryEnabled()) return null;
  try {
    if (getSetting(MEMORY_CONSOLIDATION_ENABLED_KEY) === "0") return null;
  } catch {
    // 设置读不到按开处理
  }
  if (!chatEndpoint()) return null;

  // 取最近消息（倒序取再反转成时间序）
  const recent = db
    .select({ id: messages.id, role: messages.role, content: messages.content })
    .from(messages)
    .where(eq(messages.conversationId, opts.conversationId))
    .orderBy(desc(messages.id))
    .limit(CONSOLIDATION_MAX_MESSAGES)
    .all()
    .reverse();
  if (recent.length === 0) return null;

  const latestMessageId = recent[recent.length - 1]!.id;
  const state = stateByConversation.get(opts.conversationId);
  const newMessagesSince = state
    ? recent.filter((m) => m.id > state.lastMessageId).length
    : recent.length;
  if (!shouldRunConsolidation(state, latestMessageId, newMessagesSince)) return null;

  const userCount = recent.filter((m) => m.role === "user" && m.content?.trim()).length;
  const assistantCount = recent.filter((m) => m.role === "assistant" && m.content?.trim()).length;
  if (userCount < MIN_USER_MESSAGES || assistantCount < MIN_ASSISTANT_MESSAGES) {
    // 没跑成巩固，不能推进时间戳（否则下一轮被 20 分钟限频挡住）。
    markConsolidationState(opts.conversationId, latestMessageId, false);
    return null;
  }

  const transcript = buildConsolidationTranscript(recent);
  if (!transcript.trim()) return null;

  // 占位再挖：防止提炼期间同一会话的下一轮收尾重复触发
  markConsolidationState(opts.conversationId, latestMessageId, true);

  let candidates: ConsolidationCandidate[];
  try {
    candidates = (await extractCandidates(transcript)).candidates;
  } catch (err) {
    logEvent({
      level: "warn",
      source: "memory",
      event: "memory_consolidation.extract_error",
      message: `记忆巩固：提炼失败 conv=${opts.conversationId}：${err instanceof Error ? err.message : String(err)}`,
    });
    // 瞬时 LLM 故障不该让这个会话 20 分钟内不再尝试巩固。
    markConsolidationState(opts.conversationId, latestMessageId, false);
    return null;
  }

  const result: ConsolidationResult = {
    ran: true,
    extracted: candidates.length,
    saved: 0,
    merged: 0,
    pending: 0,
    rejected: 0,
  };
  const model = getChatRequestModelId() ?? getChatModelLabel() ?? null;
  for (const candidate of candidates) {
    const valid = validateMemoryContent(candidate.content);
    if (!valid.ok) {
      result.rejected += 1;
      continue;
    }
    try {
      const outcome = await saveAgentMemory({
        content: valid.content,
        category: candidate.category,
        confidence: candidate.confidence,
        scope: opts.workspace ?? null,
        sourceRef: `consolidation:conv-${opts.conversationId}`,
        sourceConversationId: opts.conversationId,
        sourceModel: model,
      });
      if (!outcome.ok) {
        result.rejected += 1;
        continue;
      }
      if (outcome.result.action === "merged") result.merged += 1;
      else if (outcome.result.action === "pending") result.pending += 1;
      else result.saved += 1;
    } catch {
      result.rejected += 1;
    }
  }

  logEvent({
    level: "info",
    source: "memory",
    event: "memory_consolidation.ran",
    message: `记忆巩固：conv=${opts.conversationId} 提炼 ${result.extracted} 条 → 新建 ${result.saved} / 合并 ${result.merged} / 待确认 ${result.pending} / 拒绝 ${result.rejected}`,
    detail: { conversationId: opts.conversationId, ...result },
  });
  return result;
}
