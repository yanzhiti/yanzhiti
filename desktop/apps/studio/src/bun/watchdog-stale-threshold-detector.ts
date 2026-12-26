/**
 * 模型70：看门狗心跳stale阈值自适应检测器
 *
 * 心跳超过阈值未更新视为可疑。主进程在"suspended"状态（如大模型下载、
   长任务暂停）时心跳间隔可能拉长，固定 15s 会误判。根据心跳状态调整。
 *
 * 特征：status = 心跳状态 ("running" | "shutdown" | "suspended")
 * 规则模型（纯函数专家规则，零依赖）：
 *   "suspended" → 60s（暂停状态，放宽）
 *   其他 → 35s（默认，ripgrep 30s 超时 + 5s 余量，避免工具调用阻塞时误判）
 */
export function detectStaleThresholdMs(status: "running" | "shutdown" | "suspended"): number {
  if (status === "suspended") return 60_000;
  return 35_000;
}
