/**
 * 记忆候选池大小自适应 — 规则模型
 *
 * 替代 memory.ts 的固定 CANDIDATE_POOL = 40。
 *
 * 记忆检索的候选池控制 BM25 / 向量 / 哈希三通道各取多少条参与 RRF 融合。
 * - 记忆总量大 → 加大池（更多候选可选，提升召回率）
 * - 记忆总量小 → 缩小池（没必要从 40 条里取 40）
 * - 查询复杂（长/多词） → 加大池
 * - 查询简单（短/单词） → 缩小池
 *
 * 返回整数，钳位 [10, 120]。
 * 纯函数（每次检索调用一次，无需缓存）。
 */

/** 默认候选池大小（向后兼容的基线）。 */
export const DEFAULT_MEMORY_POOL = 40;

/**
 * 获取自适应记忆候选池大小。
 *
 * @param queryLength 查询字符串长度
 * @param wordCount 查询词数
 * @param memoryCount 候选记忆总数
 */
export function getMemoryPool(queryLength: number, wordCount: number, memoryCount: number): number {
  let pool = DEFAULT_MEMORY_POOL;

  if (memoryCount > 500) {
    pool = Math.max(pool, 60);
  }
  if (memoryCount > 1000) {
    pool = Math.max(pool, 80);
  }

  if (memoryCount < 50) {
    pool = Math.min(pool, 25);
  }
  if (memoryCount < 20) {
    pool = Math.min(pool, 15);
  }

  if (queryLength > 30 || wordCount > 8) {
    pool = Math.max(pool, 55);
  }

  if (queryLength < 5 || wordCount <= 1) {
    pool = Math.min(pool, 25);
  }

  return Math.max(10, Math.min(120, Math.round(pool)));
}
