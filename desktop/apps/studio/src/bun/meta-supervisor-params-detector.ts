/**
 * 模型49：元代理提案参数自适应（规则模型，纯函数）。
 *
 * 替代 agent-meta-supervisor.ts 固定 MAX_PROPOSALS=3 / META_MAX_TOKENS=1000。
 *
 * 特征：totalProposals（历史提案总数），approvedCount（已通过数），rejectedCount（已拒绝数）。
 *
 * 规则：
 * - 提案多(>30)且通过率低(<20%)→少提案(2)+少token(600)（质量差，节省资源）
 * - 提案多且通过率高(>50%)→多提案(5)+多token(1500)（质量好，多生成）
 * - 提案少(<5)→默认（仍在收集数据）
 * - 拒绝率高(>70%)→少提案(2)（别浪费审批队列）
 */

export type MetaSupervisorParams = {
  /** 每轮最多提案数。 */
  maxProposals: number;
  /** 提案 token 上限。 */
  maxTokens: number;
};

/**
 * 根据历史提案统计返回自适应参数。
 *
 * @param totalProposals 历史提案总数
 * @param approvedCount 已通过数
 * @param rejectedCount 已拒绝数
 * @returns 自适应参数
 */
export function getMetaSupervisorParams(
  totalProposals: number,
  approvedCount: number,
  rejectedCount: number,
): MetaSupervisorParams {
  let maxProposals = 3;
  let maxTokens = 1000;

  if (totalProposals < 5) {
    return { maxProposals, maxTokens };
  }

  const approvalRate = totalProposals > 0 ? approvedCount / totalProposals : 0;
  const rejectionRate = totalProposals > 0 ? rejectedCount / totalProposals : 0;

  if (totalProposals > 30 && approvalRate < 0.2) {
    maxProposals = 2;
    maxTokens = 600;
  }

  if (approvalRate > 0.5) {
    maxProposals = 5;
    maxTokens = 1500;
  }

  if (rejectionRate > 0.7 && maxProposals > 2) {
    maxProposals = 2;
  }

  return { maxProposals, maxTokens };
}
