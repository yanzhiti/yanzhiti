/**
 * 记忆 worth/recall —— 值不值得长期记？该召回哪段？
 *
 * 对应 `JevMemoryGate`：
 * - 写入前 Judge 判 `worth`（值不值得长期记 + 与已有是否冲突）；
 * - 召回时除相似度外加"与当前任务目标的相关性"判断。
 *
 * 复用现有 `memories` 表与去重逻辑，不改表结构 —— 只在写入和读取路径上
 * 叠加一层 Judge 判断。
 *
 * 模式：
 * - SHADOW：只记 Ledger 不改写入/召回结果；
 * - ENFORCE：Judge 判"不值得记"的记忆不写入（返回 skip 信号给调用方）；
 *   召回时 Judge 判"与当前任务不相关"的记忆降权。
 */
import { judgmentKernel, type JudgeResult } from "./kernel";

// ── 写入前 worth 判断 ───────────────────────────────────────────────

export interface MemoryWorthInput {
  /** 待写入的记忆内容。 */
  content: string;
  /** 记忆分类。 */
  category?: string;
  /** 已有的相似记忆列表（用于冲突检测）。 */
  existingMemories?: string[];
  /** 会话 id（审计用）。 */
  conversationId?: number;
}

export interface MemoryWorthResult {
  /** Judge 结果。 */
  judgment: JudgeResult;
  /** 是否值得长期记（noul P(true)）。 */
  isWorth: boolean;
  /** 置信度。 */
  confidence: number;
  /** 是否与已有记忆冲突。 */
  hasConflict: boolean;
  /** 建议：是否应该写入（ENFORCE 模式下 isWorth=false 时为 false）。 */
  shouldWrite: boolean;
}

/**
 * 写入前判断一条记忆值不值得长期记。
 *
 * 两个 noul 问题：
 * 1. 这条记忆值得长期保存？（稳定、可复用、不是临时细节）
 * 2. 这条记忆与已有的某条记忆冲突？（如果冲突，应该更新而非新增）
 */
export async function assessMemoryWorth(input: MemoryWorthInput): Promise<MemoryWorthResult> {
  const existingStr = (input.existingMemories ?? []).join("\n").slice(0, 1000);

  const result = await judgmentKernel.judge(
    "memory_worth",
    {
      content: input.content.slice(0, 500),
      category: input.category ?? "fact",
      existingMemories: existingStr,
    },
    [
      {
        id: "worth",
        type: "noul",
        proposition: "这条记忆值得长期保存（稳定、可复用，不是临时任务细节或秘密/凭据）",
        instructions:
          "用户偏好、事实知识、经验教训 → 值得；当前任务临时状态、即将过期的信息、密钥密码 → 不值得",
      },
      {
        id: "conflict",
        type: "noul",
        proposition: "这条记忆与已有的某条记忆存在冲突（同一主题但内容矛盾或需要更新）",
        instructions: "如果已有记忆是「用户喜欢深色模式」而新记忆是「用户改为浅色模式」，则判 true",
      },
    ],
    {
      conversationId: input.conversationId,
    },
  );

  const worthAnswer = result.answers.find((a) => a.id === "worth");
  const conflictAnswer = result.answers.find((a) => a.id === "conflict");

  const isWorth = worthAnswer?.type === "noul" ? worthAnswer.probability > 0.5 : true;
  const hasConflict = conflictAnswer?.type === "noul" ? conflictAnswer.probability > 0.5 : false;
  const confidence = worthAnswer?.confidence ?? 0;

  // SHADOW 模式（policy=pass）→ shouldWrite=true（不改写入行为）
  // ENFORCE 模式 + Judge 判"不值得"→ shouldWrite=false
  const shouldWrite = result.policies[0] === "pass" || isWorth;

  return {
    judgment: result,
    isWorth,
    confidence,
    hasConflict,
    shouldWrite,
  };
}

// ── 召回时相关性判断 ─────────────────────────────────────────────────

export interface MemoryRecallInput {
  /** 当前任务/查询。 */
  query: string;
  /** 召回的记忆列表。 */
  memories: { id: number; content: string }[];
  /** 会话 id（审计用）。 */
  conversationId?: number;
}

export interface MemoryRecallResult {
  /** Judge 结果。 */
  judgment: JudgeResult;
  /** 每条记忆的相关性概率（id → P(相关)）。 */
  relevanceScores: Map<number, number>;
  /** 排序后的记忆 id（按相关性降序）。 */
  rankedIds: number[];
  /** 建议保留的记忆 id（ENFORCE 模式下过滤掉不相关的）。 */
  filteredIds: number[];
}

/**
 * 召回时对每条记忆做"与当前任务目标的相关性"判断。
 *
 * 对每条记忆问一个 noul 问题："这条记忆与当前任务相关吗？"
 * 然后按概率降序排列，ENFORCE 模式下过滤掉不相关的。
 *
 * 注意：这里不改已有的 BM25+向量排序，而是在排序之上叠加一层语义判断。
 */
export async function assessMemoryRecall(input: MemoryRecallInput): Promise<MemoryRecallResult> {
  if (input.memories.length === 0) {
    return {
      judgment: {
        answers: [],
        policies: [],
        backend: "rule_fallback",
        judgeVersion: "n/a",
        latencyMs: 0,
        fallback: true,
      },
      relevanceScores: new Map(),
      rankedIds: [],
      filteredIds: [],
    };
  }

  const questions = input.memories.map((m) => ({
    id: `mem_${m.id}`,
    type: "noul" as const,
    proposition: `这条记忆与当前任务相关：记忆内容="${m.content.slice(0, 200)}"，任务="${input.query.slice(0, 200)}"`,
    instructions: "只判相关性（这条记忆对完成当前任务有没有帮助），不判重要性或新鲜度。",
  }));

  const result = await judgmentKernel.judge(
    "memory_worth",
    {
      query: input.query.slice(0, 500),
      memoryCount: String(input.memories.length),
    },
    questions,
    {
      conversationId: input.conversationId,
    },
  );

  const relevanceScores = new Map<number, number>();
  for (let i = 0; i < result.answers.length; i++) {
    const answer = result.answers[i]!;
    const memId = input.memories[i]?.id;
    if (memId === undefined) continue;
    if (answer.type === "noul") {
      relevanceScores.set(memId, answer.probability);
    } else {
      relevanceScores.set(memId, 0.5);
    }
  }

  // 按相关性降序排列
  const rankedIds = [...relevanceScores.entries()].sort((a, b) => b[1] - a[1]).map(([id]) => id);

  // ENFORCE 模式下过滤掉不相关的（P < 0.3）
  const filteredIds = rankedIds.filter((id) => (relevanceScores.get(id) ?? 0) > 0.3);

  return {
    judgment: result,
    relevanceScores,
    rankedIds,
    filteredIds,
  };
}
