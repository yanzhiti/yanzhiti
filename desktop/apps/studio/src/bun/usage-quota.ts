import { eq, and } from "drizzle-orm";
import { db, sqliteClient } from "./db/index";
import { usageQuotas } from "./db/schema";

export interface SetUsageQuotaRequest {
  scope: "account" | "session";
  scopeId: string;
  limitTokens: number;
  period: "daily" | "weekly" | "monthly";
  exceedPolicy: "block" | "warn";
}

export interface CheckUsageQuotaRequest {
  accountId: string;
  conversationId?: number;
}

export interface CheckUsageQuotaResult {
  ok: boolean;
  exceeded: boolean;
  usageRatio: number;
  policy?: "block" | "warn";
  error?: string;
}

export function setUsageQuota(req: SetUsageQuotaRequest): {
  ok: boolean;
  error?: string;
} {
  try {
    const now = Date.now();
    const existing = db
      .select()
      .from(usageQuotas)
      .where(and(eq(usageQuotas.scope, req.scope), eq(usageQuotas.scopeId, req.scopeId)))
      .get();
    if (existing) {
      db.update(usageQuotas)
        .set({
          limitTokens: req.limitTokens,
          period: req.period,
          exceedPolicy: req.exceedPolicy,
          updatedAt: now,
        })
        .where(and(eq(usageQuotas.scope, req.scope), eq(usageQuotas.scopeId, req.scopeId)))
        .run();
    } else {
      db.insert(usageQuotas)
        .values({
          scope: req.scope,
          scopeId: req.scopeId,
          limitTokens: req.limitTokens,
          period: req.period,
          exceedPolicy: req.exceedPolicy,
          createdAt: now,
          updatedAt: now,
        })
        .run();
    }
    return { ok: true };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

function periodStartMs(period: "daily" | "weekly" | "monthly"): number {
  const now = Date.now();
  if (period === "daily") {
    const d = new Date(now);
    d.setHours(0, 0, 0, 0);
    return d.getTime();
  }
  if (period === "weekly") {
    return now - 7 * 86400000;
  }
  return now - 30 * 86400000;
}

/**
 * 计算某条配额在当前周期内已用 token 数。
 * 修复：session 级配额（scopeId=conversationId）必须按 conversation_id 统计本会话用量，
 * 此前误用 account_id 过滤，导致会话配额实际统计了整个账户的用量。
 */
function quotaUsedTokens(
  quota: { scope: string; scopeId: string; period: string },
  req: CheckUsageQuotaRequest,
): number {
  const startMs = periodStartMs(quota.period as "daily" | "weekly" | "monthly");
  if (quota.scope === "session") {
    const convId = Number(quota.scopeId);
    if (!Number.isFinite(convId) || convId <= 0) return 0;
    const row = sqliteClient
      .query(
        `SELECT SUM(json_extract(token_breakdown, '$.totalTokens')) as total FROM usage_turns WHERE conversation_id = ? AND created_at >= ?`,
      )
      .get(convId, startMs) as { total: number | null };
    return row?.total ?? 0;
  }
  const row = sqliteClient
    .query(
      `SELECT SUM(json_extract(token_breakdown, '$.totalTokens')) as total FROM usage_turns WHERE account_id = ? AND created_at >= ?`,
    )
    .get(req.accountId, startMs) as { total: number | null };
  return row?.total ?? 0;
}

export function checkUsageQuota(req: CheckUsageQuotaRequest): CheckUsageQuotaResult {
  try {
    const quotas = db
      .select()
      .from(usageQuotas)
      .where(eq(usageQuotas.scopeId, req.accountId))
      .all()
      .filter((q) => q.scope === "account");

    if (req.conversationId) {
      const sessionQuotas = db
        .select()
        .from(usageQuotas)
        .where(eq(usageQuotas.scopeId, String(req.conversationId)))
        .all()
        .filter((q) => q.scope === "session");
      quotas.push(...sessionQuotas);
    }

    if (quotas.length === 0) {
      return { ok: true, exceeded: false, usageRatio: 0 };
    }

    for (const quota of quotas) {
      const used = quotaUsedTokens(quota, req);
      const ratio = quota.limitTokens > 0 ? used / quota.limitTokens : 0;
      if (ratio >= 1) {
        return {
          ok: true,
          exceeded: true,
          usageRatio: ratio,
          policy: quota.exceedPolicy as "block" | "warn",
        };
      }
    }

    const maxRatio = Math.max(
      ...quotas.map((q) => {
        const used = quotaUsedTokens(q, req);
        return q.limitTokens > 0 ? used / q.limitTokens : 0;
      }),
    );

    return { ok: true, exceeded: false, usageRatio: maxRatio };
  } catch (e) {
    return { ok: false, exceeded: false, usageRatio: 0, error: String(e) };
  }
}
