/**
 * 模型102：KB 校验句数上限检测器（规则模型）
 *
 * 替代 kb-verify.ts 的固定 VERIFY_MAX_SENTENCES=40。
 *
 * 答案越长可能包含越多断言句，上限应随答案长度调整：
 * - 短答案 → 少句子上限（校验意义不大）
 * - 长答案 → 多句子上限（详细回答值得完整校验）
 */

const BASE = 40;
const FLOOR = 10;
const CAP = 100;

export function detectVerifyMaxSentences(answerLength: number): number {
  if (answerLength > 10_000) return Math.min(80, CAP);
  if (answerLength > 5_000) return 60;
  if (answerLength < 500) return Math.max(20, FLOOR);
  return BASE;
}
