/**
 * Agent 系统信息工具：让 Agent 能获取系统状态信息。
 *
 * 为什么需要这个模块：
 * Agent 在做性能分析、排查问题、决定使用哪个推理引擎时，需要知道
 * 当前 CPU/内存/磁盘/GPU 的使用情况。没有系统信息工具时，Agent 只能
 * 用 bash 调用各种命令——不同平台命令不同，而且输出格式不统一。
 *
 * 设计：
 * - 使用 Node.js os 模块获取 CPU/内存信息；
 * - 磁盘使用通过 fs.statfs 获取（Bun 原生支持）；
 * - 进程列表通过子进程获取（ps / tasklist）；
 * - 返回统一格式的 JSON 数据。
 *
 * 安全：
 * - system_info 是只读工具（无副作用），但信息可能包含路径等敏感数据，
 *   所以仍然是 gated tool。
 */
import os from "node:os";
import { statfsSync } from "fs";
import { Type } from "typebox";
import type { AgentToolResult } from "@earendil-works/pi-agent-core";

import { logEvent } from "./app-log";
import { errorResult, textResult, type BuiltTool, type ToolContext } from "./agent-tools";
import { spawnSync } from "./proc";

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

/** 获取 CPU 信息。 */
function getCpuInfo() {
  const cpus = os.cpus();
  return {
    arch: process.arch,
    cores: cpus.length,
    model: cpus[0]?.model ?? "unknown",
    speed_mhz: cpus[0]?.speed ?? 0,
    loadavg: os.loadavg(), // macOS/Linux only; Windows returns [0,0,0]
  };
}

/** 获取内存信息。 */
function getMemoryInfo() {
  return {
    total_bytes: os.totalmem(),
    free_bytes: os.freemem(),
    used_bytes: os.totalmem() - os.freemem(),
    total_gb: +(os.totalmem() / 1024 / 1024 / 1024).toFixed(2),
    free_gb: +(os.freemem() / 1024 / 1024 / 1024).toFixed(2),
    used_gb: +((os.totalmem() - os.freemem()) / 1024 / 1024 / 1024).toFixed(2),
    usage_pct: +(((os.totalmem() - os.freemem()) / os.totalmem()) * 100).toFixed(1),
  };
}

/** 获取操作系统信息。 */
function getOsInfo() {
  return {
    platform: platform(),
    arch: process.arch as string,
    hostname: os.hostname(),
    type: os.type(),
    release: os.release(),
    uptime_hours: +(os.uptime() / 3600).toFixed(1),
    node_version: process.version,
    bun_version: Bun.version,
    user: os.userInfo().username,
    homedir: os.homedir(),
  };
}

/** 获取磁盘信息（工作区所在磁盘）。 */
function getDiskInfo(workspace: string) {
  try {
    if (typeof statfsSync === "function") {
      const stat = statfsSync(workspace);
      const total = stat.blocks * stat.bsize;
      const free = stat.bavail * stat.bsize;
      const used = total - free;
      return {
        path: workspace,
        total_bytes: total,
        free_bytes: free,
        used_bytes: used,
        total_gb: +(total / 1024 / 1024 / 1024).toFixed(2),
        free_gb: +(free / 1024 / 1024 / 1024).toFixed(2),
        used_gb: +(used / 1024 / 1024 / 1024).toFixed(2),
        usage_pct: total > 0 ? +((used / total) * 100).toFixed(1) : 0,
      };
    }
  } catch {
    // statfsSync 不可用或不支持
  }

  // 回退方案：用 df（macOS/Linux）或 PowerShell（Windows）
  const plat = platform();
  if (plat !== "win32") {
    const result = execSync(["df", "-h", workspace], 3000);
    if (result.exitCode === 0) {
      const lines = result.stdout.trim().split("\n");
      if (lines.length >= 2) {
        const parts = lines[1]!.split(/\s+/);
        return {
          path: workspace,
          filesystem: parts[0] ?? "",
          total: parts[1] ?? "",
          used: parts[2] ?? "",
          available: parts[3] ?? "",
          usage: parts[4] ?? "",
        };
      }
    }
  } else {
    const result = execSync(
      [
        "powershell",
        "-NoProfile",
        "-Command",
        "Get-PSDrive C | Select-Object Used,Free | Format-List",
      ],
      5000,
    );
    if (result.exitCode === 0) {
      return { raw: result.stdout.trim(), note: "PowerShell output (Windows)" };
    }
  }
  return { error: "无法获取磁盘信息" };
}

/** 获取运行中的进程列表（前 N 个最耗资源的）。 */
function getProcessList(limit: number) {
  const plat = platform();
  let result: { stdout: string; exitCode: number };
  if (plat === "win32") {
    // tasklist 输出进程列表
    result = execSync(["tasklist", "/FO", "CSV", "/NH"], 5000);
  } else if (plat === "darwin") {
    // macOS ps 不支持 --sort，用 -m 按内存排序
    result = execSync(["ps", "aux", "-m"], 5000);
  } else {
    // Linux ps 支持 --sort=-%mem
    result = execSync(["ps", "aux", "--sort=-%mem"], 5000);
  }

  if (result.exitCode !== 0) {
    return { error: "无法获取进程列表" };
  }

  const lines = result.stdout
    .trim()
    .split("\n")
    .filter((l) => l.trim());
  return {
    count: lines.length,
    top: lines.slice(0, limit).join("\n"),
  };
}

