/**
 * 镜像探测TTL自适应 — 规则模型
 *
 * 替代 mirror-download.ts 的固定 PROBE_TTL_MS = 3min。
 *
 * 直连可达性探测的缓存时长。缓存的源越多 → 越积极延长TTL（摊销探测成本）。
 *
 * 返回毫秒，钳位 [60s, 15min]。
 * 纯函数（每次探测调用一次，无需缓存）。
 */

const MIN = 60_000;

/** 默认探测TTL（向后兼容的基线）。 */
export const DEFAULT_PROBE_TTL_MS = 3 * MIN;

/**
 * 获取自适应探测TTL。
 *
 * @param cacheSize 当前缓存条目数
 */
export function getProbeTtlMs(cacheSize: number): number {
  let ms = DEFAULT_PROBE_TTL_MS;

  if (cacheSize > 10) {
    ms = Math.max(ms, 5 * MIN);
  }
  if (cacheSize > 20) {
    ms = Math.max(ms, 10 * MIN);
  }

  return Math.max(MIN, Math.min(15 * MIN, Math.round(ms)));
}
