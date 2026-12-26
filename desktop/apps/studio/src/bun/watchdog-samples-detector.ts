/**
 * 内存看门狗触发采样数自适应 — 规则模型
 *
 * 替代 model-memory-guard.ts 的固定 MEMORY_WATCHDOG_SAMPLES_TO_TRIGGER = 3。
 *
 * 核心思路：连续多少次低内存采样才触发卸载。不同场景下最优值不同：
 * - 多模型驻留 → 提高阈值（卸一个可能不够，且重载昂贵，谨慎）
 * - 单模型驻留 → 降低阈值（快速响应）
 * - 内存极低 → 降低阈值（紧急，不能等）
 * - 内存中度低 → 保持默认
 *
 * 返回整数，钳位 [2, 6]。
 * 纯函数（看门狗每 3s 调一次，无需缓存）。
 */

/** 默认触发采样数（向后兼容的基线）。 */
export const DEFAULT_WATCHDOG_SAMPLES_TO_TRIGGER = 3;

/**
 * 「内存极低」判据：空闲内存低于水位的这个比例时，即便有在途推理回合也必须
 * 立刻卸载模型 —— 整机换页抖动比打断一轮 Agent 更糟。看门狗与采样数规则
 * 共用同一个常量，避免两边口径漂移。
 */
export const CRITICAL_FREE_RATIO = 0.3;

/**
 * 获取自适应触发采样数。
 *
 * @param residentCount 驻留模型数量
 * @param freeBytes 当前空闲内存
 * @param minFreeBytes 内存水位阈值
 */
export function getWatchdogSamplesToTrigger(
  residentCount: number,
  freeBytes: number,
  minFreeBytes: number,
): number {
  let threshold = DEFAULT_WATCHDOG_SAMPLES_TO_TRIGGER;

  // 多模型驻留 → 提高阈值（卸一个可能不够，且重载昂贵）
  if (residentCount > 2) {
    threshold = Math.max(threshold, 5);
  }

  // 单模型驻留 → 降低阈值（快速响应）
  if (residentCount === 1) {
    threshold = Math.min(threshold, 2);
  }

  // 内存极低（< 水位的 30%）→ 紧急，降低阈值
  if (minFreeBytes > 0 && freeBytes < minFreeBytes * CRITICAL_FREE_RATIO) {
    threshold = Math.min(threshold, 2);
  }

  // 钳位到 [2, 6] 并取整
  return Math.max(2, Math.min(6, Math.round(threshold)));
}