/**
 * system_info 工具：获取系统状态信息。
 */
export function createSystemInfoTool(ctx: ToolContext): BuiltTool {
  return {
    name: "system_info",
    label: "System info",
    description:
      "Get system information: CPU, memory, disk, OS, and optionally running processes.\n" +
      "Use it to check available resources before running heavy tasks, or diagnose performance issues.\n" +
      "Actions:\n" +
      "- all: Get a summary of all system info (CPU, memory, OS, disk).\n" +
      "- cpu: Get CPU details (cores, model, load average).\n" +
      "- memory: Get memory usage (total, free, used, percentage).\n" +
      "- disk: Get disk usage for the workspace partition.\n" +
      "- os: Get OS information (platform, hostname, uptime).\n" +
      "- processes: Get a list of running processes (top N by memory).",
    parameters: Type.Object({
      action: Type.Optional(
        Type.String({
          description: "What to get: all | cpu | memory | disk | os | processes. Default: all",
        }),
      ),
      process_limit: Type.Optional(
        Type.Number({
          description: "Number of processes to list (for action=processes). Default: 10.",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { action?: string; process_limit?: number },
      _signal?: AbortSignal,
    ): Promise<AgentToolResult<any>> => {
      try {
        const action = params.action?.trim() || "all";

        logEvent({
          level: "info",
          source: "agent",
          event: "system_info.action",
          message: `system_info: ${action}`,
        });

        let report: string;

        switch (action) {
          case "cpu":
            report = formatCpu();
            break;
          case "memory":
            report = formatMemory();
            break;
          case "disk":
            report = formatDisk(ctx.workspace);
            break;
          case "os":
            report = formatOs();
            break;
          case "processes":
            report = formatProcesses(params.process_limit ?? 10);
            break;
          case "all": {
            const parts = [
              "=== 操作系统 ===",
              formatOs(),
              "",
              "=== CPU ===",
              formatCpu(),
              "",
              "=== 内存 ===",
              formatMemory(),
              "",
              "=== 磁盘 ===",
              formatDisk(ctx.workspace),
            ];
            report = parts.join("\n");
            break;
          }
          default:
            return errorResult(
              `未知 action：${action}。可用：all | cpu | memory | disk | os | processes`,
            );
        }

        return textResult(report);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "system_info.failed",
          message: `system_info 失败：${msg}`,
        });
        return errorResult(`system_info 失败：${msg}`);
      }
    },
  };
}

function formatOs(): string {
  const info = getOsInfo();
  return [
    `平台：${info.platform}`,
    `系统：${info.type} ${info.release}`,
    `架构：${info.arch}`,
    `主机名：${info.hostname}`,
    `运行时长：${info.uptime_hours} 小时`,
    `用户：${info.user}`,
    `Node：${info.node_version} | Bun：${info.bun_version}`,
  ].join("\n");
}

function formatCpu(): string {
  const info = getCpuInfo();
  const lines: string[] = [
    `型号：${info.model}`,
    `核心数：${info.cores}`,
    `频率：${info.speed_mhz} MHz`,
  ];
  if (info.loadavg && info.loadavg.length > 0 && info.loadavg[0] !== undefined) {
    lines.push(
      `负载均衡（1/5/15 分钟）：${info.loadavg.map((v: number) => v.toFixed(2)).join(" / ")}`,
    );
  } else {
    lines.push("负载均衡：Windows 不支持");
  }
  return lines.join("\n");
}

function formatMemory(): string {
  const info = getMemoryInfo();
  return [
    `总量：${info.total_gb} GB`,
    `已用：${info.used_gb} GB (${info.usage_pct}%)`,
    `可用：${info.free_gb} GB`,
  ].join("\n");
}

function formatDisk(workspace: string): string {
  const info = getDiskInfo(workspace) as Record<string, unknown>;
  if (typeof info.error === "string") return info.error;
  if (typeof info.total_gb === "number") {
    return [
      `路径：${String(info.path ?? "")}`,
      `总量：${info.total_gb} GB`,
      `已用：${info.used_gb} GB (${info.usage_pct}%)`,
      `可用：${info.free_gb} GB`,
    ].join("\n");
  }
  return JSON.stringify(info, null, 2);
}

function formatProcesses(limit: number): string {
  const info = getProcessList(limit) as Record<string, unknown>;
  if (typeof info.error === "string") return info.error;
  return `共 ${info.count} 个进程（显示前 ${limit} 个）：\n${info.top}`;
}

/** 系统信息工具集。 */
export function buildSystemInfoTools(ctx: ToolContext): BuiltTool[] {
  return [createSystemInfoTool(ctx)];
}
