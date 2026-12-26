/**
 * 模型99：git 操作超时检测器（规则模型）
 *
 * 替代 agent-snapshots.ts 的固定 GIT_TIMEOUT_MS=60_000。
 *
 * 影子 git 仓库的不同子命令耗时差异很大：
 * - init/config/rev-parse：毫秒级
 * - diff/ls-files/log：秒级（只读）
 * - commit：中等
 * - add -A：随工作区文件数线性增长
 * - read-tree --reset：回退，随变更文件数增长
 * - gc：垃圾回收，随仓库对象数增长
 */

export function detectGitTimeoutMs(args: string[]): number {
  const cmd = (args[0] ?? "").toLowerCase();

  if (cmd === "init" || cmd === "config" || cmd === "rev-parse") return 15_000;
  if (cmd === "diff" || cmd === "ls-files" || cmd === "log" || cmd === "status") return 30_000;
  if (cmd === "commit") return 60_000;
  if (cmd === "add") return args.includes("-A") || args.includes("--all") ? 120_000 : 60_000;
  if (cmd === "read-tree" || cmd === "reset") return 120_000;
  if (cmd === "gc") return 180_000;
  return 60_000;
}
