/**
 * 三元组批大小自适应 — 规则模型
 *
 * 替代 kb-triples.ts 的固定 TRIPLE_BATCH_SIZE = 4。
 *
 * 单次 LLM 调用送几个分块做三元组抽取。分块多 → 略加大批量（摊销调用开销），
 * 但受 token 上限约束不能太大。
 *
 * 返回整数，钳位 [2, 8]。
 * 纯函数（每篇文档抽取一次，无需缓存）。
 */

/** 默认批大小（向后兼容的基线）。 */
export const DEFAULT_TRIPLE_BATCH_SIZE = 4;

/**
 * 获取自适应三元组批大小。
 *
 * @param chunkCount 文档总分块数
 */
export function getTripleBatchSize(chunkCount: number): number {
  let size = DEFAULT_TRIPLE_BATCH_SIZE;

  if (chunkCount > 50) {
    size = Math.max(size, 5);
  }
  if (chunkCount > 100) {
    size = Math.max(size, 6);
  }

  return Math.max(2, Math.min(8, Math.round(size)));
}
