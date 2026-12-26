/**
 * Agent 能力评估维度权重模型 — 线性回归（5特征→5输出）
 *
 * 替代 agent-competence.ts:183-189 的固定 DIMENSION_WEIGHTS。
 *
 * 模型学习上下文感知的权重：
 * - 工具失败率高 → 加大 toolSuccess 权重（overall 下降更多，更早触发进化）
 * - 用户负反馈多 → 加大 userSatisfaction 权重
 * - 压缩丢失多 → 加大 compactionRobustness 权重
 * - 兜底率高 → 加大 independence 权重
 * - 自愈率高 → 加大 selfHeal 权重
 * - 一切正常 → 用默认均衡权重
 *
 * 训练: scripts/silence-detector/train_competence_weight_model.py
 * MAE: 0.0016
 */

const WEIGHTS = [
  [
    0.24839233372667577, 0.08719415659393813, -0.027892221577499963, -0.027894450152293866,
    -0.027891312948460412, -0.01873660437469199,
  ],
  [
    0.2483902571394659, -0.02789094808076791, 0.08719195791042919, -0.027884963145386358,
    -0.027887906724351534, -0.01874470936837963,
  ],
  [
    0.14987962089589213, -0.01715536139838157, -0.017162925191773756, -0.017165236380450262,
    -0.017158295954863283, 0.06581493515716896,
  ],
  [
    0.15276251573595118, -0.018802625367594708, -0.018793967688064565, 0.09629342856254128,
    -0.018804507522615907, -0.01264451309086752,
  ],
  [
    0.2005752725020145, -0.023345221747193733, -0.023342843453090754, -0.02334877888441066,
    0.09174202315029127, -0.0156891083232296,
  ],
];

export type CompetenceWeightInput = {
  toolFailRate: number;
  userNegativeRate: number;
  compactionLossRate: number;
  fallbackRate: number;
  selfHealRate: number;
};

export type CompetenceWeights = {
  toolSuccess: number;
  userSatisfaction: number;
  selfHeal: number;
  compactionRobustness: number;
  independence: number;
};

/**
 * 预测能力评估维度权重。
 */
export function predictCompetenceWeights(input: CompetenceWeightInput): CompetenceWeights {
  const features = [
    1.0,
    input.toolFailRate,
    input.userNegativeRate,
    input.compactionLossRate,
    input.fallbackRate,
    input.selfHealRate,
  ];
  const raw = WEIGHTS.map((w) =>
    Math.max(
      0.01,
      w.reduce((sum, wi, j) => sum + wi * features[j]!, 0),
    ),
  );
  const total = raw.reduce((s, r) => s + r, 0);
  return {
    toolSuccess: raw[0]! / total,
    userSatisfaction: raw[1]! / total,
    selfHeal: raw[2]! / total,
    compactionRobustness: raw[3]! / total,
    independence: raw[4]! / total,
  };
}
