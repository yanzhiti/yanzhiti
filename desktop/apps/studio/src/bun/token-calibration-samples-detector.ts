/**
 * 模型117：token 校准样本上限检测器（规则模型）
 *
 * 替代 token-calibration.ts 的固定 MAX_SAMPLES=20。
 *
 * 样本窗口取决于已校准模型数量：
 * - 少量模型（≤2）：20（默认）
 * - 中等（3-5）：25（多模型需要更稳定的平均）
 * - 很多（≥6）：30（模型多样性强，需要更大窗口抗抖动）
 */

export function detectTokenCalibrationMaxSamples(modelCount: number): number {
  if (modelCount <= 2) return 20;
  if (modelCount <= 5) return 25;
  return 30;
}
