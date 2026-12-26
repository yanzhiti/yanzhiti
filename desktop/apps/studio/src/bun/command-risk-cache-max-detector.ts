/**
 * 模型65：命令风险缓存容量自适应检测器
 *
 * 命令风险判定缓存按归一化命令文本做 key，存 LLM 判定结果。
 * 固定 200 上限在命令多样时频繁驱逐，导致重复判定浪费 LLM 调用。
 *
 * 特征：cacheSize = cache.size（当前缓存条目数）
 * 规则模型（纯函数专家规则，零依赖）：
 *   cacheSize < 200 → 200（默认）
 *   cacheSize ≥ 200 → 400（工作集超过默认上限，扩容）
 *   cacheSize ≥ 400 → 600
 *   cacheSize ≥ 600 → 800（硬上限）
 */
export function detectCommandRiskCacheMax(cacheSize: number): number {
  if (cacheSize >= 600) return 800;
  if (cacheSize >= 400) return 600;
  if (cacheSize >= 200) return 400;
  return 200;
}
