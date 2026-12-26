/**
 * Agent 自检闭环 —— 对应 mu 的 `turn.completion` / AgentScope supervision。
 *
 * 核心理念："声称完成 ≠ 可信交付"。
 *
 * 回合结束前 Judge 判：
 * 1. "声称完成，关键证据齐了吗？"（noul）
 * 2. "回答是否覆盖了用户要求的全部要点？"（noul）
 * 3. "是否有未验证的假设？"（noul）
 *
 * 监督器只 OFF/SHADOW，绝不自行把任务标完成
 * （验证证据由宿主提供，Judge 不替用户做"完成"判定）。
 *
 * 与已有 `agent-verify.ts` 的关系：
 * - `agent-verify.ts` 做的是具体的文件/命令验证（文件存在、编译通过等）；
 * - 这里做的是**语义层面的完整性判断**（证据是否充分、要点是否覆盖）。
 * 两者互补：verify 做客观验证，judgment 做主观判断。
 */
import { judgmentKernel, type JudgeResult } from "./kernel";

export interface TurnCompletionInput {
  /** 用户原始请求。 */
  userRequest: string;
  /** Agent 声称的完成总结。 */
  completionSummary: string;
  /** 本轮执行的工具调用列表（名称 + 摘要）。 */
  toolCalls?: { name: string; summary: string }[];
  /** 会话 id（审计用）。 */
  conversationId?: number;
  /** 消息 id（审计用）。 */
  messageId?: number;
}

export interface TurnCompletionResult {
  /** Judge 结果。 */
  judgment: JudgeResult;
  /** 是否证据充分（noul P(true)）。 */
  isEvidenceSufficient: boolean;
  /** 是否覆盖全部要点（noul P(true)）。 */
  isFullyCovered: boolean;
  /** 是否有未验证假设（noul P(true)）。 */
  hasUnverifiedAssumptions: boolean;
  /** 综合置信度（三个问题的平均置信度）。 */
  overallConfidence: number;
  /** 建议动作："complete" / "review" / "continue"。 */
  recommendation: "complete" | "review" | "continue";
}

/**
 * Agent 回合结束时的自检。
 *
 * 三个 noul 问题：
 * 1. 关键证据是否充分？
 * 2. 回答是否覆盖全部要点？
 * 3. 是否有未验证的假设？
 *
 * SHADOW 模式下只记 Ledger，不干预完成判定。
 * ENFORCE 模式下如果证据不足/要点未覆盖/有未验证假设，返回 "continue" 或 "review"。
 *
 * 注意：这里绝不自行标"完成"——只给出"是否应该信任完成声明"的信号。
 * 最终是否标完成，由调用方（agent.ts）决定。
 */
export async function assessTurnCompletion(
  input: TurnCompletionInput,
): Promise<TurnCompletionResult> {
  const toolCallsStr = (input.toolCalls ?? [])
    .map((tc) => `${tc.name}: ${tc.summary}`)
    .join("\n")
    .slice(0, 1000);

  const result = await judgmentKernel.judge(
    "turn_completion",
    {
      userRequest: input.userRequest.slice(0, 1000),
      completionSummary: input.completionSummary.slice(0, 1000),
      toolCalls: toolCallsStr,
    },
    [
      {
        id: "evidence_sufficient",
        type: "noul",
        proposition: "完成声明有充分的关键证据支持（实际执行了验证步骤，而非仅声称完成）",
        instructions:
          "如果 Agent 说「文件已修复」但没跑编译/测试，判 false；如果跑了 read_file 确认修改，判 true",
      },
      {
        id: "fully_covered",
        type: "noul",
        proposition: "回答覆盖了用户要求的所有要点（没有遗漏用户请求中的任何关键部分）",
        instructions: "如果用户要求「修复 A 和 B」而 Agent 只修了 A，判 false",
      },
      {
        id: "no_unverified_assumptions",
        type: "noul",
        proposition: "完成声明中没有未经验证的假设（所有关键前提都已被实际检查确认）",
        instructions:
          "如果 Agent 假设「路径存在」但没检查，判 false；如果用了 ls/read_file 确认了，判 true",
      },
    ],
    {
      conversationId: input.conversationId,
      messageId: input.messageId,
    },
  );

  const evidenceAnswer = result.answers.find((a) => a.id === "evidence_sufficient");
  const coveredAnswer = result.answers.find((a) => a.id === "fully_covered");
  const assumptionsAnswer = result.answers.find((a) => a.id === "no_unverified_assumptions");

  const isEvidenceSufficient =
    evidenceAnswer?.type === "noul" ? evidenceAnswer.probability > 0.5 : true;
  const isFullyCovered = coveredAnswer?.type === "noul" ? coveredAnswer.probability > 0.5 : true;
  const hasUnverifiedAssumptions =
    assumptionsAnswer?.type === "noul" ? assumptionsAnswer.probability < 0.5 : false;

  const confidences = [evidenceAnswer, coveredAnswer, assumptionsAnswer]
    .filter(Boolean)
    .map((a) => (a!.type === "noul" ? a!.confidence : 0));
  const overallConfidence =
    confidences.length > 0 ? confidences.reduce((s, c) => s + c, 0) / confidences.length : 0;

  // 建议动作
  let recommendation: "complete" | "review" | "continue" = "complete";
  // SHADOW 模式 → pass → 建议 complete（不干预）
  if (result.policies.every((p) => p === "pass")) {
    recommendation = "complete";
  } else if (!isEvidenceSufficient || !isFullyCovered || hasUnverifiedAssumptions) {
    // ENFORCE 模式下发现问题
    if (!isEvidenceSufficient || hasUnverifiedAssumptions) {
      recommendation = "continue";
    } else {
      recommendation = "review";
    }
  }

  return {
    judgment: result,
    isEvidenceSufficient,
    isFullyCovered,
    hasUnverifiedAssumptions,
    overallConfidence,
    recommendation,
  };
}
