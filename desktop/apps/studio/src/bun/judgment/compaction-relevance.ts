/**
 * 上下文压缩升级 —— 从"token 预算 + 关键词抽指令"升级到"按目标语义筛选"。
 *
 * 对齐 mu 的 `tool.admission` / AgentScope 的 `JevContextCompactor`：
 * 用当前任务陈述+约束（已被 `extractKeyInstructions` 抽到）作为 `state`，
 * Judge 逐块判 `noul` 相关性，命中的进上下文、其余无损归档。
 *
 * 与现有 `agent-compaction.ts` 的关系：
 * - `compactMessages` 按 token 预算 + 保护段裁剪（保留头尾）—— 确定性，无语义判断；
 * - 这里在裁剪**之后**或**之前**增加一层语义筛选：把中间被裁掉的消息
 *   用 Judge 判"与当前任务目标是否相关"，相关的保留、不相关的归档。
 * - 先保留"确定性折叠重复"这条（文章实测能减 51% 且无损），再叠语义筛选。
 *
 * 模式：
 * - SHADOW：只记 Ledger 不改裁剪结果，用于观察 Judge 判断质量；
 * - ENFORCE：Judge 判"相关"的消息保留在上下文中，"不相关"的消息被归档。
 *
 * 注意：这是**增强**而非替换现有 compaction 逻辑。compactMessages 仍然先跑，
 * 语义筛选作为可选的叠加层。
 */
import { judgmentKernel, type JudgeResult } from "./kernel";
import type { KeyInstruction } from "../agent-compaction-guard";
import type { RoughMessage } from "../agent-compaction-guard";

export interface CompactionRelevanceInput {
  /** 任务陈述 + 约束（来自 extractKeyInstructions）。 */
  keyInstructions: KeyInstruction[];
  /** 要判断相关性的消息块。 */
  messages: RoughMessage[];
  /** 会话 id（审计用）。 */
  conversationId?: number;
  /** 消息 id（审计用）。 */
  messageId?: number;
}

export interface CompactionRelevanceResult {
  /** Judge 结果（含策略）。 */
  judgment: JudgeResult;
  /** 与任务目标相关的消息索引列表（Judge 判"相关"的）。 */
  relevantIndices: number[];
  /** 与任务目标不相关的消息索引列表（Judge 判"不相关"的）。 */
  irrelevantIndices: number[];
  /** 建议保留的消息列表（相关的 + 保护段）。 */
  keepMessages: RoughMessage[];
  /** 建议归档的消息列表（不相关的）。 */
  archiveMessages: RoughMessage[];
}

/**
 * 对消息列表逐条做语义相关性判定。
 *
 * 对每条消息问一个 noul 问题："这条消息的内容与当前任务目标相关吗？"
 * 然后按 Judge 的概率和策略决定保留/归档。
 *
 * 注意：这里不直接修改消息列表，只返回"建议"——调用方（agent-compaction.ts）
 * 按需采纳。
 *
 * 性能：每条消息一次 Judge 调用。对长会话（50+ 条），延迟可能明显。
 * 因此默认 SHADOW 模式不干预，只在 ENFORCE 模式下实际生效。
 */
export async function assessCompactionRelevance(
  input: CompactionRelevanceInput,
): Promise<CompactionRelevanceResult> {
  if (input.messages.length === 0) {
    return {
      judgment: {
        answers: [],
        policies: [],
        backend: "rule_fallback",
        judgeVersion: "n/a",
        latencyMs: 0,
        fallback: true,
      },
      relevantIndices: [],
      irrelevantIndices: [],
      keepMessages: [],
      archiveMessages: [],
    };
  }

  const taskStatement = input.keyInstructions
    .filter((i) => i.kind === "task")
    .map((i) => i.text)
    .join("；")
    .slice(0, 500);
  const constraints = input.keyInstructions
    .filter((i) => i.kind === "constraint")
    .map((i) => i.text)
    .join("；")
    .slice(0, 500);

  // 为每条消息构造一个 noul 问题
  const questions = input.messages.map((msg, idx) => ({
    id: `msg_${idx}`,
    type: "noul" as const,
    proposition: `第 ${idx + 1} 条消息的内容与以下任务目标相关：${taskStatement}`,
    instructions: constraints
      ? `约束：${constraints}。只判相关性，不判重要性。`
      : "只判相关性，不判重要性。",
  }));

  const result = await judgmentKernel.judge(
    "compaction_relevance",
    {
      taskStatement,
      constraints,
      messageCount: String(input.messages.length),
    },
    questions,
    {
      conversationId: input.conversationId,
      messageId: input.messageId,
    },
  );

  // 按 Judge 的回答分桶
  const relevantIndices: number[] = [];
  const irrelevantIndices: number[] = [];

  for (let i = 0; i < result.answers.length; i++) {
    const answer = result.answers[i]!;
    const policy = result.policies[i] ?? "pass";
    if (answer.type !== "noul") continue;

    // SHADOW 模式（policy = pass）：全部保留，不改裁剪
    if (policy === "pass") {
      relevantIndices.push(i);
      continue;
    }

    // ENFORCE 模式：P(相关) > 0.5 → 保留；P(相关) <= 0.5 → 归档
    if (answer.probability > 0.5) {
      relevantIndices.push(i);
    } else {
      irrelevantIndices.push(i);
    }
  }

  const keepMessages = relevantIndices.map((i) => input.messages[i]!);
  const archiveMessages = irrelevantIndices.map((i) => input.messages[i]!);

  return {
    judgment: result,
    relevantIndices,
    irrelevantIndices,
    keepMessages,
    archiveMessages,
  };
}
