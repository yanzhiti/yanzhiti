/**
 * 模型88：经验池 TTL 自适应。
 *
 * 原固定常量 EXPERIENCE_TTL_MS = 90 天对一切场景一视同仁。
 * 但经验存活时长应随池子规模和平均成功率伸缩：
 * - 池子大 → 背景知识丰富，可以更快淘汰陈旧经验
 * - 平均成功率高 → 经验被反复验证有用，应活更久
 * - 平均成功率低且池子不空 → 经验没帮上忙，加快淘汰
 *
 * 规则：base 90 天，按池子规模和成功率加减，夹紧 [30, 180] 天
 */
export interface ExperienceTtlFeatures {
  /** 经验池总条数。 */
  totalExperiences: number;
  /** 平均成功命中次数。 */
  avgSuccessCount: number;
}

const BASE_DAYS = 90;
const MIN_DAYS = 30;
const MAX_DAYS = 180;
const DAY_MS = 24 * 60 * 60 * 1000;

export function detectExperienceTtlMs(features: ExperienceTtlFeatures): number {
  let days = BASE_DAYS;

  if (features.totalExperiences > 100) {
    days -= 20;
  } else if (features.totalExperiences > 50) {
    days -= 10;
  }

  if (features.avgSuccessCount > 5) {
    days += 20;
  } else if (features.avgSuccessCount > 2) {
    days += 10;
  }

  if (features.avgSuccessCount < 0.5 && features.totalExperiences > 10) {
    days -= 15;
  }

  days = Math.max(MIN_DAYS, Math.min(MAX_DAYS, days));
  return days * DAY_MS;
}
