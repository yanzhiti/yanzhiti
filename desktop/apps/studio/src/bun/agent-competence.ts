/**
 * 综合能力评估器（对齐 YANZHITI-EVO 的 SelfEvaluator）。
 *
 * EVO 规划书的 competence 是一个 0..1 分数，综合反映本地模型的独立执行能力。
 * 当前 DESK 已有 `agent-feedback.ts` 的 `feedbackStats()` 和 `agent-adaptive-switch.ts`
 * 的 `estimateConfidence()`，但它们各管各的 —— feedbackStats 只管原始计数，
 * estimateConfidence 只管切换决策。
 *
 * 这里补的是**面向用户的综合评分**：
 * - 给前端一个可展示的"模型能力仪表盘"
 * - 给自进化一个明确的"进化前 vs 进化后"对比指标
 * - 给 AdaptiveSwitch 一个更精细的 confidence 来源（当前已用 estimateConfidence，
 *   这里做的是同一件事的"完整版"，后续可以替换）
 *
 * 五个维度（对齐 EVO 规划书 Layer 3 元认知层）：
 * 1. **工具成功率** (weight=0.25)：执行层的基础能力
 * 2. **用户满意度** (weight=0.25)：主观反馈，"没报错 ≠ 做对了"
 * 3. **自愈恢复率** (weight=0.15)：出错后能否自己修回来
 * 4. **压缩鲁棒性** (weight=0.15)：上下文压缩后是否还能保持指令
 * 5. **独立完成率** (weight=0.20)：不需要云端兜底的比例
 *
 * 安全契约：no_raise。所有异常内部消化，返回降级结果 ——
 * 评估失败最多让仪表盘不刷新，绝不让对话中断。
 */
import { sql, desc } from "drizzle-orm";

import { db } from "./db";
import { agentFeedback, agentCompetenceHistory } from "./db/schema";
import { feedbackStats } from "./agent-feedback";
import { fallbackPairCount, getLowConfidenceStreak } from "./agent-adaptive-switch";
import { predictCompetenceWeights } from "./competence-weight-detector";

// ---------------------------------------------------------------------------
// 类型
// ---------------------------------------------------------------------------

export interface CompetenceScore {
  /** 综合能力分 0..1。 */
  overall: number;
  /** 工具成功率维度。 */
  toolSuccess: number;
  /** 用户满意度维度。 */
  userSatisfaction: number;
  /** 自愈恢复率维度。 */
  selfHealRate: number;
  /** 压缩鲁棒性维度。 */
  compactionRobustness: number;
  /** 独立完成率维度。 */
  independence: number;
  /**
   * Agentic 任务完成率维度（可选：未采集该指标时不填）。
   * 由 averageCompetenceScores 等统计函数透传。
   */
  agenticCompletionRate?: number;
  /** 评估时间戳。 */
  evaluatedAt: number;
  /** 数据样本量（反馈总条数）。 */
  sampleSize: number;
}

export interface CompetenceTrend {
  /** 最近一次评分。 */
  current: CompetenceScore;
  /** 是否在下降（连续 3 次评分递减）。 */
  declining: boolean;
  /** 连续低置信度次数。 */
  lowConfidenceStreak: number;
  /** 兜底对总数。 */
  fallbackPairs: number;
  /** 是否建议触发进化。 */
  shouldEvolve: boolean;
  /** 建议原因。 */
  evolveReason: string;
}

// ---------------------------------------------------------------------------
// 维度计算
// ---------------------------------------------------------------------------

/** 工具成功率：成功调用 / 总调用（仅 kind='tool'，不含 correction 修正事件）。 */
function toolSuccessRate(): number {
  try {
    const stats = feedbackStats();
    return stats.toolTotal > 0 ? 1 - stats.toolFailures / stats.toolTotal : 0.5;
  } catch {
    return 0.5;
  }
}

