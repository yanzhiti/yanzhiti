/**
 * 置信度阈值自适应 — 规则模型 + TTL 缓存
 *
 * 替代 agent-adaptive-switch.ts 的固定 CONFIDENCE_THRESHOLD = 0.35。
 *
 * 核心思路：阈值控制何时回退云端。不同系统状态下最优阈值不同：
 * - 能力高且稳定 → 降低阈值（信任本地模型，减少回退成本）
 * - 能力低或下降 → 提高阈值（更积极回退，保证质量）
 * - 回退对多 → 提高阈值（更选择性回退，控制成本）
 * - 工具成功率高 → 降低阈值（本地表现好）
 * - 连续低置信度长 → 提高阈值（出问题了，更积极回退）
 *
 * 性能：5 分钟 TTL 缓存，避免在 shouldFallback 热路径中查库。
 */

import { evaluateCompetence, getCompetenceTrend } from "./agent-competence";
import { feedbackStats } from "./agent-feedback";
import { fallbackPairCount, getLowConfidenceStreak } from "./agent-adaptive-switch";

/** 默认置信度阈值（向后兼容的基线）。 */
export const DEFAULT_CONFIDENCE_THRESHOLD = 0.35;

const CACHE_TTL = 5 * 60 * 1000;
let cached: { threshold: number; at: number } | null = null;

function computeThreshold(): number {
  try {
    const competence = evaluateCompetence();
    const trend = getCompetenceTrend();
    const pairs = fallbackPairCount();
    const streak = getLowConfidenceStreak();
    const stats = feedbackStats();

    let threshold = DEFAULT_CONFIDENCE_THRESHOLD;

    // 能力高且不下降 → 信任本地
    if (competence.overall >= 0.7 && !trend.declining) {
      threshold = Math.min(threshold, 0.25);
    }

    // 能力低 → 更积极回退
    if (competence.overall < 0.4) {
      threshold = Math.max(threshold, 0.45);
    }

    // 能力下降 → 谨慎
    if (trend.declining) {
      threshold = Math.max(threshold, 0.4);
    }

    // 回退对多 → 更选择性回退（控制成本）
    if (pairs > 50) {
      threshold = Math.min(Math.max(threshold + 0.05, 0.25), 0.5);
    }

    // 工具成功率高 → 本地表现好，降低阈值
    if (stats.total >= 10) {
      const toolSuccessRate = 1 - stats.toolFailures / stats.total;
      if (toolSuccessRate > 0.8) {
        threshold = Math.max(threshold - 0.05, 0.2);
      }
    }

    // 连续低置信度长 → 出问题了
    if (streak > 10) {
      threshold = Math.max(threshold, 0.4);
    }

    // 钳位
    return Math.max(0.2, Math.min(0.5, threshold));
  } catch {
    return DEFAULT_CONFIDENCE_THRESHOLD;
  }
}

/**
 * 获取自适应置信度阈值（带 5 分钟 TTL 缓存）。
 */
export function getConfidenceThreshold(): number {
  const now = Date.now();
  if (cached && now - cached.at < CACHE_TTL) return cached.threshold;
  const threshold = computeThreshold();
  cached = { threshold, at: now };
  return threshold;
}

/** 强制刷新缓存（测试用）。 */
export function invalidateConfidenceThresholdCache(): void {
  cached = null;
}
