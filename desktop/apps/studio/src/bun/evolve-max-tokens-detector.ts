/**
 * 模型96：自进化 token 上限检测器（规则模型）
 *
 * 替代 agent-evolve-llm.ts 的固定 EVOLVE_MAX_TOKENS=1024。
 *
 * 自进化的输出 token 上限取决于：
 * - 上下文窗口越大 → 可分配更多输出空间
 * - prompt + systemPrompt 越长 → 剩余空间越少 → 上限要降
 *
 * 两处使用：
 * 1. buildLocalModel()：只有 contextWindow → 按上下文窗口缩放
 * 2. completeWithLocalModel()：有 prompt 长度 → 额外按剩余空间封顶
 */

export type EvolveMaxTokensInput = {
  /** 模型上下文窗口大小 */
  contextWindow: number;
  /** 用户 prompt 字符长度（可选，completeWithLocalModel 时提供） */
  promptLength?: number;
  /** 系统 prompt 字符长度（可选） */
  systemPromptLength?: number;
};

const BASE = 1024;
const FLOOR = 256;
const BASE_CTX = 8192;
const SAFETY_MARGIN = 512;
const CHARS_PER_TOKEN = 4;

export function detectEvolveMaxTokens(input: EvolveMaxTokensInput): number {
  const ctxScaled = Math.round(BASE * Math.min(input.contextWindow / BASE_CTX, 4));

  if (input.promptLength !== undefined) {
    const promptTokens = Math.ceil(input.promptLength / CHARS_PER_TOKEN);
    const systemPromptTokens = input.systemPromptLength
      ? Math.ceil(input.systemPromptLength / CHARS_PER_TOKEN)
      : 0;
    const available = input.contextWindow - promptTokens - systemPromptTokens - SAFETY_MARGIN;
    return Math.max(FLOOR, Math.min(ctxScaled, available));
  }

  return Math.max(FLOOR, ctxScaled);
}