/** 用户满意度：高分(3+) / 总评分。 */
function userSatisfactionRate(): number {
  try {
    const stats = feedbackStats();
    return stats.userRatings > 0 ? 1 - stats.userNegative / stats.userRatings : 0.5;
  } catch {
    return 0.5;
  }
}

/**
 * 自愈恢复率：失败后同一工具再次成功调用的比例。
 *
 * 简化实现：看最近 N 条工具反馈中，"失败后紧跟成功"的模式占比。
 * 完整实现需要按会话+工具追踪序列，这里用 SQL 近似。
 */
function selfHealRate(): number {
  try {
    // 取最近 100 条工具反馈
    const rows = db
      .select({
        kind: agentFeedback.kind,
        isNegative: agentFeedback.isNegative,
        toolName: agentFeedback.toolName,
      })
      .from(agentFeedback)
      .where(sql`${agentFeedback.kind} = 'tool'`)
      .orderBy(sql`${agentFeedback.createdAt} DESC`)
      .limit(100)
      .all();

    if (rows.length < 4) return 0.5; // 样本太少

    // 简化：统计"失败后有成功"的工具数 / 有失败的工具总数
    const toolFailures = new Set<string>();
    const toolRecoveries = new Set<string>();
    let foundFailure = false;

    // 从旧到新扫描（我们按时间倒序取的，所以反着读）
    for (let i = rows.length - 1; i >= 0; i--) {
      const row = rows[i]!;
      if (!row.toolName) continue;
      if (row.isNegative === 1) {
        toolFailures.add(row.toolName);
        foundFailure = true;
      } else if (foundFailure && toolFailures.has(row.toolName)) {
        toolRecoveries.add(row.toolName);
      }
    }

    if (toolFailures.size === 0) return 1.0; // 没失败过 = 满分
    return toolRecoveries.size / toolFailures.size;
  } catch {
    return 0.5;
  }
}

/**
 * 压缩鲁棒性：压缩丢失事件 / 总压缩事件。
 *
 * 压缩丢失次数越少 = 压缩策略越鲁棒。
 * 没有压缩事件 = 中性（不加分也不扣分，因为可能只是对话还不够长）。
 */
function compactionRobustnessRate(): number {
  try {
    const stats = feedbackStats();
    // compactionLosses 是压缩丢失的次数，但缺少"总压缩次数"做分母
    // 简化：用 1 / (1 + losses) 做衰减 —— 0次丢失=1.0, 1次=0.5, 2次=0.33...
    if (stats.compactionLosses === 0) return 1.0;
    return 1 / (1 + stats.compactionLosses);
  } catch {
    return 0.5;
  }
}

/**
 * 独立完成率：不需要云端兜底的比例。
 *
 * 兜底对数 / 总轨迹数 = 依赖云端的比例；1 - 该比例 = 独立完成率。
 * 没有兜底对 = 满分（要么全本地成功，要么还没开启自适应切换）。
 */
function independenceRate(): number {
  try {
    const pairs = fallbackPairCount();
    if (pairs === 0) return 1.0;
    // 总轨迹数作为分母
    const totalRow = db
      .select({ count: sql<number>`count(*)` })
      .from(agentFeedback)
      .where(sql`${agentFeedback.kind} = 'tool'`)
      .get();
    const total = totalRow?.count ?? 1;
    return Math.max(0, 1 - pairs / total);
  } catch {
    return 0.5;
  }
}

// ---------------------------------------------------------------------------
// 综合评分
// ---------------------------------------------------------------------------

/**
 * 计算当前综合能力评分。
 * 幂等、无副作用、no_raise。可在任意时刻调用（前端轮询、自进化反思、RPC 查询）。
 */
