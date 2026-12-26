/**
 * 模型63：终态任务保留上限自适应检测器
 *
 * 下载任务完成/取消后保留在 tasks Map 和持久化 JSON 中，超过上限按 createdAt
 * 淘汰最旧的。用户高频下载时保留更多历史有助于回溯失败原因。
 *
 * 特征：terminalCount = 当前终态任务数（prune 前的值）
 * 规则模型（纯函数专家规则，零依赖）：
 *   terminalCount < 100 → 100（默认）
 *   100 ≤ terminalCount < 200 → 150
 *   200 ≤ terminalCount < 400 → 250
 *   terminalCount ≥ 400 → 400（硬上限）
 *
 * 无振荡设计：每档上限恰好等于下一档门槛，prune 后 terminalCount
 * 落在「cap == count」的稳定点，不会连续触发 prune。
 */
export function detectMaxTerminalTasks(terminalCount: number): number {
  if (terminalCount >= 400) return 400;
  if (terminalCount >= 200) return 250;
  if (terminalCount >= 100) return 150;
  return 100;
}
