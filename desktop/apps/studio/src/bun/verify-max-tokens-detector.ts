/**
 * 模型103：KB 校验 token 上限检测器（规则模型）
 *
 * 替代 kb-verify.ts 的固定 VERIFY_MAX_TOKENS=2048。
 *
 * 校验输出 token 上限取决于：
 * - 断言句数：每句一个 JSON 对象（约 48 token），加 128 token 开销
 * - 本地模型：上下文窗口较小，适当降低
 */

const PER_SENTENCE_TOKENS = 48;
const OVERHEAD_TOKENS = 128;
const CAP = 4096;
const FLOOR = 512;

export function detectVerifyMaxTokens(sentenceCount: number, isLocal: boolean): number {
  let tokens = sentenceCount * PER_SENTENCE_TOKENS + OVERHEAD_TOKENS;
  if (isLocal) tokens = Math.round(tokens * 0.75);
  return Math.max(FLOOR, Math.min(tokens, CAP));
}
