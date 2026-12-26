/**
 * 权限审计聚合视图（原则四：最小权限 → "权限可审计"从数据层上升到用户可见层）。
 *
 * 已有三张数据源的原始数据：
 * - `agent_events`：工具调用事件（tool_start/tool_end/error），含 toolName、isError
 * - `agentAlignmentChecks`：宪章合规检查结果（compliant/violations）
 * - `agentPermissions`：用户授予的权限规则（allow/ask/deny × session/workspace）
 *
 * 本模块提供聚合查询 API，让这些原始数据变成可消费的统计视图。
 * 不创建新表——所有统计都是实时查询，避免维护额外的同步逻辑。
 *
 * 安全契约：no_raise —— 查询失败返回零值结构，绝不让审计面板报错。
 */
import { and, desc, eq, gte, lt, sql } from "drizzle-orm";

import { db } from "./db";
import { agentAlignmentChecks, agentEvents, agentPermissions } from "./db/schema";
import { logEvent } from "./app-log";

// -----------------------------------------------------------------------
// 类型
// -----------------------------------------------------------------------

export interface PermissionAuditSummary {
  /** 时间范围。 */
  range: { from: number; to: number };
  /** 各权限的 allow/ask/deny 计数（来自 agentPermissions 表的增量统计）。 */
  permissionRules: {
    total: number;
    byScope: { session: number; workspace: number };
    byAction: { allow: number; ask: number; deny: number };
  };
  /** 宪章检查通过率（来自 agentAlignmentChecks）。 */
  alignmentChecks: {
    total: number;
    compliant: number;
    nonCompliant: number;
    passRate: number;
  };
  /** 工具调用统计（来自 agent_events）。 */
  toolEvents: {
    total: number;
    errors: number;
    byTool: { toolName: string; total: number; errors: number }[];
  };
  /** 策略引擎命中统计（从 agent_events 的 error 事件中提取）。 */
  policyHits: {
    total: number;
    byEvent: { event: string; count: number }[];
  };
}

// -----------------------------------------------------------------------
// 聚合查询
// -----------------------------------------------------------------------

/**
 * 获取权限审计聚合摘要。
 *
 * @param timeRange 可选的时间范围（Unix ms）；不传则统计全部。
 */
export function getPermissionAuditSummary(timeRange?: {
  from: number;
  to: number;
}): PermissionAuditSummary {
  const from = timeRange?.from ?? 0;
  const to = timeRange?.to ?? Date.now();

  const zero: PermissionAuditSummary = {
    range: { from, to },
    permissionRules: {
      total: 0,
      byScope: { session: 0, workspace: 0 },
      byAction: { allow: 0, ask: 0, deny: 0 },
    },
    alignmentChecks: { total: 0, compliant: 0, nonCompliant: 0, passRate: 0 },
    toolEvents: { total: 0, errors: 0, byTool: [] },
    policyHits: { total: 0, byEvent: [] },
  };

  try {
    // 1) 权限规则统计
    const allRules = db.select().from(agentPermissions).all();
    const rulesIn = allRules.filter(
      (r) => r.createdAt != null && r.createdAt >= from && r.createdAt <= to,
    );
    zero.permissionRules = {
      total: rulesIn.length,
      byScope: {
        session: rulesIn.filter((r) => r.scope === "session").length,
        workspace: rulesIn.filter((r) => r.scope === "workspace").length,
      },
      byAction: {
        allow: rulesIn.filter((r) => r.action === "allow").length,
        ask: rulesIn.filter((r) => r.action === "ask").length,
        deny: rulesIn.filter((r) => r.action === "deny").length,
      },
    };

    // 2) 宪章检查统计
    const alignmentRows = db
      .select()
      .from(agentAlignmentChecks)
      .where(
        timeRange
          ? and(
              gte(agentAlignmentChecks.createdAt, from),
              lt(agentAlignmentChecks.createdAt, to + 1),
            )
          : undefined,
      )
      .all();
    const compliantCount = alignmentRows.filter((r) => r.compliant === 1).length;
    const nonCompliantCount = alignmentRows.filter((r) => r.compliant === 0).length;
    zero.alignmentChecks = {
      total: alignmentRows.length,
      compliant: compliantCount,
      nonCompliant: nonCompliantCount,
      passRate: alignmentRows.length > 0 ? compliantCount / alignmentRows.length : 0,
    };

    // 3) 工具调用统计
    const toolRows = db
      .select({
        toolName: agentEvents.toolName,
        total: sql<number>`count(*)`,
        errors: sql<number>`sum(${agentEvents.isError})`,
      })
      .from(agentEvents)
      .where(
        and(
          gte(agentEvents.createdAt, from),
          lt(agentEvents.createdAt, to + 1),
          eq(agentEvents.kind, "tool_end"),
        ),
      )
      .groupBy(agentEvents.toolName)
      .all();
    const totalTools = toolRows.reduce((s, r) => s + Number(r.total), 0);
    const totalErrors = toolRows.reduce((s, r) => s + Number(r.errors ?? 0), 0);
    zero.toolEvents = {
      total: totalTools,
      errors: totalErrors,
      byTool: toolRows
        .map((r) => ({
          toolName: r.toolName ?? "(unknown)",
          total: Number(r.total),
          errors: Number(r.errors ?? 0),
        }))
        .sort((a, b) => b.total - a.total),
    };

    // 4) 策略命中统计（从 app-log 的事件中无法直接查询，这里用 agent_events 的 error 事件近似）
    // agent_events 的 kind=error 事件代表工具执行错误，按 toolName 聚合
    const errorRows = db
      .select({
        toolName: agentEvents.toolName,
        count: sql<number>`count(*)`,
      })
      .from(agentEvents)
      .where(
        and(
          gte(agentEvents.createdAt, from),
          lt(agentEvents.createdAt, to + 1),
          eq(agentEvents.isError, 1),
        ),
      )
      .groupBy(agentEvents.toolName)
      .all();
    zero.policyHits = {
      total: errorRows.reduce((s, r) => s + Number(r.count), 0),
      byEvent: errorRows
        .map((r) => ({ event: r.toolName ?? "(unknown)", count: Number(r.count) }))
        .sort((a, b) => b.count - a.count),
    };
  } catch (err) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "permission_audit.summary_failed",
      message: err instanceof Error ? err.message : String(err),
    });
  }

  return zero;
}

