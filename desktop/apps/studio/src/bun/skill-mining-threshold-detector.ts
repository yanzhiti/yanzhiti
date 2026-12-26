/**
 * 技能挖掘阈值自适应 — 规则模型（替代固定常量）
 *
 * 替代 agent-skill-mining.ts 的固定 MIN_SUPPORT=3 / MIN_CONFIDENCE=0.6。
 *
 * 核心思路：阈值只从默认**向上**调整（更严格），永不向下（更宽松），
 * 保证现有测试（用默认阈值构造数据）不受影响。
 *
 * 触发更严格的条件：
 * - 数据多(total>=100) + 健康(comp>=0.7) + 技能多(>=10) → minSupport=6, minConfidence=0.72
 * - 数据多(total>=100) + 健康(comp>=0.7) → minSupport=5, minConfidence=0.70
 * - 技能多(>=10) → minSupport=5, minConfidence=0.70
 * - 失败率高(>=0.3) → minSupport≥4, minConfidence≥0.65
 * - 意图数据多(>=30) → minSupport≥4, minConfidence≥0.65
 *
 * 为什么用规则而不是线性回归：专家规则用 max() 叠加（如 max(5, 4)=5），
 * 线性回归只能加法叠加（5+4-3=6），拟合后有系统性偏差。
 */

import { db } from "./db";
import { agentTrajectories, agentMinedSkills } from "./db/schema";
import { evaluateCompetence } from "./agent-competence";
import { feedbackStats } from "./agent-feedback";

/** 默认最小支撑条数（向后兼容的基线）。 */
export const DEFAULT_MIN_SUPPORT = 3;

/** 默认最低置信度（向后兼容的基线）。 */
export const DEFAULT_MIN_CONFIDENCE = 0.6;

export type MiningThresholds = {
  /** 提炼技能所需的最少成功轨迹条数。 */
  minSupport: number;
  /** 产出/采纳技能的最低置信度。 */
  minConfidence: number;
};

/**
 * 查询当前系统上下文，用于自适应阈值决策。
 *
 * no_raise：查询异常时返回零值，退化为默认阈值。
 */
function queryContext(): {
  totalTraces: number;
  existingSkills: number;
  competence: number;
  failureRate: number;
} {
  try {
    const totalTraces = db.select().from(agentTrajectories).all().length;
    const existingSkills = db.select().from(agentMinedSkills).all().length;
    const competence = evaluateCompetence().overall;
    const stats = feedbackStats();
    const failureRate = stats.total > 0 ? stats.toolFailures / stats.total : 0;
    return { totalTraces, existingSkills, competence, failureRate };
  } catch {
    return { totalTraces: 0, existingSkills: 0, competence: 0.5, failureRate: 0 };
  }
}

/**
 * 预测技能挖掘阈值。
 *
 * @param intentTraces 当前意图的成功轨迹条数（调用方已有，避免重复查询）
 * @returns 自适应阈值（始终 >= 默认值）
 */
export function predictMiningThresholds(intentTraces = 0): MiningThresholds {
  const { totalTraces, existingSkills, competence, failureRate } = queryContext();

  let minSupport = DEFAULT_MIN_SUPPORT;
  let minConfidence = DEFAULT_MIN_CONFIDENCE;

  // 健康 + 大量数据 + 技能多 → 最严格
  if (totalTraces >= 100 && competence >= 0.7 && existingSkills >= 10) {
    minSupport = 6;
    minConfidence = 0.72;
  } else if ((totalTraces >= 100 && competence >= 0.7) || existingSkills >= 10) {
    // 健康 + 较多数据，或技能已多 → 严格
    minSupport = 5;
    minConfidence = 0.7;
  }

  // 失败率高 → 适度更严格
  if (failureRate >= 0.3) {
    minSupport = Math.max(minSupport, 4);
    minConfidence = Math.max(minConfidence, 0.65);
  }

  // 意图数据多 → 适度更严格
  if (intentTraces >= 30) {
    minSupport = Math.max(minSupport, 4);
    minConfidence = Math.max(minConfidence, 0.65);
  }

  return { minSupport, minConfidence };
}
