/**
 * 模型108：召回强化乘子检测器（规则模型）
 *
 * 替代 memory-evolution.ts 的固定 RECALL_BOOST=1.1。
 *
 * 强化乘子取决于一次召回的记忆数：
 * - 命中少 → 高度相关，强化更多（珍贵的命中值得更大权重）
 * - 命中多 → 广搜结果，弱化强化（避免批量膨胀权重）
 */

const DEFAULT_BOOST = 1.1;

export function detectRecallBoost(recallCount: number): number {
  if (recallCount <= 2) return 1.15;
  if (recallCount <= 8) return DEFAULT_BOOST;
  if (recallCount <= 15) return 1.08;
  return 1.05;
}
