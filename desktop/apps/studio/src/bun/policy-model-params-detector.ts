/**
 * JEV 浏览器策略模型参数自适应 — 规则模型
 *
 * 替代 agent-policy-model.ts 的固定 CANDIDATE_LIMIT=30 / TARGET_FAIL_EXCLUSION=2。
 *
 * 核心思路：
 * - 页面元素多 → 提高菜单候选上限（更多可操作元素需要更多选择）
 * - 页面元素少 → 降低候选上限（没必要列一堆页面级动作）
 * - 会话失败目标多 → 提高排除阈值（更容忍偶发失败）
 *
 * 纯函数（每次决策调用一次，无需缓存）。
 * 注意：MAX_DECISIONS_PER_SESSION 不自适应——它是安全预算上限，
 * 自适应可能放宽安全约束，保持固定值。
 */

/** 默认值（向后兼容的基线）。 */
export const DEFAULT_CANDIDATE_LIMIT = 30;
export const DEFAULT_TARGET_FAIL_EXCLUSION = 2;

export interface PolicyModelParams {
  candidateLimit: number;
  targetFailExclusion: number;
}

/**
 * 获取自适应策略模型参数。
 *
 * @param elementCount 页面元素数
 * @param failedTargetCount 会话中已失败的目标数
 */
export function getPolicyModelParams(
  elementCount: number,
  failedTargetCount: number,
): PolicyModelParams {
  let candidateLimit = DEFAULT_CANDIDATE_LIMIT;
  let targetFailExclusion = DEFAULT_TARGET_FAIL_EXCLUSION;

  // 页面元素多（>50）→ 提高候选上限
  if (elementCount > 50) {
    candidateLimit = 40;
  }

  // 页面元素少（<10）→ 降低候选上限
  if (elementCount < 10) {
    candidateLimit = 20;
  }

  // 会话失败目标多（>5）→ 提高排除阈值（更容忍偶发失败）
  if (failedTargetCount > 5) {
    targetFailExclusion = 3;
  }

  return { candidateLimit, targetFailExclusion };
}
