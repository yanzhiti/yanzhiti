/**
 * 提示变异冷却自适应 — 规则模型
 *
 * 替代 agent-prompt-evo.ts 的固定 MUTATION_COOLDOWN_MS = 7天。
 *
 * 变异冷却间隔。变异次数多（进化活跃）→ 缩短冷却（加速进化）；
 * 变异次数少 → 拉长冷却（保守，避免频繁打扰）。
 *
 * 返回毫秒，钳位 [1天, 30天]。
 * 纯函数（每次进化调用一次，无需缓存）。
 */

const DAY = 24 * 60 * 60 * 1000;

/** 默认冷却毫秒（向后兼容的基线）。 */
export const DEFAULT_MUTATION_COOLDOWN_MS = 7 * DAY;

/**
 * 获取自适应变异冷却。
 *
 * @param totalMutations 历史变异次数
 */
export function getMutationCooldownMs(totalMutations: number): number {
  let ms = DEFAULT_MUTATION_COOLDOWN_MS;

  if (totalMutations > 10) {
    ms = Math.min(ms, 3 * DAY);
  }
  if (totalMutations > 20) {
    ms = Math.min(ms, 2 * DAY);
  }

  if (totalMutations < 3) {
    ms = Math.max(ms, 14 * DAY);
  }

  return Math.max(DAY, Math.min(30 * DAY, Math.round(ms)));
}
