/**
 * 周期进化间隔自适应 — 规则模型 + TTL 缓存
 *
 * 替代 agent-evolution-strategy.ts 的固定 PERIODIC_EVOLUTION_INTERVAL_MS = 24h。
 *
 * 核心思路：多久触发一次周期进化。不同状态下最优间隔不同：
 * - 能力低或下降 → 缩短间隔（系统在挣扎，尽快进化修复）
 * - 能力高且稳定 → 拉长间隔（系统稳定，节省资源）
 * - 回退对很多 → 缩短间隔（有大量数据可学）
 * - 回退对很少 → 拉长间隔（数据不足，进化也没素材）
 *
 * 返回毫秒数，钳位 [1h, 48h]。
 * 性能：5 分钟 TTL 缓存，避免在策略生成路径中查库。
 */

import { evaluateCompetence, getCompetenceTrend } from "./agent-competence";
import { fallbackPairCount } from "./agent-adaptive-switch";

/** 默认周期进化间隔（向后兼容的基线）。 */
export const DEFAULT_PERIODIC_EVOLUTION_INTERVAL_MS = 24 * 60 * 60 * 1000;

const CACHE_TTL = 5 * 60 * 1000;
let cached: { interval: number; at: number } | null = null;

function computeInterval(): number {
  try {
    const competence = evaluateCompetence();
    const trend = getCompetenceTrend();
    const pairs = fallbackPairCount();

    let interval = DEFAULT_PERIODIC_EVOLUTION_INTERVAL_MS;

    // 能力低 → 缩短间隔，尽快进化修复
    if (competence.overall < 0.3) {
      interval = Math.min(interval, 6 * 60 * 60 * 1000);
    }

    // 能力高且不下降 → 拉长间隔，节省资源
    if (competence.overall >= 0.7 && !trend.declining) {
      interval = Math.max(interval, 48 * 60 * 60 * 1000);
    }

    // 能力在下降 → 缩短间隔，尽快修复
    if (trend.declining) {
      interval = Math.min(interval, 12 * 60 * 60 * 1000);
    }

    // 回退对很多 → 有大量数据可学，缩短间隔
    if (pairs > 50) {
      interval = Math.min(interval, 12 * 60 * 60 * 1000);
    }

    // 回退对很少 → 数据不足，拉长间隔
    if (pairs > 0 && pairs < 10) {
      interval = Math.max(interval, 48 * 60 * 60 * 1000);
    }

    // 钳位到 [1h, 48h]
    return Math.max(3600000, Math.min(172800000, Math.round(interval)));
  } catch {
    return DEFAULT_PERIODIC_EVOLUTION_INTERVAL_MS;
  }
}

/**
 * 获取自适应周期进化间隔（带 5 分钟 TTL 缓存）。
 */
export function getPeriodicEvolutionInterval(): number {
  const now = Date.now();
  if (cached && now - cached.at < CACHE_TTL) return cached.interval;
  const interval = computeInterval();
  cached = { interval, at: now };
  return interval;
}

/** 强制刷新缓存（测试用）。 */
export function invalidatePeriodicEvolutionIntervalCache(): void {
  cached = null;
}
