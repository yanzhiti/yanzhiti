/**
 * 回退冷却时间自适应 — 规则模型 + TTL 缓存
 *
 * 替代 agent-adaptive-switch.ts 的固定 FALLBACK_COOLDOWN_MS = 60_000。
 *
 * 核心思路：两次回退记录之间的最小间隔。不同状态下最优值不同：
 * - 回退对已很多 → 不必每条都记，加长冷却（减少 DB 压力）
 * - 回退对很少 → 尽量多记，缩短冷却（收集训练数据）
 * - 能力低 → 回退是预期的，加长冷却（别刷屏）
 * - 能力高 → 回退是稀有事件，缩短冷却（每条都值得记）
 * - 反馈量大 → 系统繁忙，加长冷却（控制 DB 写入）
 *
 * 返回毫秒数，钳位 [15s, 5min]。
 * 性能：5 分钟 TTL 缓存，避免在 recordFallbackPair 热路径中查库。
 */

import { evaluateCompetence } from "./agent-competence";
import { feedbackStats } from "./agent-feedback";
import { fallbackPairCount } from "./agent-adaptive-switch";

/** 默认回退冷却时间（向后兼容的基线）。 */
export const DEFAULT_FALLBACK_COOLDOWN_MS = 60_000;

const CACHE_TTL = 5 * 60 * 1000;
let cached: { cooldown: number; at: number } | null = null;

function computeCooldown(): number {
  try {
    const competence = evaluateCompetence();
    const pairs = fallbackPairCount();
    const stats = feedbackStats();

    let cooldown = DEFAULT_FALLBACK_COOLDOWN_MS;

    // 回退对已很多 → 不必每条都记
    if (pairs > 100) {
      cooldown = Math.max(cooldown, 120_000);
    }

    // 回退对很少 → 尽量多记
    if (pairs < 10) {
      cooldown = Math.min(cooldown, 30_000);
    }

    // 能力低 → 回退是预期的，别刷屏
    if (competence.overall < 0.3) {
      cooldown = Math.max(cooldown, 90_000);
    }

    // 能力高 → 回退是稀有事件，每条都值得记
    if (competence.overall >= 0.7) {
      cooldown = Math.min(cooldown, 30_000);
    }

    // 反馈量大 → 系统繁忙，控制 DB 写入
    if (stats.total > 500) {
      cooldown = Math.max(cooldown, 90_000);
    }

    // 钳位到 [15s, 5min]
    return Math.max(15_000, Math.min(300_000, Math.round(cooldown)));
  } catch {
    return DEFAULT_FALLBACK_COOLDOWN_MS;
  }
}

/**
 * 获取自适应回退冷却时间（带 5 分钟 TTL 缓存）。
 */
export function getFallbackCooldownMs(): number {
  const now = Date.now();
  if (cached && now - cached.at < CACHE_TTL) return cached.cooldown;
  const cooldown = computeCooldown();
  cached = { cooldown, at: now };
  return cooldown;
}

/** 强制刷新缓存（测试用）。 */
export function invalidateFallbackCooldownCache(): void {
  cached = null;
}
