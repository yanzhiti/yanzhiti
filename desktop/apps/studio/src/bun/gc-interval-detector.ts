/**
 * 模型101：GC 节流间隔检测器（规则模型）
 *
 * 替代 agent-snapshots.ts 的固定 GC_MIN_INTERVAL_MS=10min。
 *
 * 影子仓库 GC 节流间隔取决于：
 * - 仓库占用接近阈值 → 正常 10 分钟
 * - 仓库占用远超阈值 → 缩短到 5 分钟（急需清理）
 * - 快照条数接近上限 → 缩短到 5 分钟
 * - 仓库很小且快照少 → 拉长到 20 分钟（不急）
 */

export type GcIntervalInput = {
  /** 当前仓库占用字节数 */
  bytes: number;
  /** GC 字节阈值 */
  bytesThreshold: number;
  /** 当前快照轮数 */
  turns: number;
  /** GC 轮数阈值 */
  turnsThreshold: number;
};

const BASE_MS = 10 * 60_000;
const FLOOR_MS = 3 * 60_000;
const CAP_MS = 30 * 60_000;

export function detectGcMinIntervalMs(input: GcIntervalInput): number {
  let interval = BASE_MS;

  if (input.bytes > input.bytesThreshold * 1.5) interval = Math.min(interval, 5 * 60_000);
  if (input.turns >= input.turnsThreshold * 0.9) interval = Math.min(interval, 5 * 60_000);
  if (input.bytes < input.bytesThreshold * 0.5 && input.turns < input.turnsThreshold * 0.5)
    interval = 20 * 60_000;

  return Math.max(FLOOR_MS, Math.min(interval, CAP_MS));
}
