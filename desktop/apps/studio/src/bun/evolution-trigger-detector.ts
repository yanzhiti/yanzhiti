/**
 * Agent 进化触发决策模型 — 逻辑回归（10指示特征→1输出）
 *
 * 替代 agent-evolve.ts:204-212 的多个 OR 条件：
 *   pairs >= 50 || streak >= 5 || failures >= 5
 *
 * 模型学习信号交互：
 * - 能力下降 + 兜底数据≥35 → 更早触发（原需≥50）
 * - streak≥4 + failures≥4 → 组合信号触发
 * - 距上次进化≥36h + 任意中等信号 → 时间放大触发
 * - 能力极低（<0.15）→ 直接触发
 *
 * 训练: scripts/silence-detector/train_evolution_trigger_model.py
 * 准确率: 99.08%, F1: 0.9907, 阈值: 0.25
 */

const WEIGHTS = [
  3.736265708939756, 4.303306977291752, 4.308278260617535, 2.6834975614485215, 2.989858221635344,
  1.7098132796857124, 1.8176203534949482, 2.6865524926645685, 1.4845519393048425,
  1.4710455297271168,
];
const BIAS = -2.5769823859180385;
const THRESHOLD = 0.25;

export type EvolutionTriggerInput = {
  fallbackPairs: number;
  lowConfidenceStreak: number;
  toolFailures: number;
  competenceScore: number;
  competenceDeclining: boolean;
  hoursSinceLastEvolve: number;
};

function extractFeatures(input: EvolutionTriggerInput): number[] {
  const isDec = input.competenceDeclining ? 1.0 : 0.0;
  return [
    input.fallbackPairs >= 50 ? 1.0 : 0.0,
    input.lowConfidenceStreak >= 5 ? 1.0 : 0.0,
    input.toolFailures >= 5 ? 1.0 : 0.0,
    isDec && input.competenceScore < 0.4 ? 1.0 : 0.0,
    isDec && input.fallbackPairs >= 35 ? 1.0 : 0.0,
    input.lowConfidenceStreak >= 4 && input.toolFailures >= 4 ? 1.0 : 0.0,
    input.competenceScore < 0.15 ? 1.0 : 0.0,
    input.hoursSinceLastEvolve >= 36 && input.fallbackPairs >= 30 ? 1.0 : 0.0,
    input.hoursSinceLastEvolve >= 36 && input.lowConfidenceStreak >= 4 ? 1.0 : 0.0,
    input.hoursSinceLastEvolve >= 36 && input.toolFailures >= 4 ? 1.0 : 0.0,
  ];
}

function sigmoid(z: number): number {
  return 1.0 / (1.0 + Math.exp(-Math.max(-500, Math.min(500, z))));
}

/**
 * 预测是否应该触发 Agent 进化。
 *
 * @param input  当前 Agent 状态信号
 * @returns { triggered, score, reason }
 */
export function predictEvolutionTrigger(input: EvolutionTriggerInput): {
  triggered: boolean;
  score: number;
  reason: string;
} {
  const features = extractFeatures(input);
  const z = WEIGHTS.reduce((sum, w, j) => sum + w * features[j]!, BIAS);
  const score = sigmoid(z);
  const triggered = score >= THRESHOLD;

  const reasons: string[] = [];
  if (features[0]) reasons.push(`兜底数据 ${input.fallbackPairs} 条（≥50）`);
  if (features[1]) reasons.push(`连续 ${input.lowConfidenceStreak} 次低置信度（≥5）`);
  if (features[2]) reasons.push(`工具失败 ${input.toolFailures} 次（≥5）`);
  if (features[3]) reasons.push(`能力下降且评分 ${input.competenceScore.toFixed(2)} <0.4`);
  if (features[4]) reasons.push(`能力下降且兜底 ${input.fallbackPairs} 条（≥35）`);
  if (features[5])
    reasons.push(
      `连续低置信 ${input.lowConfidenceStreak} 次 + 工具失败 ${input.toolFailures} 次（≥4+4）`,
    );
  if (features[6]) reasons.push(`能力极低 ${input.competenceScore.toFixed(2)} <0.15`);
  if (features[7])
    reasons.push(
      `距上次进化 ${input.hoursSinceLastEvolve.toFixed(0)}h + 兜底 ${input.fallbackPairs} 条`,
    );
  if (features[8])
    reasons.push(
      `距上次进化 ${input.hoursSinceLastEvolve.toFixed(0)}h + 低置信 ${input.lowConfidenceStreak} 次`,
    );
  if (features[9])
    reasons.push(
      `距上次进化 ${input.hoursSinceLastEvolve.toFixed(0)}h + 工具失败 ${input.toolFailures} 次`,
    );

  return { triggered, score, reason: reasons.join("; ") };
}
