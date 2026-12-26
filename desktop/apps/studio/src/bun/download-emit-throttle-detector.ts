/**
 * 模型61：下载进度发射节流自适应检测器
 *
 * 每次 emit 触发 persistTasks（写 settings/DB）并通知所有 listeners。
 * 并发下载越多，进度事件越密集，固定 300ms 节流在高并发时仍会产生
 * 过多 DB 写入和 listener 通知。随并发数适度延长节流可降低写压力。
 *
 * 特征：running = 当前活跃下载数
 * 规则模型（纯函数专家规则，零依赖）：
 *   running ≤ 1 → 300ms（默认）
 *   running ≥ 2 → 400ms
 *   running ≥ 4 → 500ms
 *   running ≥ 8 → 600ms
 *   running ≥ 16 → 800ms（硬上限）
 */
export function detectEmitThrottleMs(running: number): number {
  if (running >= 16) return 800;
  if (running >= 8) return 600;
  if (running >= 4) return 500;
  if (running >= 2) return 400;
  return 300;
}
