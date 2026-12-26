/**
 * 模型74：路由指纹缓存参数自适应检测器
 *
 * 工具路由指纹缓存和 JEV 指纹缓存。TTL 随缓存条目增多而延长（任务多样时
 * 重复评估开销大）；MAX 随工作集有机扩容。永不低于默认值（只向上调整）。
 *
 * 特征：cacheSize = 当前缓存条目数
 * 规则模型（纯函数专家规则，零依赖）：
 *   ttl:
 *     cacheSize < 20 → 60s（默认）
 *     cacheSize ≥ 20 → 80s
 *     cacheSize ≥ 50 → 100s
 *     cacheSize ≥ 100 → 120s（上限）
 *   max (从 defaultMax 起):
 *     cacheSize < defaultMax → defaultMax
 *     cacheSize ≥ defaultMax → defaultMax * 2
 *     cacheSize ≥ defaultMax * 2 → defaultMax * 3
 *     cacheSize ≥ defaultMax * 3 → defaultMax * 4（上限）
 */
export function detectFingerprintTtl(cacheSize: number): number {
  if (cacheSize >= 100) return 120_000;
  if (cacheSize >= 50) return 100_000;
  if (cacheSize >= 20) return 80_000;
  return 60_000;
}

export function detectFingerprintMax(cacheSize: number, defaultMax: number): number {
  if (cacheSize >= defaultMax * 3) return defaultMax * 4;
  if (cacheSize >= defaultMax * 2) return defaultMax * 3;
  if (cacheSize >= defaultMax) return defaultMax * 2;
  return defaultMax;
}
