/**
 * 反馈闭环 / 数据飞轮（对齐 YANZHITI07 的 `feedback.py`）。
 *
 * 为什么需要：自愈（self_heal）和技能提炼（skill_extract）都**只能吃负样本与
 * 成功样本**，而"哪些算负样本"这件事必须有个统一口径。没有这一层，失败信息散在
 * 日志里、用户满意度根本没采集，自进化就成了无源之水。
 *
 * 三种来源（对应 `agent_feedback.kind`）：
 * - `tool`：工具调用成败 —— 失败即负样本，喂给自愈与反模式提炼；
 * - `rating`：用户对某一轮的评分（1~5 星）—— 低分是**最强的**负样本，
 *   因为"没报错"不等于"做对了"，只有用户说不行才算真的不行；
 * - `compaction`：压缩守卫发现关键指令被压掉了 —— 说明压缩策略本身有问题。
 *
 * 安全契约：`no_raise`。所有写入都吞异常 —— 反馈是观测层，绝不能因为记一条
 * 反馈就把 Agent 回合打断（这一点与 YANZHITI07 的安全契约一致）。
 */
import { and, desc, eq, gte, lt, sql } from "drizzle-orm";

import { db } from "./db";
import { agentEvents, agentFeedback, agentPartialTrajectories } from "./db/schema";
import { logEvent } from "./app-log";
import { normalizeIntent } from "./agent-skill-mining";

/** 评分低于或等于这个值算负样本（1~5 星制）。 */
export const NEGATIVE_RATING_THRESHOLD = 2;

/** 负样本读取上限：后台一轮看这么多就够了，多了只是拖慢本地模型。 */
export const NEGATIVE_SCAN_LIMIT = 200;

export type FeedbackKind = "tool" | "rating" | "compaction" | "correction";

/** 记一条工具调用结果。失败自动标记为负样本。 */
export function recordToolOutcome(input: {
  toolName: string;
  ok: boolean;
  error?: string;
  conversationId?: number | null;
  messageId?: number | null;
}): void {
  try {
    db.insert(agentFeedback)
      .values({
        kind: "tool",
        conversationId: input.conversationId ?? null,
        messageId: input.messageId ?? null,
        toolName: input.toolName,
        rating: input.ok ? 1 : 0,
        isNegative: input.ok ? 0 : 1,
        comment: input.ok ? null : (input.error ?? `${input.toolName} 调用失败`).slice(0, 500),
      })
      .run();
  } catch {
    // 观测层不抛：反馈记账失败不该打断 Agent。
  }
}

/** 记一条用户评分。低分进负样本。 */
export function recordUserRating(input: {
  rating: number;
  comment?: string;
  conversationId?: number | null;
  messageId?: number | null;
}): void {
  const rating = Math.max(1, Math.min(5, Math.round(input.rating)));
  try {
    db.insert(agentFeedback)
      .values({
        kind: "rating",
        conversationId: input.conversationId ?? null,
        messageId: input.messageId ?? null,
        rating,
        isNegative: rating <= NEGATIVE_RATING_THRESHOLD ? 1 : 0,
        comment: input.comment?.slice(0, 500) ?? null,
      })
      .run();
  } catch {
    // 同上：不抛。
  }
}

/** 记一次"压缩把关键指令弄丢了"，返回本次丢失条数（供守卫复用）。 */
export function recordCompactionLoss(input: {
  lost: string[];
  conversationId?: number | null;
  messageId?: number | null;
}): number {
  const lost = input.lost ?? [];
  if (lost.length === 0) return 0;
  try {
    db.insert(agentFeedback)
      .values({
        kind: "compaction",
        conversationId: input.conversationId ?? null,
        messageId: input.messageId ?? null,
        isNegative: 1,
        comment: `压缩丢失关键指令 ${lost.length} 条：${lost.slice(0, 5).join("；")}`.slice(0, 500),
      })
      .run();
  } catch {
    // 同上：不抛。
  }
  return lost.length;
}

/** 最近 N 条负样本（自愈 / 技能提炼的原料，最新的在前）。 */
export function listNegatives(limit = NEGATIVE_SCAN_LIMIT): {
  kind: FeedbackKind;
  toolName: string | null;
  comment: string | null;
  createdAt: number | null;
}[] {
  try {
    return db
      .select({
        kind: agentFeedback.kind,
        toolName: agentFeedback.toolName,
        comment: agentFeedback.comment,
        createdAt: agentFeedback.createdAt,
      })
      .from(agentFeedback)
      .where(eq(agentFeedback.isNegative, 1))
      .orderBy(desc(agentFeedback.createdAt))
      .limit(limit)
      .all();
  } catch {
    return [];
  }
}

