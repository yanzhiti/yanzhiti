/**
 * 快照记录上限自适应 — 规则模型
 *
 * 替代 agent-snapshots.ts 的固定 MAX_RECORDS = 200。
 *
 * 索引最多保留的快照记录条数。当前记录数接近上限 → 用户是重度快照用户，
 * 提高上限保留更多回退入口。
 *
 * 返回整数，钳位 [50, 500]。
 * 纯函数（每次快照写入时调用，无需缓存）。
 */

/** 默认记录上限（向后兼容的基线）。 */
export const DEFAULT_MAX_RECORDS = 200;

/**
 * 获取自适应快照记录上限。
 *
 * @param currentCount 当前记录数
 */
export function getSnapshotMaxRecords(currentCount: number): number {
  let max = DEFAULT_MAX_RECORDS;

  if (currentCount > 150) {
    max = Math.max(max, 300);
  }
  if (currentCount > 250) {
    max = Math.max(max, 400);
  }

  return Math.max(50, Math.min(500, Math.round(max)));
}
