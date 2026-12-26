/**
 * 模型50：hook上下文限制自适应（规则模型，纯函数）。
 *
 * 替代 agent-hooks.ts 固定 MAX_CONTEXT_PER_HOOK=8KB / MAX_CONTEXT_TOTAL=16KB。
 *
 * 特征：hookCount（当前事件配置的 hook 数）。
 *
 * 规则：
 * - 1个hook→per-hook 16KB + total 16KB（单 hook 可用全部预算）
 * - 2-3个hook→默认 per-hook 8KB + total 16KB
 * - 4+个hook→per-hook 4KB + total 20KB（多 hook 分摊预算，总量略增）
 */

export type HookContextLimits = {
  /** 单条 hook 上下文上限（字符）。 */
  maxContextPerHook: number;
  /** 合计上下文上限（字符）。 */
  maxContextTotal: number;
};

/**
 * 根据 hook 数量返回自适应上下文限制。
 *
 * @param hookCount 当前事件配置的 hook 数
 * @returns 自适应限制
 */
export function getHookContextLimits(hookCount: number): HookContextLimits {
  if (hookCount <= 1) {
    return { maxContextPerHook: 16 * 1024, maxContextTotal: 16 * 1024 };
  }
  if (hookCount >= 4) {
    return { maxContextPerHook: 4 * 1024, maxContextTotal: 20 * 1024 };
  }
  return { maxContextPerHook: 8 * 1024, maxContextTotal: 16 * 1024 };
}
