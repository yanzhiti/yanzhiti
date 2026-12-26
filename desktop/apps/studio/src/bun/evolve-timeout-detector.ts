/**
 * 模型95：自进化超时检测器（规则模型）
 *
 * 替代 agent-evolve-llm.ts 的固定 EVOLVE_TIMEOUT_MS=60_000。
 *
 * 本地弱模型的推理速度受多个因素影响：
 * - 上下文窗口越大 → KV cache 越大 → prefill 越慢
 * - 生成 token 数越多 → 生成阶段越长
 * - prompt 越长 → prefill 越慢
 * - 服务器非应用拉起（仅探测到）→ 可能没有预热 → 加缓冲
 *
 * 规则向上叠加，但封顶 300s（5分钟）—— 超过这个时间一定是出了问题。
 */

export type EvolveTimeoutInput = {
  /** 模型上下文窗口大小（SERVER_CTX_SIZE） */
  contextWindow: number;
  /** 本次调用的最大生成 token 数 */
  maxTokens: number;
  /** 用户 prompt 字符长度 */
  promptLength: number;
  /** 系统 prompt 字符长度（可选） */
  systemPromptLength?: number;
  /** 推理服务是否由应用拉起（status === "running"） */
  serverRunning: boolean;
};

const BASE_MS = 60_000;
const CAP_MS = 300_000;
const BASE_CTX = 8192;
const BASE_MAX_TOKENS = 1024;
const BASE_PROMPT_CHARS = 2000;

export function detectEvolveTimeoutMs(input: EvolveTimeoutInput): number {
  const ctxFactor = Math.max(0, (input.contextWindow - BASE_CTX) / BASE_CTX) * 15_000;
  const tokenFactor = Math.max(0, (input.maxTokens - BASE_MAX_TOKENS) / BASE_MAX_TOKENS) * 20_000;
  const totalPrompt = input.promptLength + (input.systemPromptLength ?? 0);
  const promptFactor = Math.max(0, (totalPrompt - BASE_PROMPT_CHARS) / BASE_PROMPT_CHARS) * 10_000;
  const serverFactor = input.serverRunning ? 0 : 20_000;
  return Math.min(BASE_MS + ctxFactor + tokenFactor + promptFactor + serverFactor, CAP_MS);
}
