/**
 * 模型55：镜像下载并行上限自适应（规则模型，纯函数）。
 *
 * 替代 mirror-download.ts 固定 MAX_PARALLEL=2。
 *
 * 特征：sourceCount（可用镜像源数量）。
 *
 * 规则：
 * - 1个源→1（没有对冲的必要）
 * - 2-3个源→2（默认对冲）
 * - 4+个源→3（更多选择，但不超过3避免摊薄带宽）
 */

/**
 * 根据可用镜像源数量返回自适应并行上限。
 *
 * @param sourceCount 可用镜像源数量
 * @returns 并行上限
 */
export function getMirrorMaxParallel(sourceCount: number): number {
  if (sourceCount <= 1) return 1;
  if (sourceCount >= 4) return 3;
  return 2;
}
