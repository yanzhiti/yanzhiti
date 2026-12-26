/**
 * 模型69：日志内存缓冲上限自适应检测器
 *
 * 日志内存环形缓冲用于快速查询（不读文件）。高活动系统产生大量日志，
 * 固定 2000 上限会频繁驱逐旧条目，导致 `yanzhiti logs` 查不到更早的记录。
 * 缓冲满时有机扩容，直到硬上限 5000。
 *
 * 特征：currentLength = memory.length（当前缓冲条目数）
 * 规则模型（纯函数专家规则，零依赖）：
 *   currentLength < 2000 → 2000（默认）
 *   currentLength ≥ 2000 → 3000
 *   currentLength ≥ 3000 → 4000
 *   currentLength ≥ 4000 → 5000（硬上限）
 */
export function detectMaxMemoryEntries(currentLength: number): number {
  if (currentLength >= 4000) return 5000;
  if (currentLength >= 3000) return 4000;
  if (currentLength >= 2000) return 3000;
  return 2000;
}
