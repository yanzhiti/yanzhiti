/**
 * 模型87：证据字符预算自适应。
 *
 * 原固定常量 VERIFY_EVIDENCE_CHAR_BUDGET = 12_000 对一切场景一视同仁。
 * 但证据预算应随答案长度和可用证据条数伸缩：
 * - 答案越长 → 待核查断言越多 → 需要更多证据来交叉验证
 * - 可用证据条数越多 → 检索命中丰富 → 可以放更多证据
 *
 * 规则：base 6K + 每百字答案 200 + 每条证据 200，夹紧 [4K, 20K]
 */
export interface EvidenceBudgetFeatures {
  /** 答案字符数。 */
  answerChars: number;
  /** 可用证据条数（citationEvidence / knowledgeSearchEvidence 的 parts.length）。 */
  partCount: number;
}

const BASE = 6_000;
const PER_HUNDRED_ANSWER_CHARS = 200;
const PER_PART = 200;
const MIN = 4_000;
const MAX = 20_000;

export function detectEvidenceBudget(features: EvidenceBudgetFeatures): number {
  const budget =
    BASE + (features.answerChars / 100) * PER_HUNDRED_ANSWER_CHARS + features.partCount * PER_PART;
  return Math.max(MIN, Math.min(MAX, Math.round(budget)));
}