/** 飞轮健康度（自进化仪表盘 / 日志用）。 */
export function feedbackStats(): {
  total: number;
  negatives: number;
  negativeRate: number;
  /** kind='tool' 的总条数（含成败），不含 correction 修正事件。 */
  toolTotal: number;
  toolFailures: number;
  userRatings: number;
  userNegative: number;
  compactionLosses: number;
} {
  try {
    const rows = db
      .select({
        kind: agentFeedback.kind,
        isNegative: agentFeedback.isNegative,
        rating: agentFeedback.rating,
      })
      .from(agentFeedback)
      .all();
    const total = rows.length;
    const negatives = rows.filter((row) => row.isNegative === 1).length;
    return {
      total,
      negatives,
      negativeRate: total ? Number((negatives / total).toFixed(4)) : 0,
      toolTotal: rows.filter((row) => row.kind === "tool").length,
      toolFailures: rows.filter((row) => row.kind === "tool" && row.isNegative === 1).length,
      userRatings: rows.filter((row) => row.kind === "rating").length,
      userNegative: rows.filter((row) => row.kind === "rating" && row.isNegative === 1).length,
      compactionLosses: rows.filter((row) => row.kind === "compaction").length,
    };
  } catch {
    return {
      total: 0,
      negatives: 0,
      negativeRate: 0,
      toolTotal: 0,
      toolFailures: 0,
      userRatings: 0,
      userNegative: 0,
      compactionLosses: 0,
    };
  }
}

/**
 * 按工具名统计失败次数（自愈的聚类输入）。
 *
 * 用 SQL 聚合而不是拉回内存：反馈表会一直长，而这里只需要一个 Top N。
 */
export function topFailingTools(limit = 8): { toolName: string; failures: number }[] {
  try {
    const rows = db
      .select({
        toolName: agentFeedback.toolName,
        failures: sql<number>`count(*)`,
      })
      .from(agentFeedback)
      .where(
        sql`${agentFeedback.kind} = 'tool' AND ${agentFeedback.isNegative} = 1 AND ${agentFeedback.toolName} IS NOT NULL`,
      )
      .groupBy(agentFeedback.toolName)
      .orderBy(desc(sql`count(*)`))
      .limit(limit)
      .all();
    return rows
      .filter(
        (row): row is { toolName: string; failures: number } => typeof row.toolName === "string",
      )
      .map((row) => ({ toolName: row.toolName, failures: Number(row.failures) }));
  } catch {
    return [];
  }
}
/**
 * B4 评分两层平均（对齐 QwenGyre 的损失平均）：防多分支任务权重偏移。
 *
 * 一次含 N 个子智能体的运行，评估时**先在每个子任务的可评估点上取平均**（子任务内平均），
 * **再对各子任务取平均**（子任务间平均）。防止「派了 10 个子任务的大任务」在反思统计中
 * 压过「1 个主任务的小任务」—— 直接把所有 partial score 平权平均会让分支多的任务占据
 * 过大评估权重。
 *
 * 输入是 B2 写入的 partial-score 事件（agentEvents 里 kind=status toolName=partial-score，
 * args 含 score）。按 subagentId 分组（null = 主 Agent）。
 */
export function subagentScoreAverage(conversationId: number): {
  perSubagent: { subagentId: string | null; avg: number; count: number }[];
  overall: number;
} {
  try {
    const rows = db
      .select({ subagentId: agentEvents.subagentId, args: agentEvents.args })
      .from(agentEvents)
      .where(
        sql`${agentEvents.conversationId} = ${conversationId} AND ${agentEvents.kind} = 'status' AND ${agentEvents.toolName} = 'partial-score'`,
      )
      .all();
    // 按 subagentId 分组，组内平均
    const groups = new Map<string | null, number[]>();
    for (const row of rows) {
      const parsed = row.args ? (JSON.parse(row.args) as { score?: number }) : null;
      if (typeof parsed?.score !== "number") continue;
      const key = row.subagentId ?? null;
      const arr = groups.get(key) ?? [];
      arr.push(parsed.score);
      groups.set(key, arr);
    }
    const perSubagent = [...groups.entries()].map(([subagentId, scores]) => ({
      subagentId,
      avg: scores.reduce((s, v) => s + v, 0) / scores.length,
      count: scores.length,
    }));
    // 子任务间平均（各 subagentId 的 avg 再平均）—— 这一步是 B4 的核心：分支多少不影响权重
    const overall =
      perSubagent.length > 0 ? perSubagent.reduce((s, g) => s + g.avg, 0) / perSubagent.length : 0;
    return { perSubagent, overall };
  } catch {
    return { perSubagent: [], overall: 0 };
  }
}

