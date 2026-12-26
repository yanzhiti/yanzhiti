/**
 * 记忆检索权重模型 — 逻辑回归（8特征）
 *
 * 替代 memory.ts:62-64 的固定权重：
 *   score = W_RELEVANCE * relevance + W_IMPORTANCE * importance + W_RECENCY * recency
 *   (W_RELEVANCE=0.55, W_IMPORTANCE=0.25, W_RECENCY=0.2)
 *
 * 加入类别×分项交互特征，按记忆类别动态调整权重：
 * - preference: 偏好不变，relevance权重高，recency权重低
 * - skill: 技能有高低，relevance+importance权重高
 * - experience: 经验会过时，recency权重高
 * - fact/other: 中间态
 *
 * 训练: scripts/silence-detector/train_memory_weight_model.py
 * 准确率: 92.50% (5折CV 92.30%)
 */

const WEIGHTS = [
  8.143316729694414, 3.903441607172138, 1.384156971085583, -1.2723301290461146, 3.781732726095932,
  2.9447138351711724, -2.2615106202523503, 5.178680106938148,
];
const BIAS = -7.292679958703072;

const CATEGORY_TO_NORM: Record<string, number> = {
  preference: 0.0,
  skill: 0.25,
  fact: 0.5,
  experience: 0.75,
  other: 1.0,
};

function extractFeatures(
  relevance: number,
  importance: number,
  recency: number,
  category: string,
): number[] {
  const catNorm = CATEGORY_TO_NORM[category] ?? 0.5;
  return [
    relevance,
    importance,
    recency,
    catNorm,
    relevance * importance,
    relevance * recency,
    catNorm * relevance,
    catNorm * recency,
  ];
}

function sigmoid(x: number): number {
  return 1.0 / (1.0 + Math.exp(-x));
}

export interface MemoryScoreResult {
  /** ML 置信度 0..1（越高越应该被选中）。 */
  score: number;
  /** 是否应该被选中（score >= 0.5）。 */
  selected: boolean;
}

/**
 * 用 ML 模型计算记忆检索的综合得分。
 *
 * @param relevance 相关度 0..1（BM25+向量RRF融合后归一化）
 * @param importance 重要度 0..1（含复用加成）
 * @param recency 时间近度 0..1（半衰期衰减）
 * @param category 记忆类别（preference/skill/fact/experience/other）
 */
export function scoreMemoryML(
  relevance: number,
  importance: number,
  recency: number,
  category: string,
): MemoryScoreResult {
  const features = extractFeatures(relevance, importance, recency, category);
  let logit = BIAS;
  for (let i = 0; i < WEIGHTS.length; i++) {
    logit += WEIGHTS[i]! * features[i]!;
  }
  const score = sigmoid(logit);
  return { score, selected: score >= 0.5 };
}

export const MEMORY_WEIGHT_MODEL_META = {
  featureNames: [
    "relevance",
    "importance",
    "recency",
    "category_norm",
    "relevance_x_importance",
    "relevance_x_recency",
    "category_x_relevance",
    "category_x_recency",
  ],
  nFeatures: 8,
  cvAccuracy: 0.923,
  trainAccuracy: 0.925,
  nSamples: 2000,
};
