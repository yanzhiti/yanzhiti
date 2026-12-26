/**
 * 重排池大小自适应 — 规则模型
 *
 * 替代 knowledge.ts 的固定 RERANK_POOL = 24。
 *
 * 核心思路：RRF 融合后取多少条交给重排模型二次打分。不同场景下最优值不同：
 * - KB 很大 → 加大重排池（更多候选值得重排）
 * - KB 很小 → 缩小重排池（没必要重排太多）
 * - 查询复杂 → 加大重排池（更多可能的匹配）
 * - 查询简单 → 缩小重排池（少量候选就够）
 *
 * 返回整数，钳位 [6, 60]。
 * 纯函数（每次检索调用一次，无需缓存）。
 */

/** 默认重排池大小（向后兼容的基线）。 */
export const DEFAULT_RERANK_POOL = 24;

/**
 * 获取自适应重排池大小。
 *
 * @param queryLength 查询字符串长度
 * @param wordCount 查询词数
 * @param chunkCount KB 总 chunk 数
 */
export function getRerankPool(queryLength: number, wordCount: number, chunkCount: number): number {
  let pool = DEFAULT_RERANK_POOL;

  // KB 很大 → 加大重排池
  if (chunkCount > 1000) {
    pool = Math.max(pool, 40);
  }

  // KB 很小 → 缩小重排池
  if (chunkCount < 100) {
    pool = Math.min(pool, 12);
  }

  // 查询复杂 → 加大重排池
  if (queryLength > 20 || wordCount > 10) {
    pool = Math.max(pool, 36);
  }

  // 查询简单 → 缩小重排池
  if (queryLength < 5 || wordCount <= 1) {
    pool = Math.min(pool, 12);
  }

  // 钳位到 [6, 60] 并取整
  return Math.max(6, Math.min(60, Math.round(pool)));
}
