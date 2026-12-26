/**
 * Hook输出上限自适应 — 规则模型
 *
 * 替代 agent-hooks.ts 的固定 HOOK_MAX_OUTPUT_BYTES = 1MB。
 *
 * Hook 进程 stdout/stderr 的读取上限。超时越长的 hook 可能产出越多，
 * 超时越短的 hook 不需要那么大的缓冲。
 *
 * 返回字节数，钳位 [256KB, 8MB]。
 * 纯函数（每条 hook 调用一次，无需缓存）。
 */

const KB = 1024;
const MB = KB * 1024;

/** 默认输出上限（向后兼容的基线）。 */
export const DEFAULT_HOOK_MAX_OUTPUT_BYTES = 1 * MB;

/**
 * 获取自适应 Hook 输出上限。
 *
 * @param timeoutMs hook 超时毫秒数
 */
export function getHookMaxOutputBytes(timeoutMs: number): number {
  let bytes = DEFAULT_HOOK_MAX_OUTPUT_BYTES;

  if (timeoutMs > 30000) {
    bytes = Math.max(bytes, 2 * MB);
  }
  if (timeoutMs > 60000) {
    bytes = Math.max(bytes, 4 * MB);
  }

  if (timeoutMs < 2000) {
    bytes = Math.min(bytes, 512 * KB);
  }

  return Math.max(256 * KB, Math.min(8 * MB, Math.round(bytes)));
}
