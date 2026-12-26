/**
 * 命令风险判定缓存 TTL 自适应 — 规则模型
 *
 * 替代 agent-command-risk.ts 的固定 CACHE_TTL_MS=60_000。
 *
 * 核心思路：风险判定结果的指纹缓存有效期。不同缓存负载下最优值不同：
 * - 缓存条目多 → 长 TTL（已经积累很多判定，延长有效期减少频繁判定）
 * - 缓存条目少 → 短 TTL（缓存还没建立起来，更频繁判定收集数据）
 *
 * 纯函数（每次缓存查询调用一次1次，无需缓存）。
 */

/** 默认值（向后兼容的基线）。 */
export const DEFAULT_CACHE_TTL_MS = 60_000;

/** 钳位区间。 */
const MIN_TTL = 10_000;
const MAX_TTL = 300_000;

/**
 * 获取自适应缓存 TTL。
 *
 * @param cacheSize 当前缓存条目数
 */
export function getCacheTtlMs(cacheSize: number): number {
  let ttl = DEFAULT_CACHE_TTL_MS;

  // 缓存条目多（>100）→ 长 TTL（减少频繁判定）
  if (cacheSize > 100) {
    ttl = 120_000;
  }
  // 缓存条目少（<10）→ 短 TTL（更频繁判定收集数据）
  if (cacheSize < 10) {
    ttl = 30_000;
  }

  // 钳位
  return Math.min(MAX_TTL, Math.max(MIN_TTL, ttl));
}