export function evaluateCompetence(): CompetenceScore {
  const toolSuccess = toolSuccessRate();
  const userSatisfaction = userSatisfactionRate();
  const selfHealRateVal = selfHealRate();
  const compactionRobustness = compactionRobustnessRate();
  const independence = independenceRate();

  const weights = predictCompetenceWeights({
    toolFailRate: 1 - toolSuccess,
    userNegativeRate: 1 - userSatisfaction,
    compactionLossRate: 1 - compactionRobustness,
    fallbackRate: 1 - independence,
    selfHealRate: selfHealRateVal,
  });

  const overall = Math.max(
    0,
    Math.min(
      1,
      toolSuccess * weights.toolSuccess +
        userSatisfaction * weights.userSatisfaction +
        selfHealRateVal * weights.selfHeal +
        compactionRobustness * weights.compactionRobustness +
        independence * weights.independence,
    ),
  );

  const stats = feedbackStats();

  return {
    overall,
    toolSuccess,
    userSatisfaction,
    selfHealRate: selfHealRateVal,
    compactionRobustness,
    independence,
    evaluatedAt: Date.now(),
    sampleSize: stats.total,
  };
}

// ---------------------------------------------------------------------------
// 评估有效性加固（Phase 2.5）：搜索预算 + 统计显著性
// ---------------------------------------------------------------------------

/**
 * 一次评测的搜索预算快照。
 *
 * 用于对比「同一批题在优化前后是否用了同样的采样次数 / 重试次数」——
 * 预算被偷偷改大时，分数变化不可信。
 */
export interface SearchBudget {
  /** 本批采样的题目数。 */
  samples: number;
  /** 每题允许的最大重试次数。 */
  maxRetries: number;
  /** 记录时间戳。 */
  recordedAt: number;
}

/** 最近一次记录的搜索预算（进程内，不落库）。 */
let lastSearchBudget: SearchBudget | null = null;

/** 记录当前评测使用的搜索预算。 */
export function recordSearchBudget(budget: SearchBudget): void {
  lastSearchBudget = { ...budget };
}

/** 读取最近一次记录的搜索预算（没有则 null）。 */
export function getSearchBudget(): SearchBudget | null {
  return lastSearchBudget ? { ...lastSearchBudget } : null;
}

/**
 * 对比优化前后的搜索预算，返回人类可读的不一致警告（一致或缺少基准时 null）。
 */
export function checkSearchBudgetConsistency(
  before: SearchBudget | null,
  after: SearchBudget | null,
): string | null {
  if (!before || !after) return null;
  if (before.samples !== after.samples) {
    return `搜索预算不一致：采样次数不一致（${before.samples} → ${after.samples}）`;
  }
  if (before.maxRetries !== after.maxRetries) {
    return `搜索预算不一致：重试次数不一致（${before.maxRetries} → ${after.maxRetries}）`;
  }
  return null;
}

/**
 * 多个评分的均值（统计显著性用）。
 *
 * 空数组返回 null；否则各维度取算术平均，时间戳取最新，样本量取平均。
 */
export function averageCompetenceScores(scores: CompetenceScore[]): CompetenceScore | null {
  if (scores.length === 0) return null;
  const n = scores.length;
  const avg = (pick: (score: CompetenceScore) => number): number =>
    scores.reduce((sum, score) => sum + pick(score), 0) / n;

  const latest = scores.reduce((a, b) => (b.evaluatedAt > a.evaluatedAt ? b : a));
  const avgAgentic = scores.some((s) => s.agenticCompletionRate !== undefined)
    ? avg((s) => s.agenticCompletionRate ?? 0)
    : undefined;

  return {
    overall: avg((s) => s.overall),
    toolSuccess: avg((s) => s.toolSuccess),
    userSatisfaction: avg((s) => s.userSatisfaction),
    selfHealRate: avg((s) => s.selfHealRate),
    compactionRobustness: avg((s) => s.compactionRobustness),
    independence: avg((s) => s.independence),
    ...(avgAgentic !== undefined ? { agenticCompletionRate: avgAgentic } : {}),
    evaluatedAt: latest.evaluatedAt,
    sampleSize: Math.round(avg((s) => s.sampleSize)),
  };
}

