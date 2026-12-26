/**
 * 单条消息约束提取上限自适应 — 规则模型
 *
 * 替代 agent-compaction-guard.ts 的固定 MAX_CONSTRAINTS_PER_MESSAGE = 8。
 *
 * 核心思路：单条消息最多提取几条约束。不同消息长度下最优值不同：
 * - 消息很长 → 可能包含很多约束，提高上限
 * - 消息很短 → 不太可能有很多约束，降低上限避免噪声
 *
 * 返回整数，钳位 [2, 16]。
 * 纯函数（每次提取调用一次，无需缓存）。
 */

/** 默认单条消息约束提取上限（向后兼容的基线）。 */
export const DEFAULT_MAX_CONSTRAINTS_PER_MESSAGE = 8;

/**
 * 获取自适应单条消息约束提取上限。
 *
 * @param textLength 消息文本长度（字符数）
 */
export function getMaxConstraintsPerMessage(textLength: number): number {
  let limit = DEFAULT_MAX_CONSTRAINTS_PER_MESSAGE;

  // 消息很长 → 可能包含很多约束
  if (textLength > 2000) {
    limit = Math.max(limit, 12);
  }

  // 消息很短 → 不太可能有很多约束，降低上限避免噪声
  if (textLength < 200) {
    limit = Math.min(limit, 4);
  }

  // 钳位到 [2, 16] 并取整
  return Math.max(2, Math.min(16, Math.round(limit)));
}
