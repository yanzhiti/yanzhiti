/**
 * 低置信度连续触发阈值自适应 — 规则模型 + TTL 缓存
 *
 * 替代 agent-adaptive-switch.ts 的固定 LOW_CONFIDENCE_STREAK = 5。
 *
 * 核心思路：连续低置信度多少次才触发进化。不同系统状态下最优阈值不同：
 * - 能力已经很低 → 尽快触发（阈值小，不必再等）
 * - 能力高且稳定 → 耐心等待（阈值大，可能是偶发波动）
 * - 能力在下降 → 较快触发（确认下行趋势）
 * - 回退对已很多 → 尽快触发（系统性问题）
 * - 工具成功率低 → 较快触发（工具在失败）
 * - 工具成功率高 → 耐心等待（本地表现好）
 *
 * 返回整数阈值，钳位 [2, 10]。
 * 性能：5 分钟 TTL 缓存，避免在 trackConfidenceStreak 热路径中查库。
 */

import { evaluateCompetence, getCompetenceTrend } from "./agent-competence";
import { feedbackStats } from "./agent-feedback";
import { fallbackPairCount } from "./agent-adaptive-switch";

/** 默认连续低置信度阈值（向后兼容的基线）。 */
export const DEFAULT_LOW_CONFIDENCE_STREAK = 5;

const CACHE_TTL = 5 * 60 * 1000;
let cached: { threshold: number; at: number } | null = null;

function computeStreakThreshold(): number {
  try {
    const competence = evaluateCompetence();
    const trend = getCompetenceTrend();
    const pairs = fallbackPairCount();
    const stats = feedbackStats();

    let threshold = DEFAULT_LOW_CONFIDENCE_STREAK;

    // 能力已经很低 → 尽快触发，不必再等
    if (competence.overall < 0.3) {
      threshold = Math.min(threshold, 3);
    }

    // 能力高且不下降 → 耐心等待，可能是偶发波动
    if (competence.overall >= 0.7 && !trend.declining) {
      threshold = Math.max(threshold, 7);
    }

    // 能力在下降 → 较快触发（确认下行趋势）
    if (trend.declining) {
      threshold = Math.min(threshold, 4);
    }

    // 回退对已很多 → 系统性问题，尽快触发
    if (pairs > 50) {
      threshold = Math.min(threshold, 3);
    }

    // 回退对很少（有数据但不足）→ 证据不够，耐心等待
    if (pairs > 0 && pairs < 10) {
      threshold = Math.max(threshold, 6);
    }

    // 工具成功率低 → 工具在失败，较快触发
    if (stats.total >= 10) {
      const toolSuccessRate = 1 - stats.toolFailures / stats.total;
      if (toolSuccessRate < 0.5) {
        threshold = Math.min(threshold, 4);
      }
      // 工具成功率高 → 本地表现好，耐心等待
      if (toolSuccessRate > 0.8) {
        threshold = Math.max(threshold, 6);
      }
    }

    // 钳位到 [2, 10] 并取整
    return Math.max(2, Math.min(10, Math.round(threshold)));
  } catch {
    return DEFAULT_LOW_CONFIDENCE_STREAK;
  }
}

/**
 * 获取自适应连续低置信度阈值（带 5 分钟 TTL 缓存）。
 */
export function getLowConfidenceStreakThreshold(): number {
  const now = Date.now();
  if (cached && now - cached.at < CACHE_TTL) return cached.threshold;
  const threshold = computeStreakThreshold();
  cached = { threshold, at: now };
  return threshold;
}

/** 强制刷新缓存（测试用）。 */
export function invalidateLowConfidenceStreakCache(): void {
  cached = null;
}
