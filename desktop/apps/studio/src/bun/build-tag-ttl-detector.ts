/**
 * 模型92：构建编号缓存 TTL 自适应。
 *
 * 原固定常量 BUILD_TAG_TTL_MS = 10 分钟。
 * 但缓存 TTL 应随网络条件和缓存状态伸缩：
 * - 走代理 → GitHub API 可能更慢/受限，延长缓存减少请求
 * - 已有缓存值 → 数据大概率仍新鲜，可略加 TTL
 *
 * 规则：base 10 分钟，按代理和缓存状态加减，夹紧 [5, 30] 分钟
 */
export interface BuildTagTtlFeatures {
  /** 代理模式：system / custom / none。 */
  proxyMode: string;
  /** 是否已有缓存值。 */
  hasCachedValue: boolean;
}

const BASE_MIN = 10;
const MIN_MIN = 5;
const MAX_MIN = 30;
const MIN_MS = 60 * 1000;

export function detectBuildTagTtlMs(features: BuildTagTtlFeatures): number {
  let minutes = BASE_MIN;

  if (features.proxyMode === "custom" || features.proxyMode === "system") {
    minutes += 5;
  }
  if (features.hasCachedValue) {
    minutes += 2;
  }

  minutes = Math.max(MIN_MIN, Math.min(MAX_MIN, minutes));
  return minutes * MIN_MS;
}
