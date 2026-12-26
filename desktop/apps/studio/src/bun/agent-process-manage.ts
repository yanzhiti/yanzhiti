/**
 * Agent 进程管理工具：让 Agent 能列出和终止运行中的进程。
 *
 * 为什么需要这个模块：
 * Agent 在管理推理服务器、下载任务、子进程时，需要查看和管理运行中的进程。
 * 没有进程管理工具时，Agent 只能用 bash 调用 ps/tasklist/kill——
 * 这些命令跨平台差异大，而且无法统一处理。
 *
 * 设计：
 * - list: 列出运行中的进程（按内存/CPU 排序）；
 * - kill: 终止指定 PID 的进程。
 *
 * 跨平台实现：
 * - macOS/Linux：ps / kill（系统自带）；
 * - Windows：tasklist / taskkill（系统自带）。
 *
 * 安全：
 * - process_manage 是 gated tool（权限层要弹窗）：终止进程有副作用。
 */
import { Type } from "typebox";
import type { AgentToolResult } from "@earendil-works/pi-agent-core";

import { logEvent } from "./app-log";
import { errorResult, textResult, type BuiltTool, type ToolContext } from "./agent-tools";
import { spawn, spawnSync } from "./proc";

function platform(): "darwin" | "linux" | "win32" {
  return process.platform as "darwin" | "linux" | "win32";
}

/** 执行命令并返回 stdout（同步、超时 5 秒）。 */
function execSync(
  cmd: string[],
  timeoutMs = 5000,
): { stdout: string; stderr: string; exitCode: number } {
  try {
    const proc = spawnSync({
      cmd,
      stdin: "ignore",
      stdout: "pipe",
      stderr: "pipe",
      timeout: timeoutMs,
    });
    return {
      stdout: proc.stdout?.toString("utf8") ?? "",
      stderr: proc.stderr?.toString("utf8") ?? "",
      exitCode: proc.exitCode ?? -1,
    };
  } catch (e) {
    return {
      stdout: "",
      stderr: e instanceof Error ? e.message : String(e),
      exitCode: -1,
    };
  }
}

/** 执行命令（异步、超时控制）。 */
async function execAsync(
  cmd: string[],
  timeoutMs = 10_000,
): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  try {
    const proc = spawn(cmd, {
      stdout: "pipe",
      stderr: "pipe",
      stdin: "ignore",
    });
    const timer = setTimeout(() => {
      try {
        proc.kill();
      } catch {
        /* already exited */
      }
    }, timeoutMs);
    try {
      const [stdout, stderr] = await Promise.all([
        new Response(proc.stdout).text(),
        new Response(proc.stderr).text(),
      ]);
      const exitCode = await proc.exited;
      return { stdout, stderr, exitCode };
    } finally {
      clearTimeout(timer);
    }
  } catch (e) {
    return {
      stdout: "",
      stderr: e instanceof Error ? e.message : String(e),
      exitCode: -1,
    };
  }
}

interface ProcessInfo {
  pid: number;
  name: string;
  cpu: number;
  mem: number;
}

/** 获取运行中的进程列表。 */
function listProcesses(limit: number): ProcessInfo[] | string {
  const plat = platform();
  if (plat === "win32") {
    // wmic 在 Win11 上已被移除，改用 PowerShell Get-Process
    const psCmd =
      "Get-Process | Sort-Object WorkingSet -Descending | Select-Object -First " +
      limit +
      " | ForEach-Object { $_.Id.ToString() + ',' + $_.Name + ',' + $_.WorkingSet64.ToString() }";
    const result = execSync(["powershell", "-NoProfile", "-Command", psCmd], 5000);
    if (result.exitCode !== 0) {
      return `获取进程列表失败（PowerShell exit ${result.exitCode}）：${result.stderr}`;
    }
    const lines = result.stdout
      .trim()
      .split("\n")
      .filter((l) => l.trim());
    const procs: ProcessInfo[] = [];
    for (const line of lines) {
      const parts = line.trim().split(",");
      if (parts.length >= 3) {
        const pid = Number(parts[0] ?? "0");
        const name = parts[1] ?? "";
        const memBytes = Number(parts[2] ?? "0");
        if (pid > 0) {
          procs.push({ pid, name, cpu: 0, mem: memBytes });
        }
      }
    }
    return procs;
  }

  // macOS/Linux: ps aux
  // macOS ps 不支持 --sort，用 -m 按内存排序；Linux 用 --sort=-%mem
  const psCmd = plat === "darwin" ? ["ps", "aux", "-m"] : ["ps", "aux", "--sort=-%mem"];
  const result = execSync(psCmd, 5000);
  if (result.exitCode !== 0) {
    return `获取进程列表失败（ps exit ${result.exitCode}）：${result.stderr}`;
  }
  const lines = result.stdout.trim().split("\n");
  if (lines.length < 2) return [];
  // 跳过表头
  const procs: ProcessInfo[] = [];
  for (const line of lines.slice(1, limit + 1)) {
    const parts = line.trim().split(/\s+/);
    if (parts.length >= 11) {
      const cpu = parseFloat(parts[2] ?? "0");
      const mem = parseFloat(parts[3] ?? "0");
      const name = parts.slice(10).join(" ");
      const pid = parseInt(parts[1] ?? "0", 10);
      if (pid > 0) {
        procs.push({ pid, name, cpu, mem: mem * 1024 * 1024 });
      }
    }
  }
  return procs;
}

