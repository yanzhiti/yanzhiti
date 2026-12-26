/**
 * 模型93：GUI 拉起等待时长自适应。
 *
 * 原固定常量 GUI_LAUNCH_WAIT_MS = 20_000（20 秒）。
 * 但等待时长应随机器性能和历史经验伸缩：
 * - CPU 核多 → 机器快，GUI 启动快，可以少等
 * - CPU 核少 → 机器慢，需要多等
 * - 曾超时过 → 机器可能确实慢，加时间
 *
 * 规则：base 20s，按核数和超时历史加减，夹紧 [10s, 60s]
 */
export interface GuiLaunchWaitFeatures {
  /** CPU 逻辑核数。 */
  cpuCores: number;
  /** 上次拉起是否因超时失败。 */
  hadPriorTimeout: boolean;
}

const BASE_MS = 20_000;
const MIN_MS = 10_000;
const MAX_MS = 60_000;

export function detectGuiLaunchWaitMs(features: GuiLaunchWaitFeatures): number {
  let ms = BASE_MS;

  if (features.cpuCores >= 8) {
    ms -= 5_000;
  } else if (features.cpuCores <= 2) {
    ms += 10_000;
  }

  if (features.hadPriorTimeout) {
    ms += 5_000;
  }

  return Math.max(MIN_MS, Math.min(MAX_MS, ms));
}
