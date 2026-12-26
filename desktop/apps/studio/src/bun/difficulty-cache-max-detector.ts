/**
 * 模型59：难度路由缓存容量自适应检测器
 *
 * 难度分类缓存按任务文本（截断500字符）做 key，存三选一分类结果。
 * 固定 128 上限在工作集大时频繁驱逐，导致重复分类浪费算力。
 *
 * 特征：cacheSize = difficultyCache.size（当前缓存条目数）
 * 规则模型（纯函数专家规则，零依赖）：
 *   cacheSize < 128 → 128（默认）
 *   cacheSize ≥ 128 → 256（工作集超过默认上限，扩容）
 *   cacheSize ≥ 256 → 384
 *   cacheSize ≥ 384 → 512（硬上限）
 *
 * 调用语义：在 difficultyCachePut 的驱逐检查中调用，
 * 当 size 达到返回值时才驱逐，因此缓存会随工作集有机增长到硬上限。
 */
export function detectDifficultyCacheMax(cacheSize: number): number {
  if (cacheSize >= 384) return 512;
  if (cacheSize >= 256) return 384;
  if (cacheSize >= 128) return 256;
  return 128;
}
