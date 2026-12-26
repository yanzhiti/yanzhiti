/**
 * 会话历史搜索工具（对齐 JAZ 的 `__history__` 可编程接口）。
 *
 * JAZ 的核心洞察：**历史不应在压缩后丢弃，而应完整保留、按需检索**。
 * 当前系统的 `agent-compaction` 在窗口 60% 时裁剪中间消息，虽然 `agent_events`
 * 表保留了完整轨迹，但 Agent 没有工具去搜索它 —— 压缩后模型就"忘了"。
 *
 * 这个工具让 Agent 能在当前上下文之外搜索自己的完整会话历史：
 * - 按关键词搜索工具调用和输出
 * - 按工具名过滤（如只看 read_file 的调用）
 * - 按时间范围过滤（搜索"很久之前"的信息）
 * - 返回结构化结果，包含足够上下文让模型理解找到的内容
 *
 * 三条设计约束：
 * 1. **只读**：搜索不修改任何状态，安全用于 Plan 模式
 * 2. **截断保护**：单条结果截断到合理长度，避免一次搜索吃光上下文
 * 3. **结果数上限**：默认最多返回 20 条，防止弱模型被海量结果淹没
 */
import { and, desc, eq, gt, sql } from "drizzle-orm";

import { db } from "./db";
import { agentEvents } from "./db/schema";
import type { AgentEventRow } from "./agent";

// ---------------------------------------------------------------------------
// 参数
// ---------------------------------------------------------------------------

/** 单条结果输出的字符上限（对齐 agent-history 的 MAX_HISTORY_TOOL_RESULT_CHARS）。 */
const MAX_RESULT_CHARS = 2_000;

/** 默认返回条数上限。 */
const DEFAULT_LIMIT = 20;

/** 最大返回条数上限（防止弱模型被淹没）。 */
const MAX_LIMIT = 50;

// ---------------------------------------------------------------------------
// 搜索实现
// ---------------------------------------------------------------------------

export type HistorySearchHit = {
  id: number;
  /** 事件类型。 */
  kind: AgentEventRow["kind"];
  /** 工具名（非工具事件为 null）。 */
  toolName: string | null;
  /** 工具入参（JSON 字符串，截断）。 */
  args: string | null;
  /** 工具输出 / 状态描述（截断）。 */
  output: string | null;
  /** 是否为错误。 */
  isError: boolean;
  /** 事件时间戳。 */
  createdAt: number;
  /** 子智能体 id（主 Agent 的事件为 null）。 */
  subagentId: string | null;
};

export type HistorySearchResult = {
  hits: HistorySearchHit[];
  /** 搜索条件命中的总条数（可能多于返回的 hits）。 */
  total: number;
  /** 是否有更多结果（total > hits.length）。 */
  hasMore: boolean;
};

/**
 * 搜索会话历史事件。
 *
 * 搜索策略：
 * - 有关键词时：在 output 和 args 字段中做 LIKE 搜索（大小写不敏感）
 * - 有工具名时：精确匹配 tool_name
 * - 有 toolCallId 时：**精确取回**该次调用的完整输出（ObservationPack 句柄的
 *   读回路径——rolling drop / 压缩占位里留了编号，这里是凭编号取原文的口子）
 * - 有起始 id 时：只搜索该 id 之后的事件（用于翻页）
 * - 结果按 id 倒序（最近的在前）
 */
