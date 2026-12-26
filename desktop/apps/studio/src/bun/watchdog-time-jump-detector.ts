/**
 * 看门狗巡检间隔跳变检测（纯函数，零依赖，对齐 watchdog-stale-threshold-detector 的惯例）。
 *
 * 系统睡眠/休眠时 watchdog 进程与主进程一起被挂起：唤醒后第一轮 tick 的实测间隔
 * 会远大于 TICK_INTERVAL_MS（2026-12 日志实测到 4.5h / 10.6h 的跳变）。此时心跳
 * stale 的时长 ≈ 睡眠时长，是挂起的自然结果，不是主进程假死 —— 不能据此计数
 * suspect（实测唤醒后 8s 内就被误判崩溃 9 次）。真死的话跳过这一轮后，后续 tick
 * 照常 3 次判定，最多晚 ~6s 发现。
 */
/** 巡检间隔跳变阈值（ms）：正常 tick 2s + GC/调度余量；达到 60s 视为经历过挂起。 */
export const TICK_JUMP_THRESHOLD_MS = 60_000;

/**
 * 判断本轮巡检是否经历了时间跳变（系统睡眠唤醒）。
 *
 * @param sinceLastTickMs 距上一轮 tick 的实测毫秒数；首轮（无上轮）传 0。
 */
export function isTickTimeJump(sinceLastTickMs: number): boolean {
  return sinceLastTickMs >= TICK_JUMP_THRESHOLD_MS;
}
