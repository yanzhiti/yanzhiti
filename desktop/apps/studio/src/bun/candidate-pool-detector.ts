/**
 * 候选池大小自适应 — 规则模型
 *
 * 替代 knowledge.ts 的固定 CANDIDATE_POOL = 50。
 *
 * 核心思路：单库检索时关键词和向量各取多少条候选。不同场景下最优值不同：
 * - KB 很大 → 加大池（更多候选可选，提升召回率）
 * - KB 很小 → 缩小池（没必要从 100 条里取 50）
 * - 查询复杂（长/多词） → 加大池（更多可能的匹配）
 * - 查询简单（短/单词） → 缩小池（少量候选就够）
 *
 * 返回整数，钳位 [10, 100]。
 * 纯函数（每次检索调用一次，无需缓存）。
 */

/** 默认候选池大小（向后兼容的基线）。 */
export const DEFAULT_CANDIDATE_POOL = 50;

/**
 * 获取自适应候选池大小。
 *
 * @param queryLength 查询字符串长度
 * @param wordCount 查询词数
 * @param chunkCount KB 总 chunk 数
 */
export function getCandidatePool(
  queryLength: number,
  wordCount: number,
  chunkCount: number,
): number {
  let pool = DEFAULT_CANDIDATE_POOL;

  // KB 很大 → 加大池
  if (chunkCount > 1000) {
    pool = Math.max(pool, 80);
  }

  // KB 很小 → 缩小池
  if (chunkCount < 100) {
    pool = Math.min(pool, 30);
  }

  // 查询复杂 → 加大池
  if (queryLength > 20 || wordCount > 10) {
    pool = Math.max(pool, 70);
  }

  // 查询简单 → 缩小池
  if (queryLength < 5 || wordCount <= 1) {
    pool = Math.min(pool, 30);
  }

  // 钳位到 [10, 100] 并取整
  return Math.max(10, Math.min(100, Math.round(pool)));
}