// -----------------------------------------------------------------------
// 校准反馈闭环（任务 9：追踪用户对 Agent 判断的修正频率）
// -----------------------------------------------------------------------

/**
 * 用户修正事件：Agent 判定为 ask，用户推翻为 allow（或反之）。
 *
 * 修正率 = 推翻次数 / 总判定次数。
 * 高修正率 → Agent 的判断与用户期望不一致 → 建议降级审批模式（smart → manual）。
 */

/** 修正率告警阈值：超过此值建议降级审批模式。 */
export const CORRECTION_RATE_THRESHOLD = 0.5;

/** 用户修正事件的记录类型。 */
export interface CorrectionEvent {
  /** 原始判定：Agent 给出的权限判定。 */
  originalDecision: "allow" | "ask" | "deny";
  /** 用户决策：用户实际选择的操作。 */
  userDecision: "accept" | "override";
  /** 权限名。 */
  permission: string;
  /** 操作模式。 */
  pattern: string;
  /** 会话 ID。 */
  conversationId?: number | null;
  /** 时间戳。 */
  timestamp: number;
}

/**
 * 记录一次用户修正事件。
 *
 * 调用时机：
 * - 用户在 ask 弹窗中选了"仅本次" → override（推翻了 ask 的默认拦截）
 * - 用户在 ask 弹窗中选了"始终允许" → override
 * - 用户在 ask 弹窗中选了"拒绝" → accept（接受了 ask 的拦截）
 *
 * no_raise：记录失败不影响正常功能。
 */
export function recordCorrectionEvent(input: CorrectionEvent): void {
  try {
    db.insert(agentFeedback)
      .values({
        // 独立 kind：修正事件不是工具调用成败，混入 'tool' 会污染
        // feedbackStats().toolFailures / topFailingTools() / 能力评分的维度计算。
        kind: "correction",
        conversationId: input.conversationId ?? null,
        toolName: `correction:${input.permission}`,
        isNegative: input.userDecision === "override" ? 1 : 0,
        comment: `${input.originalDecision} → ${input.userDecision}: ${input.pattern}`.slice(
          0,
          500,
        ),
      })
      .run();
  } catch {
    // no_raise
  }
}

/** 校准统计结果。 */
export interface CalibrationStats {
  /** 总判定次数。 */
  totalDecisions: number;
  /** 用户推翻次数。 */
  overrides: number;
  /** 修正率。 */
  correctionRate: number;
  /** 是否触发告警。 */
  alertTriggered: boolean;
  /** 按权限分类的修正率。 */
  byPermission: {
    permission: string;
    total: number;
    overrides: number;
    correctionRate: number;
  }[];
  /** 建议：是否应降级审批模式。 */
  recommendation: "none" | "downgrade_to_manual";
}

/**
 * 计算校准统计。
 *
 * 数据来源：agentFeedback 表中 kind='correction' 的记录。
 * 兼容旧数据：升级前写入的记录 kind='tool' + toolName 以 `correction:` 开头。
 * isNegative=1 → 用户推翻了 Agent 判定。
 */
export function getCalibrationStats(timeRange?: { from: number; to: number }): CalibrationStats {
  const from = timeRange?.from ?? 0;
  const to = timeRange?.to ?? Date.now();

  const zero: CalibrationStats = {
    totalDecisions: 0,
    overrides: 0,
    correctionRate: 0,
    alertTriggered: false,
    byPermission: [],
    recommendation: "none",
  };

  try {
    const rows = db
      .select({
        toolName: agentFeedback.toolName,
        isNegative: agentFeedback.isNegative,
        createdAt: agentFeedback.createdAt,
      })
      .from(agentFeedback)
      .where(
        and(
          sql`(${agentFeedback.kind} = 'correction' OR (${agentFeedback.kind} = 'tool' AND ${agentFeedback.toolName} LIKE 'correction:%'))`,
          gte(agentFeedback.createdAt, from),
          lt(agentFeedback.createdAt, to + 1),
        ),
      )
      .all();

    const totalDecisions = rows.length;
    const overrides = rows.filter((r) => r.isNegative === 1).length;
    const correctionRate = totalDecisions > 0 ? overrides / totalDecisions : 0;

    // 按权限分类
    const byPerm = new Map<string, { total: number; overrides: number }>();
    for (const row of rows) {
      const perm = row.toolName?.replace("correction:", "") ?? "unknown";
      const entry = byPerm.get(perm) ?? { total: 0, overrides: 0 };
      entry.total += 1;
      if (row.isNegative === 1) entry.overrides += 1;
      byPerm.set(perm, entry);
    }
    const byPermission = Array.from(byPerm.entries())
      .map(([permission, stats]) => ({
        permission,
        total: stats.total,
        overrides: stats.overrides,
        correctionRate: stats.total > 0 ? stats.overrides / stats.total : 0,
      }))
      .sort((a, b) => b.correctionRate - a.correctionRate);

    const alertTriggered = correctionRate > CORRECTION_RATE_THRESHOLD;
    const recommendation = alertTriggered ? ("downgrade_to_manual" as const) : ("none" as const);

    if (alertTriggered) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.calibration_alert",
        message: `用户修正率 ${(correctionRate * 100).toFixed(1)}% 超过阈值 ${CORRECTION_RATE_THRESHOLD * 100}%，建议降级审批模式`,
      });
    }

    return {
      totalDecisions,
      overrides,
      correctionRate,
      alertTriggered,
      byPermission,
      recommendation,
    };
  } catch {
    return zero;
  }
}