/**
 * process_manage 工具：列出或终止进程。
 */
export function createProcessManageTool(_ctx: ToolContext): BuiltTool {
  return {
    name: "process_manage",
    label: "Process manager",
    description:
      "List running processes or kill a process by PID.\n" +
      "Actions:\n" +
      "- list: List running processes (top N by memory usage). Returns PID, name, CPU%, memory.\n" +
      "- kill: Terminate a process by PID. Use with caution.\n\n" +
      "Parameters:\n" +
      "- action: list | kill\n" +
      "- pid: Process ID to kill (for action=kill).\n" +
      "- limit: Max number of processes to list (for action=list). Default: 20.",
    parameters: Type.Object({
      action: Type.String({ description: "list | kill" }),
      pid: Type.Optional(Type.Number({ description: "Process ID to kill (for action=kill)." })),
      limit: Type.Optional(
        Type.Number({ description: "Max processes to list (for action=list). Default: 20." }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { action: string; pid?: number; limit?: number },
      _signal?: AbortSignal,
    ): Promise<AgentToolResult<any>> => {
      try {
        const action = params.action?.trim();
        if (!action) return errorResult("process_manage 需要 action 参数。");
        if (action !== "list" && action !== "kill") {
          return errorResult(`未知 action：${action}。可用：list | kill`);
        }

        logEvent({
          level: "info",
          source: "agent",
          event: "process_manage.action",
          message: `process_manage: ${action}${params.pid ? ` pid=${params.pid}` : ""}`,
        });

        if (action === "list") {
          const limit = params.limit ?? 20;
          if (limit < 1 || limit > 200) {
            return errorResult("limit 范围：1-200。");
          }
          const result = listProcesses(limit);
          if (typeof result === "string") return errorResult(result);
          if (result.length === 0) return textResult("没有运行中的进程。");

          const lines = result.map((p) => {
            const memMB = (p.mem / 1024 / 1024).toFixed(1);
            return `PID ${p.pid}\tCPU ${p.cpu.toFixed(1)}%\tMEM ${memMB}MB\t${p.name}`;
          });
          return textResult(`共 ${result.length} 个进程：\n${lines.join("\n")}`);
        }

        // kill
        const pid = params.pid;
        if (!pid || pid <= 0) {
          return errorResult("kill 需要 pid 参数（正整数）。");
        }

        // 不允许杀掉自己的进程
        if (pid === process.pid) {
          return errorResult("不允许终止当前应用自身的进程。");
        }

        const plat = platform();
        const killCmd =
          plat === "win32"
            ? ["taskkill", "/PID", String(pid), "/F", "/T"]
            : ["kill", "-TERM", String(pid)];

        const result = await execAsync(killCmd, 5000);
        if (result.exitCode !== 0) {
          // 进程可能已经不存在
          if (result.stderr.includes("No such process") || result.stderr.includes("not found")) {
            return errorResult(`进程 ${pid} 不存在或已退出。`);
          }
          return errorResult(`终止进程 ${pid} 失败（exit ${result.exitCode}）：${result.stderr}`);
        }

        logEvent({
          level: "info",
          source: "agent",
          event: "process_manage.killed",
          message: `已终止进程 ${pid}`,
        });

        return textResult(`已终止进程 ${pid}。`);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "process_manage.failed",
          message: `process_manage 失败：${msg}`,
        });
        return errorResult(`process_manage 失败：${msg}`);
      }
    },
  };
}

/** 进程管理工具集。 */
export function buildProcessManageTools(ctx: ToolContext): BuiltTool[] {
  return [createProcessManageTool(ctx)];
}
