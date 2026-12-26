/**
 * 记忆固化参数自适应 — 规则模型
 *
 * 替代 memory-evolution.ts 的固定 FIRE_THRESHOLD=5 / REFRACTORY_MS=3_600_000。
 *
 * 核心思路：记忆权重突破阈值才固化为「本能」，固化后进入不应期。不同记忆库规模下最优值不同：
 * - 记忆多 → 高阈值（不要太多本能）+ 长不应期（更长的保护期）
 * - 记忆少 → 低阈值（积极固化）+ 短不应期（快速进入衰减）
 * - 已固化多 → 提高阈值（已经有足够本能）
 *
 * 纯函数（每次演化调用一次，无需缓存）。
 */

/** 默认值（向后兼容的基线）。 */
export const DEFAULT_FIRE_THRESHOLD = 5;
export const DEFAULT_REFRACTORY_MS = 3_600_000;

/** 钳位区间。 */
const MIN_THRESHOLD = 3;
const MAX_THRESHOLD = 10;
const MIN_REFRACTORY = 15 * 60 * 1000;
const MAX_REFRACTORY = 6 * 60 * 60 * 1000;

export interface MemoryCrystallizeParams {
  fireThreshold: number;
  refractoryMs: number;
}

/**
 * 获取自适应记忆固化参数。
 *
 * @param totalMemories 记忆总数
 * @param instinctCount 已固化记忆数
 */
export function getMemoryCrystallizeParams(
  totalMemories: number,
  instinctCount: number,
): MemoryCrystallizeParams {
  let fireThreshold = DEFAULT_FIRE_THRESHOLD;
  let refractoryMs = DEFAULT_REFRACTORY_MS;

  // 记忆多（>500）→ 高阈值 + 长不应期
  if (totalMemories > 500) {
    fireThreshold = 7;
    refractoryMs = 2 * 60 * 60 * 1000;
  }
  // 记忆少（<50）→ 低阈值 + 短不应期
  if (totalMemories < 50) {
    fireThreshold = 4;
    refractoryMs = 30 * 60 * 1000;
  }
  // 已固化多（>20）→ 提高阈值（已经有足够本能）
  if (instinctCount > 20) {
    fireThreshold = Math.max(fireThreshold, 6);
  }

  // 钳位
  fireThreshold = Math.min(MAX_THRESHOLD, Math.max(MIN_THRESHOLD, Math.round(fireThreshold)));
  refractoryMs = Math.min(MAX_REFRACTORY, Math.max(MIN_REFRACTORY, refractoryMs));

  return { fireThreshold, refractoryMs };
}