/**
 * 获取最近的权限决策时间线（谁在何时授予/拒绝了什么）。
 */
export function getPermissionTimeline(limit = 50): {
  id: number;
  scope: string;
  scopeRef: string;
  permission: string;
  pattern: string;
  action: string;
  createdAt: number | null;
}[] {
  try {
    const safeLimit = Math.max(1, Math.min(500, Math.trunc(limit) || 50));
    return db
      .select({
        id: agentPermissions.id,
        scope: agentPermissions.scope,
        scopeRef: agentPermissions.scopeRef,
        permission: agentPermissions.permission,
        pattern: agentPermissions.pattern,
        action: agentPermissions.action,
        createdAt: agentPermissions.createdAt,
      })
      .from(agentPermissions)
      .orderBy(desc(agentPermissions.createdAt))
      .limit(safeLimit)
      .all();
  } catch {
    return [];
  }
}

/**
 * 获取宪章检查的时间线（最近 N 条违规记录）。
 */
export function getAlignmentViolations(limit = 50): {
  id: number;
  skillId: string;
  intent: string;
  violations: string;
  createdAt: number | null;
}[] {
  try {
    const safeLimit = Math.max(1, Math.min(500, Math.trunc(limit) || 50));
    return db
      .select({
        id: agentAlignmentChecks.id,
        skillId: agentAlignmentChecks.skillId,
        intent: agentAlignmentChecks.intent,
        violations: agentAlignmentChecks.violations,
        createdAt: agentAlignmentChecks.createdAt,
      })
      .from(agentAlignmentChecks)
      .where(eq(agentAlignmentChecks.compliant, 0))
      .orderBy(desc(agentAlignmentChecks.createdAt))
      .limit(safeLimit)
      .all();
  } catch {
    return [];
  }
}

// -----------------------------------------------------------------------
// 误杀率监控（任务 8：扩展审计模块）
// -----------------------------------------------------------------------

/** 误杀率告警阈值：超过此值时审计面板标红。 */
export const FALSE_POSITIVE_RATE_THRESHOLD = 0.3;

/** 误杀率统计结果。 */
export interface FalsePositiveStats {
  /** 统计时间范围。 */
  range: { from: number; to: number };
  /** 总 ask 次数（近似：通过 ask → allow 的会话规则增量推算）。 */
  totalAsks: number;
  /** 误杀数：用户在 ask 弹窗中选了"始终允许"或"本会话总是"的次数。 */
  falsePositives: number;
  /** 误杀率：falsePositives / totalAsks。 */
  falsePositiveRate: number;
  /** 是否触发告警。 */
  alertTriggered: boolean;
  /** 按权限分类的误杀率。 */
  byPermission: {
    permission: string;
    totalAsks: number;
    falsePositives: number;
    falsePositiveRate: number;
  }[];
  /** 高频误杀模式（建议生成 allow 规则）。 */
  topFalsePositivePatterns: {
    permission: string;
    pattern: string;
    count: number;
  }[];
}

