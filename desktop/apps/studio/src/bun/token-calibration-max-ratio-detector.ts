/**
 * 模型60：token校准比率上限自适应检测器
 *
 * token 校准比率 = 实测tokens / 字符估算tokens。CJK 模型典型 1.4~1.7，
 * 英文模型 ~1.0。MAX_RATIO 是安全上限：超过说明数据有问题（半截回答、
 * 网关回错 usage），直接丢弃样本。
 *
 * 当已校准模型数增多时，tokenizer 多样性增大，个别模型可能产生较高比率。
 * 适度放宽上限可避免误弃有效样本；但永不低于默认 4（只向上调整）。
 *
 * 特征：modelCount = 已校准的不同模型数
 * 规则模型（纯函数专家规则，零依赖）：
 *   modelCount < 3  → 4（默认）
 *   modelCount ≥ 3  → 5
 *   modelCount ≥ 8  → 6
 *   modelCount ≥ 15 → 8（硬上限）
 */
export function detectTokenCalibrationMaxRatio(modelCount: number): number {
  if (modelCount >= 15) return 8;
  if (modelCount >= 8) return 6;
  if (modelCount >= 3) return 5;
  return 4;
}
