/**
 * 模型服务器变更节流自适应 — 规则模型
 *
 * 替代 model-servers.ts 的固定 CHANGE_THROTTLE_MS = 100。
 *
 * 状态批量推送的节流窗口。监听者越多 → 越积极合并（加大节流），
 * 减少每次变更都触发所有监听者的开销。
 *
 * 返回毫秒，钳位 [50, 500]。
 * 纯函数（每次变更调用一次，无需缓存）。
 */

/** 默认节流毫秒（向后兼容的基线）。 */
export const DEFAULT_CHANGE_THROTTLE_MS = 100;

/**
 * 获取自适应变更节流。
 *
 * @param listenerCount 当前变更监听者数量
 * @param serverCount 当前活动服务器数量
 */
export function getChangeThrottleMs(listenerCount: number, serverCount: number): number {
  let ms = DEFAULT_CHANGE_THROTTLE_MS;

  if (listenerCount > 5) {
    ms = Math.max(ms, 150);
  }
  if (listenerCount > 10) {
    ms = Math.max(ms, 200);
  }

  if (serverCount > 3) {
    ms = Math.max(ms, 150);
  }
  if (serverCount > 8) {
    ms = Math.max(ms, 250);
  }

  return Math.max(50, Math.min(500, Math.round(ms)));
}
