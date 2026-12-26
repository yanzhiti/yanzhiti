/**
 * 模型110：Hook 默认超时检测器（规则模型）
 *
 * 替代 agent-hooks.ts 的固定 DEFAULT_TIMEOUT_MS=5000。
 *
 * 超时取决于 hook 事件类型：
 * - session_start：启动时可能做初始化/环境检查，给 10s
 * - user_prompt_submit：每次提问都跑，要快，5s
 */

export function detectHookTimeout(event: string): number {
  if (event === "session_start") return 10_000;
  return 5_000;
}
