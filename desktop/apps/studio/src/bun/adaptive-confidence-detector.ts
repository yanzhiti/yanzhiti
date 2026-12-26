/**
 * 自适应切换置信度模型 — 逻辑回归（8特征）
 *
 * 替代 agent-adaptive-switch.ts:138-142 的硬编码加权：
 *   score = toolSuccess * 0.4 + userRating * 0.35 + (1 - failureDensity * 0.3) * 0.25
 *
 * 加入交互特征（tool_x_rating, failure_x_sample）捕捉非线性关系：
 * - 工具成功率高但失败密度也高 → 系统性短板，更倾向 fallback
 * - 样本充足时失败密度更可信 → failure_x_sample 交互项
 *
 * 训练: scripts/silence-detector/train_adaptive_confidence_model.py
 * 准确率: 94.50% (5折CV 94.13%)
 */

const FAILURE_DENSITY_PENALTY = 0.3;

const WEIGHTS = [
  -6.421904270676734, -5.500797871993254, 2.731143163033031, -0.06702290638777458,
  -1.4563854068121855, 1.4420298412687778, 1.6403717418940622, -0.8818247323884426,
];
const BIAS = -0.006884313558657855;

function extractFeatures(
  toolSuccessRate: number,
  userRatingRate: number,
  failureDensity: number,
  sampleSize: number,
): number[] {
  const sampleNorm = Math.min(sampleSize, 100) / 100.0;
  return [
    toolSuccessRate,
    userRatingRate,
    failureDensity,
    sampleNorm,
    toolSuccessRate * userRatingRate,
    failureDensity * sampleNorm,
    sampleSize >= 5 ? 1.0 : 0.0,
    1 - failureDensity * FAILURE_DENSITY_PENALTY,
  ];
}

function sigmoid(x: number): number {
  return 1.0 / (1.0 + Math.exp(-x));
}

export interface ConfidenceResult {
  /** 综合置信度 0..1（越高越倾向 local）。 */
  score: number;
  /** 是否应该使用本地模型。 */
  shouldUseLocal: boolean;
  /** fallback 概率。 */
  fallbackProbability: number;
}

export function estimateConfidenceML(
  toolSuccessRate: number,
  userRatingRate: number,
  failureDensity: number,
  sampleSize: number,
): ConfidenceResult {
  if (sampleSize < 5) {
    return { score: 0.5, shouldUseLocal: true, fallbackProbability: 0.5 };
  }
  const features = extractFeatures(toolSuccessRate, userRatingRate, failureDensity, sampleSize);
  let score = BIAS;
  for (let i = 0; i < WEIGHTS.length; i++) {
    score += WEIGHTS[i]! * features[i]!;
  }
  const fallbackProb = sigmoid(score);
  return {
    score: 1 - fallbackProb,
    shouldUseLocal: fallbackProb < 0.5,
    fallbackProbability: fallbackProb,
  };
}

export const ADAPTIVE_CONFIDENCE_MODEL_META = {
  featureNames: [
    "tool_success_rate",
    "user_rating_rate",
    "failure_density",
    "sample_size_norm",
    "tool_x_rating",
    "failure_x_sample",
    "has_enough_samples",
    "one_minus_failure",
  ],
  nFeatures: 8,
  cvAccuracy: 0.9413,
  trainAccuracy: 0.945,
  nSamples: 1600,
};
