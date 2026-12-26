/**
 * 记忆衰减参数自适应 — 规则模型 + TTL 缓存
 *
 * 替代 memory.ts 的固定参数：
 *   RECENCY_HALF_LIFE_DAYS = 30   → 自适应 recencyHalfLifeDays（15~60）
 *   ARCHIVE_BELOW_IMPORTANCE = 0.55 → 自适应 archiveBelowImportance（0.40~0.70）
 *
 * 触发自适应的条件：
 * - 记忆多(>200) → 更短半衰期 + 更高归档阈值（积极清理）
 * - 记忆极少(<20) → 更长半衰期 + 更低归档阈值（尽量保留）
 * - 稳定记忆多(preference+skill >70%) → 更长半衰期（长期信号不快衰）
 * - 易失记忆多(experience+other >50%) → 更短半衰期（经验会过时）
 * - 平均重要度高(>0.7) → 更长半衰期（重要记忆保留更久）
 *
 * 性能：5 分钟 TTL 缓存，避免在 recencyScore 热路径中查库。
 */

import { db } from "./db";
import { memories } from "./db/schema";
import { sql } from "drizzle-orm";

/** 默认半衰期（天）。 */
export const DEFAULT_RECENCY_HALF_LIFE_DAYS = 30;

/** 默认归档重要度下限。 */
export const DEFAULT_ARCHIVE_BELOW_IMPORTANCE = 0.55;

export type MemoryParams = {
  /** 新鲜度半衰期（天）。 */
  recencyHalfLifeDays: number;
  /** 归档重要度下限。 */
  archiveBelowImportance: number;
};

const CACHE_TTL = 5 * 60 * 1000;
let cached: { params: MemoryParams; at: number } | null = null;

/**
 * 查询记忆统计信息。
 *
 * no_raise：异常时返回零值，退化为默认参数。
 */
function queryStats(): {
  total: number;
  stableRatio: number;
  volatileRatio: number;
  avgImportance: number;
} {
  try {
    const row = db
      .select({
        total: sql<number>`count(*)`,
        stable: sql<number>`sum(case when category in ('preference','skill') then 1 else 0 end)`,
        volatile: sql<number>`sum(case when category in ('experience','other') then 1 else 0 end)`,
        avgImp: sql<number>`avg(importance)`,
      })
      .from(memories)
      .where(sql`${memories.status} = 'active'`)
      .get();

    const total = row?.total ?? 0;
    if (total === 0) return { total: 0, stableRatio: 0, volatileRatio: 0, avgImportance: 0.5 };

    return {
      total,
      stableRatio: (row?.stable ?? 0) / total,
      volatileRatio: (row?.volatile ?? 0) / total,
      avgImportance: row?.avgImp ?? 0.5,
    };
  } catch {
    return { total: 0, stableRatio: 0, volatileRatio: 0, avgImportance: 0.5 };
  }
}

function computeParams(): MemoryParams {
  const { total, stableRatio, volatileRatio, avgImportance } = queryStats();

  let halfLife = DEFAULT_RECENCY_HALF_LIFE_DAYS;
  let archiveThreshold = DEFAULT_ARCHIVE_BELOW_IMPORTANCE;

  // 记忆多 → 更短半衰期 + 更高归档阈值
  if (total > 500) {
    halfLife = Math.min(halfLife, 20);
    archiveThreshold = Math.max(archiveThreshold, 0.65);
  } else if (total > 200) {
    halfLife = Math.min(halfLife, 25);
    archiveThreshold = Math.max(archiveThreshold, 0.6);
  }

  // 记忆极少 → 更长半衰期 + 更低归档阈值
  if (total > 0 && total < 20) {
    halfLife = Math.max(halfLife, 45);
    archiveThreshold = Math.min(archiveThreshold, 0.45);
  }

  // 稳定记忆多 → 更长半衰期
  if (stableRatio >= 0.7) {
    halfLife = Math.max(halfLife, 45);
  }

  // 易失记忆多 → 更短半衰期
  if (volatileRatio > 0.5) {
    halfLife = Math.min(halfLife, 20);
  }

  // 平均重要度高 → 更长半衰期
  if (avgImportance > 0.7) {
    halfLife = Math.max(halfLife, 40);
  }

  // 钳位
  halfLife = Math.max(15, Math.min(60, halfLife));
  archiveThreshold = Math.max(0.4, Math.min(0.7, archiveThreshold));

  return { recencyHalfLifeDays: halfLife, archiveBelowImportance: archiveThreshold };
}

/**
 * 获取记忆参数（带 5 分钟 TTL 缓存）。
 *
 * 热路径安全：缓存命中时零开销，缓存未命中时一次 DB 聚合查询。
 */
export function getMemoryParams(): MemoryParams {
  const now = Date.now();
  if (cached && now - cached.at < CACHE_TTL) return cached.params;
  const params = computeParams();
  cached = { params, at: now };
  return params;
}

/** 强制刷新缓存（测试用）。 */
export function invalidateMemoryParamsCache(): void {
  cached = null;
}
