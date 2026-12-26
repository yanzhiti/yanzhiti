/**
 * KB摄入并发数自适应 — 规则模型
 *
 * 替代 kb-ingest.ts 的固定 MAX_CONCURRENCY = 2。
 *
 * 知识库文档摄入作业队列的最大并发数。CPU核多 + 队列长 → 提高并发；
 * 单核或队列空 → 保持默认。
 *
 * 返回整数，钳位 [1, 6]。
 * 纯函数（每次泵调用时计算，无需缓存）。
 */

/** 默认并发数（向后兼容的基线）。 */
export const DEFAULT_KB_MAX_CONCURRENCY = 2;

/**
 * 获取自适应KB摄入并发数。
 *
 * @param cpuCount 可用CPU核数
 * @param queuedCount 当前排队作业数
 */
export function getKbMaxConcurrency(cpuCount: number, queuedCount: number): number {
  let concurrency = DEFAULT_KB_MAX_CONCURRENCY;

  if (cpuCount > 4) {
    concurrency = Math.max(concurrency, 3);
  }
  if (cpuCount > 8) {
    concurrency = Math.max(concurrency, 4);
  }

  if (queuedCount > 10 && cpuCount > 2) {
    concurrency = Math.max(concurrency, 3);
  }
  if (queuedCount > 20 && cpuCount > 4) {
    concurrency = Math.max(concurrency, 4);
  }

  return Math.max(1, Math.min(6, Math.round(concurrency)));
}
