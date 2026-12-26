/**
 * 内存看门狗预检模型 — 逻辑回归（8特征）
 *
 * 替代 model-memory-guard.ts 的硬编码阈值决策：
 *   required = sizeBytes + clamp(sizeBytes * 0.25, 512MiB, 2GiB)
 *   allow = required <= freeBytes * 0.85
 *
 * 小模型加入更丰富的决策维度：
 * - 加载后剩余绝对值（free_after）— 当前只看比例，不看绝对值
 * - 模型/总内存比例（model_to_total）— 防止模型比系统还大
 * - 边界标记（is_tight）— 接近阈值时更保守
 *
 * 训练: scripts/silence-detector/train_memory_guard_model.py
 * 准确率: 97.15% (5折CV 96.98%)
 */

const WEIGHTS = [
  -1.4001316263267911, 3.677052873720468, -5.655943176426884, -1.6135681464680314,
  -1.3412520760690796, 1.3636997956294543, 0.09994703675512219, -0.9268330074691689,
];
const BIAS = 3.257401312110673;

function extractFeatures(modelSizeGib: number, freeGib: number, totalGib: number): number[] {
  const overhead = Math.min(2.0, Math.max(0.5, modelSizeGib * 0.25));
  const required = modelSizeGib + overhead;
  const freeAfter = freeGib - required;
  const usageRatio = freeGib > 0 ? required / freeGib : 99.0;
  const modelToTotal = totalGib > 0 ? modelSizeGib / totalGib : 1.0;
  return [
    Math.min(modelSizeGib, 50) / 50.0,
    Math.max(-1.0, Math.min(freeAfter, 32.0)) / 32.0,
    Math.min(usageRatio, 2.0) / 2.0,
    Math.min(modelToTotal, 1.5) / 1.5,
    Math.abs(freeAfter) < 2.0 ? 1.0 : 0.0,
    Math.min(freeGib, 64) / 64.0,
    Math.min(totalGib, 128) / 128.0,
    modelSizeGib > 10 ? 1.0 : 0.0,
  ];
}

function sigmoid(x: number): number {
  return 1.0 / (1.0 + Math.exp(-x));
}

/**
 * 预测是否允许启动模型。
 *
 * @param modelSizeGib 模型大小（GiB）
 * @param freeGib 空闲内存（GiB）
 * @param totalGib 总内存（GiB）
 * @returns { allow: boolean, prob: number } — allow=true 允许启动，prob=允许概率
 */
export function predictMemoryAllow(
  modelSizeGib: number,
  freeGib: number,
  totalGib: number,
): { allow: boolean; prob: number } {
  const features = extractFeatures(modelSizeGib, freeGib, totalGib);
  let z = BIAS;
  for (let i = 0; i < WEIGHTS.length; i++) {
    z += WEIGHTS[i]! * features[i]!;
  }
  const prob = sigmoid(z);
  return { allow: prob > 0.5, prob };
}
