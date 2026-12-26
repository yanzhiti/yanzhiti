/**
 * 模型57：基准评测退化阈值自适应（规则模型，纯函数）。
 *
 * 替代 agent-bench-loop.ts 固定 DEGRADATION_THRESHOLD=2 / MAX_CONSECUTIVE_DEGRADATIONS=2。
 *
 * 特征：scoreRange（历史分数的极差，即 max-min，百分比）。
 *
 * 规则：
 * - 波动大(≥10%)→阈值4+连续3次（避免噪声误报）
 * - 中波动(5-<10%)→阈值3+连续2次
 * - 小波动(2-<5%)→阈值2+连续2次（默认）
 * - 极稳定(<2%)→阈值1+连续2次（捕捉真实退化）
 */

export type BenchDegradationParams = {
  /** 退化判定阈值（百分比）。 */
  degradationThreshold: number;
  /** 连续退化多少次后自动暂停。 */
  maxConsecutiveDegradations: number;
};

/**
 * 根据历史分数波动范围返回自适应退化参数。
 *
 * @param scoreRange 历史分数极差（max-min，百分比）
 * @returns 自适应参数
 */
export function getBenchDegradationParams(scoreRange: number): BenchDegradationParams {
  if (scoreRange >= 10) {
    return { degradationThreshold: 4, maxConsecutiveDegradations: 3 };
  }
  if (scoreRange >= 5) {
    return { degradationThreshold: 3, maxConsecutiveDegradations: 2 };
  }
  if (scoreRange >= 2) {
    return { degradationThreshold: 2, maxConsecutiveDegradations: 2 };
  }
  return { degradationThreshold: 1, maxConsecutiveDegradations: 2 };
}
