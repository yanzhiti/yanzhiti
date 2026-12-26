/**
 * JudgmentKernel 模块入口 —— 统一导出判断内核的公共 API。
 *
 * 外部调用方只需 import { judgmentKernel } from "./judgment"
 * 即可使用全部判断能力。内部模块（backends / ledger / types）也可单独导入。
 *
 * 判断点模块（P1/P2）：
 * - tool-risk-gate：工具调用语义风险门
 * - compaction-relevance：上下文压缩语义筛选
 * - rag-gate：RAG 充分性 + 结论验证
 * - memory-gate：记忆 worth/recall
 * - turn-completion：Agent 自检闭环
 */
// ── 核心 ────────────────────────────────────────────────────────────
export {
  judgmentKernel,
  judge,
  registerJudgmentPoint,
  registerBuiltinPoints,
  setPointMode,
  isPointEnabled,
  getPointConfig,
  type JudgeOptions,
  type JudgeResult,
} from "./kernel";
export { recordJudgment, queryLedger, judgmentStats, type LedgerEntry } from "./ledger";
export { ruleFallbackAnswer, runBackends } from "./backends";

// ── 判断点 ───────────────────────────────────────────────────────────
export { assessToolRisk, type ToolRiskGateInput, type ToolRiskGateResult } from "./tool-risk-gate";
export {
  assessCompactionRelevance,
  type CompactionRelevanceInput,
  type CompactionRelevanceResult,
} from "./compaction-relevance";
export {
  assessRagSufficiency,
  assessRagVerification,
  type RagSufficiencyInput,
  type RagSufficiencyResult,
  type RagVerificationInput,
  type RagVerificationResult,
} from "./rag-gate";
export {
  assessMemoryWorth,
  assessMemoryRecall,
  type MemoryWorthInput,
  type MemoryWorthResult,
  type MemoryRecallInput,
  type MemoryRecallResult,
} from "./memory-gate";
export {
  assessTurnCompletion,
  type TurnCompletionInput,
  type TurnCompletionResult,
} from "./turn-completion";

// ── 类型 ────────────────────────────────────────────────────────────
export type {
  PrimitiveType,
  NoulQuestion,
  ChoiceQuestion,
  ScoreQuestion,
  JudgmentQuestion,
  NoulAnswer,
  ChoiceAnswer,
  ScoreAnswer,
  JudgmentAnswer,
  SystemOneRequest,
  SystemOneResult,
  JudgmentBackend,
  JudgmentMode,
  JudgmentPolicyAction,
  ConfidenceThresholds,
  ConsequenceLevel,
  JudgmentPointConfig,
} from "./types";
export { applyPolicy, DEFAULT_THRESHOLDS } from "./types";
