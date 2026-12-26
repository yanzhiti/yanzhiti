/**
 * 技能进化 E/U/F 三项权重自适应 — 规则模型
 *
 * 替代 skills/evolution.ts 的固定 W_EFFECTIVENESS=0.5 / W_UTILIZATION=0.3 / W_FRESHNESS=0.2。
 *
 * 核心思路：技能评分 = w_e * 有效性 + w_u * 使用度 + w_f * 新鲜度。
 * 不同技能库状态下最优权重组合不同：
 * - 技能多 + 使用频繁 → 强调有效性（找出真正好用的）
 * - 技能少 → 保持默认（不过度优化）
 * - 成功率低 → 强调有效性（找出能用的）
 * - 技能普遍陈旧 → 强调新鲜度（浮出该更新的）
 *
 * 返回三项权重，总和始终为 1。
 * 纯函数（rankSkills 是后台任务，无需缓存）。
 */

/** 默认权重（向后兼容的基线）。 */
export const DEFAULT_W_EFFECTIVENESS = 0.5;
export const DEFAULT_W_UTILIZATION = 0.3;
export const DEFAULT_W_FRESHNESS = 0.2;

export interface SkillEvolutionWeights {
  effectiveness: number;
  utilization: number;
  freshness: number;
}

/**
 * 获取自适应 E/U/F 权重。
 *
 * @param totalSkills 技能总数
 * @param avgSuccessRate 平均成功率（0..1）
 * @param avgUses 平均使用次数
 * @param avgFreshness 平均新鲜度（0..1，越低越陈旧）
 */
export function getSkillEvolutionWeights(
  totalSkills: number,
  avgSuccessRate: number,
  avgUses: number,
  avgFreshness: number,
): SkillEvolutionWeights {
  let wE = DEFAULT_W_EFFECTIVENESS;
  let wU = DEFAULT_W_UTILIZATION;
  let wF = DEFAULT_W_FRESHNESS;

  // 技能多 + 使用频繁 → 强调有效性（找出真正好用的）
  if (totalSkills > 20 && avgUses > 10) {
    wE = 0.6;
    wU = 0.25;
    wF = 0.15;
  }

  // 成功率低 → 强调有效性（找出能用的）
  if (avgSuccessRate < 0.5) {
    wE = 0.6;
    wU = 0.2;
    wF = 0.2;
  }

  // 技能普遍陈旧（平均新鲜度低）→ 强调新鲜度（浮出该更新的）
  if (avgFreshness < 0.6) {
    wE = 0.4;
    wU = 0.2;
    wF = 0.4;
  }

  // 技能少 → 回归默认（不过度优化）
  if (totalSkills < 5) {
    wE = DEFAULT_W_EFFECTIVENESS;
    wU = DEFAULT_W_UTILIZATION;
    wF = DEFAULT_W_FRESHNESS;
  }

  // 归一化保证总和为 1（浮点修正）
  const sum = wE + wU + wF;
  return {
    effectiveness: wE / sum,
    utilization: wU / sum,
    freshness: wF / sum,
  };
}
