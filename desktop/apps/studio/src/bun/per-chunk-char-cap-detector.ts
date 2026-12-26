/**
 * 模型104：单条证据字符上限检测器（规则模型）
 *
 * 替代 kb-verify.ts 的固定 PER_CHUNK_CHAR_CAP=800。
 *
 * 每条证据的字符上限取决于引用数：
 * - 引用多 → 每条短（总预算有限，分摊给更多条目）
 * - 引用少 → 每条长（充分利用预算）
 */

const BASE = 800;

export function detectPerChunkCharCap(citationCount: number): number {
  if (citationCount > 30) return 400;
  if (citationCount > 20) return 600;
  if (citationCount < 5) return 1500;
  return BASE;
}
