/**
 * 模型48：经验池注入参数自适应（规则模型，纯函数）。
 *
 * 替代 agent-experience-pool.ts 固定 MAX_INJECT=3 / MAX_STRATEGY_CHARS=150。
 *
 * 特征：totalExperiences（经验池总数），avgSuccessCount（平均成功次数）。
 *
 * 规则：
 * - 池大(>50)→注入5条+策略短(100字符)（多选项，每条精简）
 * - 池中(20-50)→注入4条+策略中(120字符)
 * - 池小(<5)→注入2条+策略长(200字符)（少选项，每条详细）
 * - 平均成功次数高(>5)→多注入1条（已验证的策略值得注入）
 * - 平均成功次数低(<2)且池有足够样本(≥5)→少注入1条（未验证的策略不值得注入）
 */

export type ExperiencePoolParams = {
  /** 单任务最多注入的经验条数。 */
  maxInject: number;
  /** 经验策略文本最大长度（字符）。 */
  maxStrategyChars: number;
};

/**
 * 根据经验池统计返回自适应注入参数。
 *
 * @param totalExperiences 经验池总条数
 * @param avgSuccessCount 平均成功次数（0 表示无数据/不关心）
 * @returns 自适应参数
 */
export function getExperiencePoolParams(
  totalExperiences: number,
  avgSuccessCount: number,
): ExperiencePoolParams {
  let maxInject = 3;
  let maxStrategyChars = 150;

  if (totalExperiences > 50) {
    maxInject = 5;
    maxStrategyChars = 100;
  } else if (totalExperiences > 20) {
    maxInject = 4;
    maxStrategyChars = 120;
  } else if (totalExperiences < 5) {
    maxInject = 2;
    maxStrategyChars = 200;
  }

  if (avgSuccessCount > 5 && maxInject < 5) {
    maxInject = Math.min(maxInject + 1, 5);
  }

  if (avgSuccessCount < 2 && avgSuccessCount >= 0 && totalExperiences >= 5) {
    maxInject = Math.max(maxInject - 1, 2);
  }

  return { maxInject, maxStrategyChars };
}
