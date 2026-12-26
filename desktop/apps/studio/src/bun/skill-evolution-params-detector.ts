/**
 * 技能进化参数自适应 — 规则模型
 *
 * 替代 skills/evolution.ts 的固定 FRESHNESS_HALF_LIFE_DAYS=90 / FAILURE_RATE_ALERT=0.34。
 *
 * 核心思路：
 * - 新鲜度半衰期：技能多+使用频繁→短半衰期（不用的技能快淘汰）；
 *   技能少或系统整体不行→长半衰期（尽量保留，别太快判死）
 * - 失败率告警阈值：样本多→高阈值（偶发失败不该惊动）；
 *   样本少或系统整体不行→低阈值（失败信号强，积极告警）
 *
 * 纯函数（rankSkills/proposeImprovement 是后台任务，无需缓存）。
 */

/** 默认值（向后兼容的基线）。 */
export const DEFAULT_FRESHNESS_HALF_LIFE_DAYS = 90;
export const DEFAULT_FAILURE_RATE_ALERT = 0.34;

/** 钳位区间。 */
const MIN_HALF_LIFE = 30;
const MAX_HALF_LIFE = 180;
const MIN_ALERT = 0.15;
const MAX_ALERT = 0.5;

export interface SkillEvolutionParams {
  freshnessHalfLifeDays: number;
  failureRateAlert: number;
}

/**
 * 获取自适应技能进化参数。
 *
 * @param totalSkills 技能总数
 * @param avgUses 平均使用次数
 * @param avgSuccessRate 平均成功率（0~1）
 */
export function getSkillEvolutionParams(
  totalSkills: number,
  avgUses: number,
  avgSuccessRate: number,
): SkillEvolutionParams {
  let freshnessHalfLifeDays = DEFAULT_FRESHNESS_HALF_LIFE_DAYS;
  let failureRateAlert = DEFAULT_FAILURE_RATE_ALERT;

  // —— 新鲜度半衰期 ——
  // 技能多 + 使用频繁 → 短半衰期（不用的技能快淘汰）
  if (totalSkills > 20 && avgUses > 10) {
    freshnessHalfLifeDays = 45;
  }
  // 技能少 → 长半衰期（尽量保留）
  if (totalSkills < 5) {
    freshnessHalfLifeDays = 120;
  }
  // 平均使用次数高 → 短半衰期（活跃环境里不用就是不用）
  if (avgUses > 15) {
    freshnessHalfLifeDays = Math.min(freshnessHalfLifeDays, 60);
  }
  // 平均成功率低 → 长半衰期（系统整体不行，别太快判死技能）
  if (avgSuccessRate < 0.5) {
    freshnessHalfLifeDays = 120;
  }

  // —— 失败率告警阈值 ——
  // 样本多 → 高阈值（偶发失败不该惊动）
  if (avgUses > 15) {
    failureRateAlert = 0.4;
  }
  // 样本少 → 低阈值（样本少，失败率信号强）
  if (avgUses < 3) {
    failureRateAlert = 0.25;
  }
  // 平均成功率低 → 低阈值（系统整体不行，积极告警）
  if (avgSuccessRate < 0.5) {
    failureRateAlert = 0.25;
  }
  // 平均成功率高 → 高阈值（系统整体好，失败更值得关注）
  if (avgSuccessRate > 0.8) {
    failureRateAlert = 0.4;
  }

  // 钳位
  freshnessHalfLifeDays = Math.min(MAX_HALF_LIFE, Math.max(MIN_HALF_LIFE, freshnessHalfLifeDays));
  failureRateAlert = Math.min(MAX_ALERT, Math.max(MIN_ALERT, failureRateAlert));

  return { freshnessHalfLifeDays, failureRateAlert };
}