export function searchHistoryEvents(
  conversationId: number,
  opts: {
    query?: string;
    toolName?: string;
    toolCallId?: string;
    afterId?: number;
    kind?: AgentEventRow["kind"];
    limit?: number;
  },
): HistorySearchResult {
  const limit = Math.min(opts.limit ?? DEFAULT_LIMIT, MAX_LIMIT);

  const conditions = [eq(agentEvents.conversationId, conversationId)];

  // 关键词搜索：在 output 和 args 中搜索（SQL LIKE，大小写不敏感）
  if (opts.query?.trim()) {
    const pattern = `%${opts.query.trim()}%`;
    conditions.push(
      sql`(${agentEvents.output} LIKE ${pattern} COLLATE NOCASE OR ${agentEvents.args} LIKE ${pattern} COLLATE NOCASE)`,
    );
  }

  // 工具名精确匹配
  if (opts.toolName?.trim()) {
    conditions.push(eq(agentEvents.toolName, opts.toolName.trim()));
  }

  // toolCallId 精确取回：句柄式读回的唯一入口，命中即原文。
  if (opts.toolCallId?.trim()) {
    conditions.push(eq(agentEvents.toolCallId, opts.toolCallId.trim()));
  }

  // 事件类型过滤
  if (opts.kind) {
    conditions.push(eq(agentEvents.kind, opts.kind));
  }

  // 翻页：只搜索指定 id 之后的事件
  if (opts.afterId && opts.afterId > 0) {
    conditions.push(gt(agentEvents.id, opts.afterId));
  }

  const where = and(...conditions);

  // 先查总数
  const countRow = db
    .select({ count: sql<number>`count(*)` })
    .from(agentEvents)
    .where(where)
    .get();
  const total = countRow?.count ?? 0;

  // 再查结果（按 id 倒序，最近的在前）
  const rows = db
    .select()
    .from(agentEvents)
    .where(where)
    .orderBy(desc(agentEvents.id))
    .limit(limit)
    .all() as AgentEventRow[];

  // 凭 toolCallId 精确取回时放宽截断（这是"读回原文"的路径，2K 会让句柄形同虚设）。
  const outputCap = opts.toolCallId?.trim() ? HANDLE_RESULT_CHARS : MAX_RESULT_CHARS;

  const hits: HistorySearchHit[] = rows.map((row) => ({
    id: row.id,
    kind: row.kind,
    toolName: row.toolName,
    args: truncate(row.args, MAX_RESULT_CHARS),
    output: truncate(row.output, outputCap),
    isError: row.isError === 1,
    createdAt: row.createdAt,
    subagentId: row.subagentId,
  }));

  return {
    hits,
    total,
    hasMore: total > hits.length,
  };
}

/** 凭 toolCallId 精确取回时的输出上限（ObservationPack 的按需读回，放宽到 8K 字符）。 */
const HANDLE_RESULT_CHARS = 8_000;

/** 截断字符串到指定长度，超出时追加省略标记。 */
function truncate(value: string | null, maxChars: number): string | null {
  if (!value) return null;
  if (value.length <= maxChars) return value;
  return value.slice(0, maxChars) + `\n…（已截断，原文 ${value.length} 字符）`;
}

// ---------------------------------------------------------------------------
// 格式化输出
// ---------------------------------------------------------------------------

/** 将搜索结果格式化为 Agent 可读的文本。 */
export function formatHistorySearchResult(result: HistorySearchResult): string {
  const { hits, total, hasMore } = result;

  if (total === 0) {
    return "没有找到匹配的历史事件。";
  }

  const lines: string[] = [
    `找到 ${total} 条匹配的历史事件${hasMore ? `（已显示最近 ${hits.length} 条）` : ""}：`,
  ];

  for (const hit of hits) {
    const time = hit.createdAt ? new Date(hit.createdAt).toLocaleString("zh-CN") : "?";
    const kindLabel =
      hit.kind === "tool_start"
        ? "调用"
        : hit.kind === "tool_end"
          ? "结果"
          : hit.kind === "text"
            ? "正文"
            : hit.kind === "error"
              ? "错误"
              : hit.kind === "status"
                ? "状态"
                : hit.kind;

    lines.push("");
    lines.push(
      `--- #${hit.id} [${kindLabel}] ${hit.toolName ?? ""} ${hit.isError ? "⚠ 错误" : ""} @${time} ---`,
    );

    if (hit.args) {
      lines.push(`入参: ${hit.args}`);
    }
    if (hit.output) {
      lines.push(`输出: ${hit.output}`);
    }
  }

  if (hasMore) {
    lines.push("");
    lines.push(`还有 ${total - hits.length} 条更早的结果。用 after_id 参数继续翻页。`);
  }

  return lines.join("\n");
}
