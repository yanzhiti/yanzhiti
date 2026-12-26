/**
 * 空回合提醒阈值自适应 — 规则模型 + TTL 缓存
 *
 * 替代 agent-retry.ts 的固定 MAX_EMPTY_TURN_NUDGES = 2。
 *
 * 核心思路：空回合（模型既没正文也没工具调用）最多提醒几次。不同状态下最优值不同：
 * - 能力高且稳定 → 耐心提醒（3次，偶发空回合多半能恢复）
 * - 能力低或下降 → 少提醒（1次，别浪费用户时间）
 * - 工具成功率高 → 耐心提醒（工具正常，模型只是走神）
 * - 工具成功率低 → 少提醒（模型在挣扎，再提醒也是空）
 *
 * 返回整数阈值，钳位 [1, 3]。
 * 性能：5 分钟 TTL 缓存，避免在 agent 主循环热路径中查库。
 */

import { evaluateCompetence, getCompetenceTrend } from "./agent-competence";
import { feedbackStats } from "./agent-feedback";

/** 默认空回合提醒阈值（向后兼容的基线）。 */
export const DEFAULT_MAX_EMPTY_TURN_NUDGES = 2;

const CACHE_TTL = 5 * 60 * 1000;
let cached: { threshold: number; at: number } | null = null;

function computeNudgeThreshold(): number {
  try {
    const competence = evaluateCompetence();
    const trend = getCompetenceTrend();
    const stats = feedbackStats();

    let threshold = DEFAULT_MAX_EMPTY_TURN_NUDGES;

    // 能力高且不下降 → 耐心提醒
    if (competence.overall >= 0.7 && !trend.declining) {
      threshold = Math.max(threshold, 3);
    }

    // 能力低 → 少提醒，别浪费用户时间
    if (competence.overall < 0.3) {
      threshold = Math.min(threshold, 1);
    }

    // 能力在下降 → 少提醒
    if (trend.declining) {
      threshold = Math.min(threshold, 1);
    }

    // 样本足够时看工具成功率
    if (stats.total >= 10) {
      const toolSuccessRate = 1 - stats.toolFailures / stats.total;
      // 工具成功率高 → 模型只是走神，耐心提醒
      if (toolSuccessRate > 0.8) {
        threshold = Math.max(threshold, 3);
      }
      // 工具成功率低 → 模型在挣扎，少提醒
      if (toolSuccessRate < 0.5) {
        threshold = Math.min(threshold, 1);
      }
    }

    // 钳位到 [1, 3] 并取整
    return Math.max(1, Math.min(3, Math.round(threshold)));
  } catch {
    return DEFAULT_MAX_EMPTY_TURN_NUDGES;
  }
}

/**
 * 获取自适应空回合提醒阈值（带 5 分钟 TTL 缓存）。
 */
export function getMaxEmptyTurnNudges(): number {
  const now = Date.now();
  if (cached && now - cached.at < CACHE_TTL) return cached.threshold;
  const threshold = computeNudgeThreshold();
  cached = { threshold, at: now };
  return threshold;
}

/** 强制刷新缓存（测试用）。 */
export function invalidateEmptyTurnNudgeCache(): void {
  cached = null;
}