// ---------------------------------------------------------------------------
// 趋势分析
// ---------------------------------------------------------------------------

/** 评分历史保留条数（DB 中保留，查询时取最近 N 条）。 */
const SCORE_HISTORY_SIZE = 10;

/**
 * 获取能力趋势（含进化建议）。
 *
 * 调用此方法会自动记录当前评分到 DB（用于趋势判断和重启恢复）。
 */
export function getCompetenceTrend(): CompetenceTrend {
  const current = evaluateCompetence();

  // 持久化到 DB（替代内存中的 scoreHistory）
  try {
    db.insert(agentCompetenceHistory)
      .values({
        overall: current.overall,
        toolSuccess: current.toolSuccess,
        userSatisfaction: current.userSatisfaction,
        selfHealRate: current.selfHealRate,
        compactionRobustness: current.compactionRobustness,
        independence: current.independence,
        sampleSize: current.sampleSize,
      })
      .run();
  } catch {
    // 写入失败不影响趋势计算
  }

  // 从 DB 读取最近 3 条用于下降判断
  let declining = false;
  try {
    const recentRows = db
      .select({
        overall: agentCompetenceHistory.overall,
      })
      .from(agentCompetenceHistory)
      .orderBy(desc(agentCompetenceHistory.createdAt))
      .limit(3)
      .all();
    if (recentRows.length >= 3) {
      declining =
        recentRows[2]!.overall > recentRows[1]!.overall &&
        recentRows[1]!.overall > recentRows[0]!.overall;
    }
  } catch {
    // 读取失败不阻断
  }

  const streak = getLowConfidenceStreak();
  const pairs = fallbackPairCount();

  // 进化建议（对齐 EVO 规划书触发条件）
  let shouldEvolve = false;
  let evolveReason = "";
  if (pairs >= 50) {
    shouldEvolve = true;
    evolveReason = `兜底数据积累 ${pairs} 条（≥50）`;
  } else if (streak >= 5) {
    shouldEvolve = true;
    evolveReason = `连续 ${streak} 次低置信度（≥5）`;
  } else if (declining && current.overall < 0.4) {
    shouldEvolve = true;
    evolveReason = `能力持续下降（当前 ${(current.overall * 100).toFixed(0)}%）`;
  }

  return {
    current,
    declining,
    lowConfidenceStreak: streak,
    fallbackPairs: pairs,
    shouldEvolve,
    evolveReason,
  };
}

/** 获取评分历史（从 DB 读取最近 N 条）。 */
export function getCompetenceHistory(limit = SCORE_HISTORY_SIZE): CompetenceScore[] {
  try {
    return db
      .select({
        overall: agentCompetenceHistory.overall,
        toolSuccess: agentCompetenceHistory.toolSuccess,
        userSatisfaction: agentCompetenceHistory.userSatisfaction,
        selfHealRate: agentCompetenceHistory.selfHealRate,
        compactionRobustness: agentCompetenceHistory.compactionRobustness,
        independence: agentCompetenceHistory.independence,
        sampleSize: agentCompetenceHistory.sampleSize,
        evaluatedAt: agentCompetenceHistory.createdAt,
      })
      .from(agentCompetenceHistory)
      .orderBy(desc(agentCompetenceHistory.createdAt))
      .limit(limit)
      .all()
      .map((row) => ({
        overall: row.overall,
        toolSuccess: row.toolSuccess,
        userSatisfaction: row.userSatisfaction,
        selfHealRate: row.selfHealRate ?? 0,
        compactionRobustness: row.compactionRobustness ?? 0,
        independence: row.independence,
        evaluatedAt: row.evaluatedAt ?? Date.now(),
        sampleSize: row.sampleSize ?? 0,
      }));
  } catch {
    return [];
  }
}
