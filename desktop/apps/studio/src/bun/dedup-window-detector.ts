/**
 * 模型89：经验提炼去重窗口自适应。
 *
 * 原固定常量 DEDUP_WINDOW_MS = 10 分钟对一切场景一视同仁。
 * 但去重窗口应随池子规模伸缩：
 * - 池子大 → 同类经验已充足，延长去重窗口避免冗余提炼
 * - 池子小 → 需要快速积累，缩短去重窗口
 *
 * 规则：base 10 分钟，按池子规模加减，夹紧 [5, 30] 分钟
 */
export interface DedupWindowFeatures {
  /** 经验池总条数。 */
  totalExperiences: number;
}

const BASE_MIN = 10;
const MIN_MIN = 5;
const MAX_MIN = 30;
const MIN_MS = 60 * 1000;

export function detectDedupWindowMs(features: DedupWindowFeatures): number {
  let minutes = BASE_MIN;

  if (features.totalExperiences > 100) {
    minutes += 10;
  } else if (features.totalExperiences > 50) {
    minutes += 5;
  } else if (features.totalExperiences < 5) {
    minutes -= 2;
  }

  minutes = Math.max(MIN_MIN, Math.min(MAX_MIN, minutes));
  return minutes * MIN_MS;
}
