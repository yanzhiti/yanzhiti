/**
 * 元工具编译器阈值自适应 — 规则模型
 *
 * 替代 agent-tool-compiler.ts 的固定 MIN_SUPPORT=5 / MIN_CONFIDENCE=0.05 / MAX_COMPOSITE=20 / MAX_LEN=5。
 *
 * 核心思路：从 Agent 轨迹中挖掘频繁工具调用子序列。不同数据规模下最优阈值不同：
 * - 轨迹多 → 提高支持度门槛（数据充足，只挖真正高频的模式）
 * - 轨迹少 → 降低支持度门槛（数据不足，多挖些试试）
 * - 轨迹长 → 提高最大子序列长度（复杂模式可能存在）
 * - 轨迹短 → 降低最大子序列长度（简单模式足够）
 *
 * 纯函数（后台任务，无需缓存）。
 */

/** 默认值（向后兼容的基线）。 */
export const DEFAULT_TC_MIN_SUPPORT = 5;
export const DEFAULT_TC_MIN_CONFIDENCE = 0.05;
export const DEFAULT_TC_MAX_COMPOSITE = 20;
export const DEFAULT_TC_MAX_LEN = 5;

export interface ToolCompilerParams {
  minSupport: number;
  minConfidence: number;
  maxComposite: number;
  maxLen: number;
}

/**
 * 获取自适应工具编译器参数。
 *
 * @param totalTrajectories 轨迹总数
 * @param existingComposites 已有复合工具数
 * @param avgTrajectoryLength 平均轨迹长度
 */
export function getToolCompilerParams(
  totalTrajectories: number,
  existingComposites: number,
  avgTrajectoryLength: number,
): ToolCompilerParams {
  let minSupport = DEFAULT_TC_MIN_SUPPORT;
  let minConfidence = DEFAULT_TC_MIN_CONFIDENCE;
  let maxComposite = DEFAULT_TC_MAX_COMPOSITE;
  let maxLen = DEFAULT_TC_MAX_LEN;

  // 轨迹多（>200）→ 提高支持度门槛（数据充足，只挖真正高频的模式）
  if (totalTrajectories > 200) {
    minSupport = 10;
    minConfidence = 0.08;
  }

  // 轨迹很少（<20）→ 降低支持度门槛（数据不足，多挖些试试）
  if (totalTrajectories < 20 && totalTrajectories > 0) {
    minSupport = 3;
    minConfidence = 0.03;
  }

  // 已有复合工具多（>15）→ 降低上限（不要过度膨胀）
  if (existingComposites > 15) {
    maxComposite = 10;
  }

  // 轨迹长（平均>15步）→ 提高最大子序列长度（复杂模式可能存在）
  if (avgTrajectoryLength > 15) {
    maxLen = 7;
  }

  // 轨迹短（平均<5步）→ 降低最大子序列长度（简单模式足够）
  if (avgTrajectoryLength < 5) {
    maxLen = 3;
  }

  return { minSupport, minConfidence, maxComposite, maxLen };
}
