/**
 * 模型105：diff 截断字符预算检测器（规则模型）
 *
 * 替代 agent.ts reviewContextFor 的固定 MAX_DIFF_CHARS=12_000。
 *
 * diff 预算取决于改动文件数：
 * - 文件少 → 默认预算（够看完整 diff）
 * - 文件多 → 适当放大（让每个文件至少露一点 diff）
 * - 文件很多 → 封顶（文件列表本身已占大量上下文）
 */

const BASE = 12_000;
const CAP = 20_000;

export function detectDiffCharBudget(fileCount: number): number {
  if (fileCount <= 3) return BASE;
  if (fileCount <= 10) return 16_000;
  if (fileCount <= 20) return 18_000;
  return CAP;
}
