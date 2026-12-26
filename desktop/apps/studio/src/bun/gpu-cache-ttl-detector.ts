/**
 * 模型54：GPU监控缓存TTL自适应（规则模型，纯函数）。
 *
 * 替代 gpu-monitor.ts 固定 CACHE_TTL=2000。
 *
 * 特征：avgUtilization（GPU 平均利用率百分比，null 表示无数据）。
 *
 * 规则：
 * - 高利用率(>80%)→1s（新鲜数据重要，GPU 在忙）
 * - 中利用率(20-80%)→2s（默认）
 * - 低利用率(<20%)→5s（GPU 空闲，省 subprocess 调用）
 * - 无数据(null)→2s（默认）
 */

/**
 * 根据GPU平均利用率返回自适应缓存TTL。
 *
 * @param avgUtilization GPU 平均利用率百分比（0-100），null 表示无数据
 * @returns 缓存TTL（毫秒）
 */
export function getGpuCacheTtl(avgUtilization: number | null): number {
  if (avgUtilization == null) return 2000;
  if (avgUtilization > 80) return 1000;
  if (avgUtilization < 20) return 5000;
  return 2000;
}
