/**
 * 记忆嵌入批量上限自适应 — 规则模型
 *
 * 替代 memory.ts 的固定 EMBED_BATCH_LIMIT = 200。
 *
 * 单次维护最多补多少条向量。记忆库大 → 加大批量（更快追上）；
 * 记忆库小 → 保持默认（没必要一次补太多）。
 *
 * 返回整数，钳位 [50, 500]。
 * 纯函数（每次维护调用一次，无需缓存）。
 */

/** 默认批量上限（向后兼容的基线）。 */
export const DEFAULT_EMBED_BATCH_LIMIT = 200;

/**
 * 获取自适应嵌入批量上限。
 *
 * @param memoryCount 记忆总数
 */
export function getEmbedBatchLimit(memoryCount: number): number {
  let limit = DEFAULT_EMBED_BATCH_LIMIT;

  if (memoryCount > 500) {
    limit = Math.max(limit, 300);
  }
  if (memoryCount > 1000) {
    limit = Math.max(limit, 400);
  }

  return Math.max(50, Math.min(500, Math.round(limit)));
}
