/**
 * 模型72：难度分类缓存TTL自适应检测器
 *
 * 难度分类结果缓存 TTL。缓存条目多说明任务多样，重复分类开销大，
 * 适当延长 TTL 省更多 LLM 调用。永不低于默认 60s（只向上调整）。
 *
 * 特征：cacheSize = difficultyCache.size
 * 规则模型（纯函数专家规则，零依赖）：
 *   cacheSize < 20 → 60s（默认）
 *   cacheSize ≥ 20 → 80s
 *   cacheSize ≥ 50 → 100s
 *   cacheSize ≥ 100 → 120s（上限）
 */
export function detectDifficultyCacheTtl(cacheSize: number): number {
  if (cacheSize >= 100) return 120_000;
  if (cacheSize >= 50) return 100_000;
  if (cacheSize >= 20) return 80_000;
  return 60_000;
}
