/**
 * 记忆归档天数自适应 — 规则模型
 *
 * 替代 memory.ts 的固定 ARCHIVE_AFTER_DAYS = 120。
 *
 * 长期未被使用且不够重要的记忆归档天数。记忆越多 → 越积极归档（缩短天数），
 * 记忆越少 → 越保守（延长天数，避免清空小库）。
 *
 * 返回整数天数，钳位 [30, 365]。
 * 纯函数（每次维护调用一次，无需缓存）。
 */

/** 默认归档天数（向后兼容的基线）。 */
export const DEFAULT_ARCHIVE_AFTER_DAYS = 120;

/**
 * 获取自适应归档天数。
 *
 * @param activeCount 当前活跃记忆总数
 */
export function getArchiveAfterDays(activeCount: number): number {
  let days = DEFAULT_ARCHIVE_AFTER_DAYS;

  if (activeCount > 500) {
    days = Math.min(days, 60);
  }
  if (activeCount > 200) {
    days = Math.min(days, 90);
  }

  if (activeCount < 50) {
    days = Math.max(days, 180);
  }
  if (activeCount < 20) {
    days = Math.max(days, 365);
  }

  return Math.max(30, Math.min(365, Math.round(days)));
}
