/**
 * 模型115：用户交互超时检测器（规则模型）
 *
 * 替代 agent-interactions.ts 的固定 DEFAULT_TIMEOUT_MS=600_000。
 *
 * 超时取决于参数预览长度（用户需要多少时间审阅请求）：
 * - 简单请求（<200字）：600s（默认）
 * - 复杂请求（≥200字）：900s（用户需要更多时间审阅长参数）
 */

export function detectInteractionTimeoutMs(argsPreviewLength: number): number {
  if (argsPreviewLength >= 200) return 900_000;
  return 600_000;
}
