/**
 * RAG 验收层 —— 在 BM25+余弦+RRF 之后加 sufficiency + verification 判断。
 *
 * 对齐 SearchJev 的 6 类决策 + mu 的 RAG 闭环：
 * - `sufficiency`：证据够不够？（choice: 继续搜 / 换工具 / 生成回答）
 * - `verification`：结论是否被证据支持？（noul: 回答是否被引用证据支持）
 *
 * 与已有 `kb-verify.ts` 的关系：
 * - `kb-verify.ts` 做的是**事后逐句归因校验**（答案已经生成好了）；
 * - 这里做的是**事前充分性判断**（检索完了、还没生成答案前，判断要不要继续搜）
 *   和**事后结论验证**（答案生成后，判断整体结论是否被证据支持）。
 * 两者互补：kb-verify 精细到每句话，这里做粗粒度的整体判断。
 *
 * 对应 SearchJev 的 6 类决策（这里映射成 choice 问题）：
 * 1. 继续搜索（当前证据不足）
 * 2. 换检索工具/策略（当前工具没找对方向）
 * 3. 生成回答（证据充分）
 * 4. 拒绝回答（证据明确不存在）
 * 5. 追加相关问题（需要澄清用户意图）
 * 6. 合并多轮结果（已有部分答案，需补全）
 */
import { judgmentKernel, type JudgeResult } from "./kernel";

export interface RagSufficiencyInput {
  /** 用户问题。 */
  query: string;
  /** 检索到的证据片段列表。 */
  evidence: string[];
  /** 会话 id（审计用）。 */
  conversationId?: number;
  /** 消息 id（审计用）。 */
  messageId?: number;
}

export interface RagSufficiencyResult {
  /** Judge 结果。 */
  judgment: JudgeResult;
  /** 建议的下一步动作（choice 的 topId）。 */
  recommendedAction: string;
  /** 是否证据充分（recommendedAction = "generate"）。 */
  isSufficient: boolean;
  /** 是否需要继续搜索（recommendedAction = "search_more"）。 */
  needsMoreSearch: boolean;
  /** 置信度。 */
  confidence: number;
}

/** RAG 充分性判断：证据够不够？ */
export async function assessRagSufficiency(
  input: RagSufficiencyInput,
): Promise<RagSufficiencyResult> {
  const evidenceStr = input.evidence.join("\n---\n").slice(0, 2000);

  const result = await judgmentKernel.judge(
    "rag_sufficiency",
    {
      query: input.query.slice(0, 500),
      evidenceCount: String(input.evidence.length),
      evidencePreview: evidenceStr,
    },
    [
      {
        id: "sufficiency",
        type: "choice",
        prompt: `用户问题："${input.query.slice(0, 200)}"。已检索到 ${input.evidence.length} 条证据。请判断下一步该怎么做。`,
        candidates: [
          { id: "generate", text: "证据充分，可以生成回答" },
          { id: "search_more", text: "证据不足，需要继续搜索" },
          { id: "change_tool", text: "当前检索工具/策略不对，需要换方向" },
          { id: "refuse", text: "证据明确不存在，应该拒绝回答" },
          { id: "clarify", text: "用户意图不明确，需要追问澄清" },
          { id: "merge", text: "已有部分答案，需要合并多轮结果" },
        ],
        instructions:
          "基于检索到的证据质量和数量判断。如果证据直接回答了问题，选 generate；如果证据相关但不完整，选 search_more；如果完全无关，选 change_tool 或 refuse。",
      },
    ],
    {
      conversationId: input.conversationId,
      messageId: input.messageId,
    },
  );

  const sufficiencyAnswer = result.answers.find((a) => a.id === "sufficiency");
  const action = sufficiencyAnswer?.type === "choice" ? sufficiencyAnswer.topId : "generate";
  const confidence = sufficiencyAnswer?.confidence ?? 0;

  return {
    judgment: result,
    recommendedAction: action,
    isSufficient: action === "generate",
    needsMoreSearch: action === "search_more",
    confidence,
  };
}

// ── RAG 结论验证 ─────────────────────────────────────────────────────

export interface RagVerificationInput {
  /** 用户问题。 */
  query: string;
  /** 检索到的证据片段列表。 */
  evidence: string[];
  /** 模型生成的回答。 */
  answer: string;
  /** 会话 id（审计用）。 */
  conversationId?: number;
  /** 消息 id（审计用）。 */
  messageId?: number;
}

export interface RagVerificationResult {
  /** Judge 结果。 */
  judgment: JudgeResult;
  /** 回答是否被证据支持（noul P(true)）。 */
  isSupported: boolean;
  /** 置信度。 */
  confidence: number;
}

/** RAG 结论验证：回答是否被证据支持？ */
export async function assessRagVerification(
  input: RagVerificationInput,
): Promise<RagVerificationResult> {
  const evidenceStr = input.evidence.join("\n---\n").slice(0, 2000);

  const result = await judgmentKernel.judge(
    "rag_verification",
    {
      query: input.query.slice(0, 500),
      evidencePreview: evidenceStr,
      answerPreview: input.answer.slice(0, 1000),
    },
    [
      {
        id: "supported",
        type: "noul",
        proposition: "回答的主要结论被检索到的证据直接支持（不是模型自行推测或幻觉）",
        instructions:
          "如果回答中的关键事实性断言都能在证据中找到对应，判 true；如果回答引入了证据中不存在的信息，判 false",
      },
    ],
    {
      conversationId: input.conversationId,
      messageId: input.messageId,
    },
  );

  const supportedAnswer = result.answers.find((a) => a.id === "supported");
  const isSupported = supportedAnswer?.type === "noul" ? supportedAnswer.probability > 0.5 : true;
  const confidence = supportedAnswer?.confidence ?? 0;

  return {
    judgment: result,
    isSupported,
    confidence,
  };
}