// ---------------------------------------------------------------------------
// 半成功轨迹（F+ EvoTIDE）：纠错前的尝试是「差点成功」的信号
// ---------------------------------------------------------------------------

/** 记录一条半成功轨迹的输入。 */
export interface PartialSuccessInput {
  /** 用户原始意图文本（落库前用 normalizeIntent 归一化）。 */
  intentText: string;
  /** 纠错前的工具序列（为空则不记录）。 */
  preCorrectionSteps: string[];
  /** 纠错后的工具序列。 */
  postCorrectionSteps?: string[];
  /** 用户的纠错说明。 */
  correctionNote?: string;
  /** 所属会话。 */
  conversationId?: number | null;
}

/** 反序列化工具序列：坏数据返回空数组。 */
function parseSteps(raw: string | null): string[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((s): s is string => typeof s === "string") : [];
  } catch {
    return [];
  }
}

/**
 * 记录一条半成功轨迹。
 *
 * 没有纠错前步骤 = 没有「差点成功」的信号，直接跳过。no_raise：写失败不阻断回合。
 */
export function recordPartialSuccess(input: PartialSuccessInput): void {
  if (input.preCorrectionSteps.length === 0) return;
  try {
    db.insert(agentPartialTrajectories)
      .values({
        intent: normalizeIntent(input.intentText),
        preCorrectionSteps: JSON.stringify(input.preCorrectionSteps),
        postCorrectionSteps: input.postCorrectionSteps
          ? JSON.stringify(input.postCorrectionSteps)
          : null,
        correctionNote: input.correctionNote ?? null,
        conversationId: input.conversationId ?? null,
      })
      .run();
  } catch {
    // no_raise
  }
}

/** 未消费的半成功轨迹（最新的在前）。 */
export function listPartialSuccesses(limit = 50): {
  id: number;
  intent: string;
  preCorrectionSteps: string[];
  postCorrectionSteps: string[];
  correctionNote: string | null;
  conversationId: number | null;
  createdAt: number | null;
}[] {
  try {
    const rows = db
      .select()
      .from(agentPartialTrajectories)
      .where(eq(agentPartialTrajectories.consumed, 0))
      .orderBy(desc(agentPartialTrajectories.createdAt))
      .limit(limit)
      .all();
    return rows.map((row) => ({
      id: row.id,
      intent: row.intent,
      preCorrectionSteps: parseSteps(row.preCorrectionSteps),
      postCorrectionSteps: parseSteps(row.postCorrectionSteps),
      correctionNote: row.correctionNote,
      conversationId: row.conversationId,
      createdAt: row.createdAt,
    }));
  } catch {
    return [];
  }
}

/** 标记一条半成功轨迹已消费。no_raise。 */
export function markPartialConsumed(id: number): void {
  try {
    db.update(agentPartialTrajectories)
      .set({ consumed: 1 })
      .where(eq(agentPartialTrajectories.id, id))
      .run();
  } catch {
    // no_raise
  }
}

/** 半成功轨迹统计（仪表盘用）。 */
export function partialSuccessStats(): { total: number; unconsumed: number } {
  try {
    const totalRow = db
      .select({ count: sql<number>`count(*)` })
      .from(agentPartialTrajectories)
      .get();
    const unconsumedRow = db
      .select({ count: sql<number>`count(*)` })
      .from(agentPartialTrajectories)
      .where(eq(agentPartialTrajectories.consumed, 0))
      .get();
    return { total: totalRow?.count ?? 0, unconsumed: unconsumedRow?.count ?? 0 };
  } catch {
    return { total: 0, unconsumed: 0 };
  }
}
