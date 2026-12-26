/**
 * 模型112：记忆图谱抽取超时检测器（规则模型）
 *
 * 替代 agent-memory-graph.ts 的固定 EXTRACT_TIMEOUT_MS=30_000。
 *
 * 超时取决于记忆文本长度：
 * - 短记忆（<500字）：20s
 * - 中等（<2000字）：30s（默认）
 * - 长记忆（<5000字）：45s
 * - 很长（≥5000字）：60s
 */

export function detectMemoryGraphExtractTimeout(contentLength: number): number {
  if (contentLength < 500) return 20_000;
  if (contentLength < 2_000) return 30_000;
  if (contentLength < 5_000) return 45_000;
  return 60_000;
}
