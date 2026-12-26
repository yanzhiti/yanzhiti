/**
 * 模型73：网关模型缓存TTL自适应检测器
 *
 * 网关缓存本地模型 ID 和已装 slug 列表，15s TTL。模型多时 fetch 开销大，
 * 适当延长 TTL 省请求。服务器状态变化时缓存已被 onStatusChange 清空，
 * 因此延长 TTL 不会导致陈旧。永不低于默认 15s（只向上调整）。
 *
 * 特征：cacheSize = 缓存的模型/slug 数量
 * 规则模型（纯函数专家规则，零依赖）：
 *   cacheSize < 5 → 15s（默认）
 *   cacheSize ≥ 5 → 20s
 *   cacheSize ≥ 15 → 25s
 *   cacheSize ≥ 30 → 30s（上限）
 */
export function detectGatewayCacheTtl(cacheSize: number): number {
  if (cacheSize >= 30) return 30_000;
  if (cacheSize >= 15) return 25_000;
  if (cacheSize >= 5) return 20_000;
  return 15_000;
}
