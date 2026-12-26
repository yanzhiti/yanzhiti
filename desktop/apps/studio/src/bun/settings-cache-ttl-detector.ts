/**
 * 模型58：设置缓存TTL自适应检测器
 *
 * getSetting 是热路径（263 处调用点），2 秒 TTL 兜底跨进程写入。
 * 当缓存中已积累大量不同键时，说明读压力高，适当延长 TTL 可省更多 SELECT；
 * 跨进程写入（CLI / 记忆桥接）不经过本进程，TTL 过长会加长陈旧窗口，
 * 因此上限保守 5 秒。
 *
 * 特征：cacheSize = settingsCache.size（当前已缓存的不同键数）
 * 规则模型（纯函数专家规则，零依赖）：
 *   cacheSize < 20 → 2000ms（默认）
 *   cacheSize ≥ 20 → 3000ms
 *   cacheSize ≥ 40 → 4000ms
 *   cacheSize ≥ 60 → 5000ms（上限）
 */
export function detectSettingsCacheTtl(cacheSize: number): number {
  if (cacheSize >= 60) return 5000;
  if (cacheSize >= 40) return 4000;
  if (cacheSize >= 20) return 3000;
  return 2000;
}
