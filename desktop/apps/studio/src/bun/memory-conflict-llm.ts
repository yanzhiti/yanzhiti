/**
 * 记忆冲突 LLM 判别器。
 *
 * 词表对立对（memory-evolution.ts 的 OPPOSITE_PAIRS）只能抓显式否定改写，
 * 抓不住「我用 Windows 了」vs 旧记忆「用 mac」这类同主题不同取值的更新 ——
 * 而后者恰恰是判重合并最危险的情形：词元/向量高度相似，合并时"取更长正文"
 * 会把新事实整个吞掉（失忆的真实来源之一）。
 *
 * 这里提供两个 LLM 判别入口，供 memory.ts 在两处调用：
 * - `judgeStatementConflict(existing, incoming)`：saveAgentMemory 判重命中后、
 *   合并前调用。真冲突 → 新建并取代旧记忆，而不是合并吞更新。
 * - `judgeConflictedMemory(newStatement, candidates)`：反思二道门调用。
 *   从检索出的候选旧记忆里挑出与新陈述矛盾的那条（词表门抓不到的矛盾）。
 *
 * 设计约束（与 memory-evolution 同款）：
 * - no_raise：LLM 不可用 / 输出不合法时返回"无冲突"降级结果 —— 宁可漏判
 *   （回退旧的合并行为）也绝不因判别失败阻断写入主流程；
 * - 超时走 inferenceTimeoutMs：本地模型 + AGENT_LOCAL_NO_TIMEOUT=1 时放行长推理。
 */

import { getSetting } from "./db/settings";
import { getChatBaseUrl, openAiApiRoot } from "./chat-endpoint";
import { getChatModelLabel, getChatRequestModelId } from "./chat-model";
import { inferenceTimeoutMs } from "./inference-timeout-policy";
import type { MemoryCategory } from "../shared/memory";

/** 开关（默认开；设 "0" 回到纯词表/直接合并的旧行为）。 */
export const MEMORY_CONFLICT_LLM_ENABLED_KEY = "MEMORY_CONFLICT_LLM_ENABLED";

/** 判别输出最多容忍多少 token（只回一个 JSON 对象，512 绰绰有余）。 */
const JUDGE_MAX_TOKENS = 512;

/** 判别基础超时：走 inferenceTimeoutMs 包一层，本地免超时模式下自动放行。 */
const JUDGE_BASE_TIMEOUT_MS = 20_000;

export interface ConflictedMemoryVerdict {
  conflict: boolean;
  memoryId: number | null;
  category: MemoryCategory | null;
}

const VALID_CATEGORIES: MemoryCategory[] = ["fact", "preference", "experience", "skill", "other"];

// ---------------------------------------------------------------------------
// 纯解析（可单测，不依赖网络）
// ---------------------------------------------------------------------------

/** 从 LLM 输出里抠出第一个 JSON 对象并解析；任何失败返回 null。 */
function extractJsonObject(raw: string): Record<string, unknown> | null {
  if (!raw) return null;
  const start = raw.indexOf("{");
  const end = raw.lastIndexOf("}");
  if (start < 0 || end <= start) return null;
  try {
    const parsed = JSON.parse(raw.slice(start, end + 1));
    return parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

/**
 * 解析 judgeStatementConflict 的输出。
 * 宽容约定：conflict 缺失时按 false（宁漏判不误判）。
 */
export function parseConflictFlag(raw: string): boolean {
  const obj = extractJsonObject(raw);
  if (!obj) return false;
  return obj.conflict === true;
}

/**
 * 解析 judgeConflictedMemory 的输出。
 * id 必须在候选集合里才算数（防幻觉 ID 指到无关记忆）。
 */
export function parseConflictedMemory(
  raw: string,
  candidateIds: number[],
): ConflictedMemoryVerdict {
  const none: ConflictedMemoryVerdict = { conflict: false, memoryId: null, category: null };
  const obj = extractJsonObject(raw);
  if (!obj || obj.conflict !== true) return none;
  const id = typeof obj.id === "number" ? Math.trunc(obj.id) : Number.NaN;
  if (!candidateIds.includes(id)) return none;
  const category =
    typeof obj.category === "string" && (VALID_CATEGORIES as string[]).includes(obj.category)
      ? (obj.category as MemoryCategory)
      : null;
  return { conflict: true, memoryId: id, category };
}

// ---------------------------------------------------------------------------
// LLM 调用
// ---------------------------------------------------------------------------

/** 与 agent-memory-graph 同款的端点拼装：主聊天端点 + 当前请求模型。 */
function llmEndpoint(): { apiRoot: string; model: string; apiKey: string } | null {
  const base = getChatBaseUrl();
  if (!base) return null;
  const model = getChatRequestModelId() ?? getChatModelLabel() ?? "";
  if (!model) return null;
  const apiKey = getSetting("VLLM_API_KEY");
  return { apiRoot: openAiApiRoot(base), model, apiKey };
}

async function llmComplete(system: string, user: string): Promise<string> {
  const endpoint = llmEndpoint();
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
      max_tokens: JUDGE_MAX_TOKENS,
      stream: false,
      messages: [
        { role: "system", content: system },
        { role: "user", content: user },
      ],
    }),
    signal: AbortSignal.timeout(inferenceTimeoutMs(JUDGE_BASE_TIMEOUT_MS)),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = (await res.json()) as { choices?: { message?: { content?: string } }[] };
  return data.choices?.[0]?.message?.content ?? "";
}