/**
 * 计算误杀率。
 *
 * 误杀定义：用户在 ask 弹窗中选了"始终允许"或"本会话总是" → 该次 ask 判定为误杀。
 * 数据来源：`agentPermissions` 表中 scope=session 且 action=allow 的记录。
 */
export function getFalsePositiveStats(timeRange?: {
  from: number;
  to: number;
}): FalsePositiveStats {
  const from = timeRange?.from ?? 0;
  const to = timeRange?.to ?? Date.now();

  const zero: FalsePositiveStats = {
    range: { from, to },
    totalAsks: 0,
    falsePositives: 0,
    falsePositiveRate: 0,
    alertTriggered: false,
    byPermission: [],
    topFalsePositivePatterns: [],
  };

  try {
    // 统计会话级 allow 规则（近似误杀：用户从 ask 改为 allow）
    const allowRules = db
      .select()
      .from(agentPermissions)
      .where(
        and(
          eq(agentPermissions.scope, "session"),
          eq(agentPermissions.action, "allow"),
          gte(agentPermissions.createdAt, from),
          lt(agentPermissions.createdAt, to + 1),
        ),
      )
      .all();

    // 按 permission 分组统计
    const byPerm = new Map<string, { totalAsks: number; falsePositives: number }>();
    for (const rule of allowRules) {
      const perm = rule.permission;
      const entry = byPerm.get(perm) ?? { totalAsks: 0, falsePositives: 0 };
      entry.falsePositives += 1;
      entry.totalAsks += 1;
      byPerm.set(perm, entry);
    }

    const totalFalsePositives = allowRules.length;
    const totalEventsRow = db
      .select({ n: sql<number>`count(*)` })
      .from(agentEvents)
      .where(
        and(
          eq(agentEvents.kind, "tool_start"),
          gte(agentEvents.createdAt, from),
          lt(agentEvents.createdAt, to + 1),
        ),
      )
      .get();
    const totalAsks = Math.max(Number(totalEventsRow?.n ?? 0), totalFalsePositives);

    const byPermission = Array.from(byPerm.entries())
      .map(([permission, stats]) => ({
        permission,
        totalAsks: stats.totalAsks,
        falsePositives: stats.falsePositives,
        falsePositiveRate: stats.totalAsks > 0 ? stats.falsePositives / stats.totalAsks : 0,
      }))
      .sort((a, b) => b.falsePositives - a.falsePositives);

    // 高频误杀模式（按 pattern 聚合）
    const patternCounts = new Map<string, { permission: string; pattern: string; count: number }>();
    for (const rule of allowRules) {
      const key = `${rule.permission}:${rule.pattern}`;
      const existing = patternCounts.get(key);
      if (existing) {
        existing.count += 1;
      } else {
        patternCounts.set(key, { permission: rule.permission, pattern: rule.pattern, count: 1 });
      }
    }
    const topFalsePositivePatterns = Array.from(patternCounts.values())
      .filter((p) => p.count >= 2)
      .sort((a, b) => b.count - a.count)
      .slice(0, 10);

    const falsePositiveRate = totalAsks > 0 ? totalFalsePositives / totalAsks : 0;
    const alertTriggered = falsePositiveRate > FALSE_POSITIVE_RATE_THRESHOLD;

    if (alertTriggered) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "permission.false_positive_alert",
        message: `误杀率 ${(falsePositiveRate * 100).toFixed(1)}% 超过阈值 ${FALSE_POSITIVE_RATE_THRESHOLD * 100}%`,
      });
    }

    return {
      range: { from, to },
      totalAsks,
      falsePositives: totalFalsePositives,
      falsePositiveRate,
      alertTriggered,
      byPermission,
      topFalsePositivePatterns,
    };
  } catch (err) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "permission_audit.false_positive_failed",
      message: err instanceof Error ? err.message : String(err),
    });
    return zero;
  }
}

/**
 * 为高频误杀模式生成建议规则（用户确认后可一键写入）。
 */
export function suggestAllowRules(
  stats: FalsePositiveStats,
): { permission: string; pattern: string; action: "allow" }[] {
  return stats.topFalsePositivePatterns.map((p) => ({
    permission: p.permission,
    pattern: p.pattern,
    action: "allow" as const,
  }));
}
