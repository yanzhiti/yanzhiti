/**
 * 自愈置信度参数自适应 — 规则模型
 *
 * 替代 agent-self-heal.ts:148 的固定 confidenceFor 参数：
 *   base = 0.5, step = 0.15（所有错误类别相同）
 *
 * 核心思路：不同错误类别的先验可信度和增长速率不同：
 * - command_not_found / sandbox_blocked：确定性高 → base=0.70, step=0.20（一次就高度确信）
 * - permission_denied：比较确定 → base=0.60, step=0.15
 * - file_not_found：可能是路径拼写 → base=0.50, step=0.15（默认）
 * - timeout / network：可能是偶发 → base=0.30, step=0.10（需要更多重复才确信）
 * - unknown：不确定 → base=0.50, step=0.15（默认）
 *
 * 向后兼容：不传 failureClass 时返回默认参数 { base: 0.5, step: 0.15 }。
 */

import type { FailureClass } from "./agent-self-heal";

/** 默认基础置信度。 */
export const DEFAULT_BASE = 0.5;

/** 默认增长步长。 */
export const DEFAULT_STEP = 0.15;

export type SelfHealParams = {
  /** 基础置信度（首次出现时的初始置信度）。 */
  base: number;
  /** 每多重复一次的增长步长。 */
  step: number;
};

const PARAMS: Record<FailureClass, SelfHealParams> = {
  command_not_found: { base: 0.7, step: 0.2 },
  sandbox_blocked: { base: 0.7, step: 0.2 },
  permission_denied: { base: 0.6, step: 0.15 },
  file_not_found: { base: 0.5, step: 0.15 },
  timeout: { base: 0.3, step: 0.1 },
  network: { base: 0.3, step: 0.1 },
  unknown: { base: 0.5, step: 0.15 },
};

/**
 * 获取指定错误类别的自愈置信度参数。
 *
 * @param failureClass 错误类别（不传时返回默认参数，向后兼容）
 */
export function getSelfHealParams(failureClass?: FailureClass): SelfHealParams {
  if (!failureClass) return { base: DEFAULT_BASE, step: DEFAULT_STEP };
  return PARAMS[failureClass];
}