function conflictLlmEnabled(): boolean {
  try {
    return getSetting(MEMORY_CONFLICT_LLM_ENABLED_KEY) !== "0";
  } catch {
    return true;
  }
}

// ---------------------------------------------------------------------------
// 两个判别入口
// ---------------------------------------------------------------------------

const PAIR_SYSTEM_PROMPT = [
  "你是记忆冲突判定器。给你一条旧记忆和一条新陈述，判断新陈述是否在「同一主题」上",
  "推翻、更新或与旧记忆矛盾（例如旧的记着用 npm，新的说改用 pnpm）。",
  "以下情况都算**不冲突**：单纯补充新信息、无关话题、同义改写、细化描述。",
  "拿不准时判不冲突（宁可漏判，不能让合并误删旧事实）。",
  '只输出 JSON：{"conflict":true} 或 {"conflict":false}',
].join("\n");

/**
 * 判断 incoming 是否推翻/更新 existing（同一主题不同取值）。
 *
 * 任何失败（端点不可用 / 超时 / 输出不合法）都返回 false —— 调用方据此
 * 回退到原有的合并路径，判别失败绝不阻断写入。
 */
export async function judgeStatementConflict(existing: string, incoming: string): Promise<boolean> {
  if (!conflictLlmEnabled()) return false;
  const oldText = (existing ?? "").trim();
  const newText = (incoming ?? "").trim();
  if (!oldText || !newText) return false;
  if (oldText === newText) return false;
  const raw = await llmComplete(
    PAIR_SYSTEM_PROMPT,
    `【旧记忆】${oldText.slice(0, 400)}\n【新陈述】${newText.slice(0, 400)}`,
  );
  return parseConflictFlag(raw);
}

const CANDIDATES_SYSTEM_PROMPT = [
  "你是记忆冲突判定器。给你一条用户刚说的新陈述和几条候选旧记忆，",
  "判断新陈述是否推翻/更新了其中某一条（同一主题、不同取值或状态）。",
  "单纯补充、无关、同义改写都算不冲突；拿不到准信就判不冲突。",
  "冲突时给出那条旧记忆的 id 和新陈述应记成的类别。",
  '只输出 JSON：{"conflict":true,"id":<旧记忆id>,"category":"fact|preference|experience|skill|other"}',
  '或 {"conflict":false}',
].join("\n");

/**
 * 从候选旧记忆里挑出与新陈述矛盾的那条。
 *
 * 任何失败返回 { conflict:false }：反思二道门据此静默退出，
 * 词表门（REFLECT_TRIGGERS → detectConflict）仍是兜底。
 */
export async function judgeConflictedMemory(
  newStatement: string,
  candidates: { id: number; content: string }[],
): Promise<ConflictedMemoryVerdict> {
  const none: ConflictedMemoryVerdict = { conflict: false, memoryId: null, category: null };
  if (!conflictLlmEnabled()) return none;
  const statement = (newStatement ?? "").trim();
  const valid = candidates.filter((c) => c && Number.isInteger(c.id) && c.content?.trim());
  if (!statement || valid.length === 0) return none;
  const candidateIds = valid.map((c) => c.id);
  const lines = valid.map((c, i) => `${i + 1}. (id=${c.id}) ${c.content.slice(0, 200)}`).join("\n");
  const raw = await llmComplete(
    CANDIDATES_SYSTEM_PROMPT,
    `【新陈述】${statement.slice(0, 400)}\n【候选旧记忆】\n${lines}`,
  );
  return parseConflictedMemory(raw, candidateIds);
}
