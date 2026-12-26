/**
 * 模型113：命令风险判定超时检测器（规则模型）
 *
 * 替代 agent-command-risk.ts 的固定 ASSESS_TIMEOUT_MS=10_000。
 *
 * 超时取决于命令长度：
 * - 短命令（<50字）：8s（简单命令秒判）
 * - 中等（<200字）：10s（默认）
 * - 长命令（≥200字）：15s（复杂命令需更多 token）
 */

export function detectAssessTimeout(commandLength: number): number {
  if (commandLength < 50) return 8_000;
  if (commandLength < 200) return 10_000;
  return 15_000;
}
