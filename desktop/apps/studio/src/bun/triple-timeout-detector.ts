/**
 * 模型111：三元组抽取超时检测器（规则模型）
 *
 * 替代 kb-triples.ts 的固定 TRIPLE_TIMEOUT_MS=60_000。
 *
 * 超时取决于批量大小（一次送多少块给 LLM）：
 * - 1 块：30s（单块快速）
 * - 2-3 块：60s（默认）
 * - 4+ 块：90s（多块需要更多时间）
 */

export function detectTripleTimeout(batchSize: number): number {
  if (batchSize <= 1) return 30_000;
  if (batchSize <= 3) return 60_000;
  return 90_000;
}
