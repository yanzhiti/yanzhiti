/**
 * 模型68：发布检查缓存TTL自适应检测器
 *
 * Gitee 匿名 API 限流较低，缓存 release 检查结果。根据上次检查结果
 * 调整 TTL：有错误时缩短重试，有更新时缩短以发现新版本，已最新时延长。
 *
 * 特征：hasError = 上次检查是否失败，upToDate = 是否已是最新
 * 规则模型（纯函数专家规则，零依赖）：
 *   hasError → 5min（缩短重试）
 *   !upToDate（有更新）→ 5min（频繁检查新版本）
 *   upToDate → 15min（不太会变，延长省请求）
 *   默认（无缓存）→ 10min
 */
export function detectReleaseCacheTtl(hasError: boolean, upToDate: boolean): number {
  if (hasError) return 5 * 60 * 1000;
  if (!upToDate) return 5 * 60 * 1000;
  return 15 * 60 * 1000;
}
