/**
 * 模型116：反思记录 TTL 检测器（规则模型）
 *
 * 替代 agent-reflection-runtime.ts 的固定 REFLECTION_TTL_MS=30天。
 *
 * TTL 取决于失败详情长度（更详细的失败记录更值得长期保留参考）：
 * - 简短失败（<100字）：30天（默认）
 * - 详细失败（≥100字）：45天（详细记录更有参考价值，保留更久）
 */

const DAY_MS = 24 * 60 * 60 * 1000;

export function detectReflectionTtlMs(failureDetailLength: number): number {
  if (failureDetailLength >= 100) return 45 * DAY_MS;
  return 30 * DAY_MS;
}
