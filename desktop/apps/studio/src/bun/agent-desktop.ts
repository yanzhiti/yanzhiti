/**
 * Agent 系统桌面工具：让 Agent 能与操作系统 GUI 交互。
 *
 * 为什么需要这个模块：
 * Agent 经常需要"打开文件夹让用户看"、"弹个通知告诉用户任务完成了"、
 * 或者"打开一个文件用默认程序查看"。没有桌面工具时，Agent 只能在聊天里
 * 告诉用户"请你手动打开文件夹"——这又是典型的"让用户手工操作"。
 *
 * 设计：
 * - open_path：在文件管理器中打开一个目录（或用默认程序打开文件）；
 * - notify：发送系统通知（任务完成、需要关注等）；
 * - open_url：在右侧「浏览器」面板的新标签里打开 URL（必须在会话里可见，
 *   不再跳到系统默认浏览器；面板不可用时直接报错，不回退）；
 * - reveal_file：在文件管理器中高亮显示一个文件（类似 Finder 的 Reveal）。
 *
 * 跨平台实现：
 * - macOS：open / osascript（通知）；
 * - Linux：xdg-open / notify-send；
 * - Windows：explorer.exe / PowerShell toast notification。
 *
 * 安全：
 * - desktop 是 gated tool（权限层要弹窗）：打开路径 / 发送通知有副作用；
 * - 路径要过校验（不能打开凭据目录）。
 */
import { existsSync, statSync } from "fs";
import path from "path";
import { Type } from "typebox";
import type { AgentToolResult } from "@earendil-works/pi-agent-core";

import { logEvent } from "./app-log";
import {
  assertReadable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";
import { spawn } from "./proc";
import { openAgentUrlInPanel } from "./browser-panel";

/** 执行一个命令（异步、超时控制）。超时后 kill 整个进程组。 */
async function execAsync(
  cmd: string[],
  opts?: { timeoutMs?: number },
): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const timeoutMs = opts?.timeoutMs ?? 10_000;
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

/**
 * 命令执行器类型。与 execAsync 同形，测试可注入假实现 ——
 * 单测不该真的拉起 explorer.exe / 浏览器 / 通知（曾经 open_path 的
 * 成功用例在 Windows 上每次全量 bun test 都弹一次「位置不可用」对话框：
 * explorer 把打开请求转交已在运行的 shell 后，测试的 afterEach 已经
 * 把临时工作区删了，shell 慢一步看到已删除的路径）。
 */
export type DesktopExec = (
  cmd: string[],
  opts?: { timeoutMs?: number },
) => Promise<{ stdout: string; stderr: string; exitCode: number }>;

/** desktop 工具的可注入依赖（缺省用真实 execAsync / 右侧面板入口）。 */
export type DesktopToolDeps = {
  exec?: DesktopExec;
  openUrlInPanel?: (url: string) => Promise<{ ok: boolean; error?: string }>;
};

function platform(): "darwin" | "linux" | "win32" {
  return process.platform as "darwin" | "linux" | "win32";
}

/**
 * 在文件管理器中打开目录，或用默认程序打开文件。
 *
 * macOS: `open <path>`（目录 → Finder，文件 → 默认程序）
 * Linux: `xdg-open <path>`
 * Windows: `explorer.exe <path>`（目录 → 资源管理器，文件 → 默认程序）
 */
async function openPath(target: string, exec: DesktopExec): Promise<string> {
  const plat = platform();
  let cmd: string[];
  switch (plat) {
    case "darwin":
      cmd = ["open", target];
      break;
    case "linux":
      cmd = ["xdg-open", target];
      break;
    case "win32":
      cmd = ["explorer.exe", target];
      break;
    default:
      return `不支持的平台：${plat}`;
  }
  const result = await exec(cmd, { timeoutMs: 5000 });
  // explorer.exe 在成功时也可能返回非零退出码（Windows 特性），不拦。
  // xdg-open 在成功时也可能返回非零退出码。只在有 stderr 输出且 exitCode 不是 127（命令不存在）时才报错。
  if (result.exitCode === 127) {
    return `打开路径失败：命令不存在（${cmd[0]}）`;
  }
  if (result.exitCode !== 0 && result.stderr.trim().length > 0) {
    return `打开路径失败（exit ${result.exitCode}）：${result.stderr}`;
  }
  return `已打开：${target}`;
}

/**
 * 在文件管理器中高亮显示一个文件。
 *
 * macOS: `open -R <file>`（在 Finder 中显示）
 * Linux: `xdg-open <dir>`（Linux 没有高亮概念，打开所在目录）
 * Windows: `explorer.exe /select,<file>`（在资源管理器中选中）
 */
async function revealFile(target: string, exec: DesktopExec): Promise<string> {
  const plat = platform();
  let cmd: string[];
  switch (plat) {
    case "darwin":
      cmd = ["open", "-R", target];
      break;
    case "linux":
      // Linux 没有 reveal 概念，打开所在目录
      cmd = ["xdg-open", path.dirname(target)];
      break;
    case "win32":
      // /select,<path> 语法：路径含空格时需用双引号包裹
      cmd = ["explorer.exe", `/select,"${target}"`];
      break;
    default:
      return `不支持的平台：${plat}`;
  }
  const result = await exec(cmd, { timeoutMs: 5000 });
  if (result.exitCode === 127) {
    return `定位文件失败：命令不存在（${cmd[0]}）`;
  }
  if (result.exitCode !== 0 && result.stderr.trim().length > 0) {
    return `定位文件失败（exit ${result.exitCode}）：${result.stderr}`;
  }
  return `已在文件管理器中定位：${target}`;
}

/**
 * 发送系统通知。
 *
 * macOS: osascript display notification
 * Linux: notify-send（libnotify）
 * Windows: PowerShell NotifyIcon ShowBalloonTip（Win10+ 自带）
 */
async function sendNotification(title: string, body: string, exec: DesktopExec): Promise<string> {
  const plat = platform();
  // 转义双引号、反斜杠、换行符（osascript / PowerShell 字符串注入防护）
  const safeTitle = title.replace(/["\\\r\n]/g, "");
  const safeBody = body.replace(/["\\\r\n]/g, " ");
  let cmd: string[];
  switch (plat) {
    case "darwin":
      cmd = ["osascript", "-e", `display notification "${safeBody}" with title "${safeTitle}"`];
      break;
    case "linux":
      cmd = ["notify-send", safeTitle, safeBody];
      break;
    case "win32": {
      // 使用 BurnEffectToast（Win10 1607+ 自带，不需要额外安装运行时）
      // 转义单引号：PowerShell 单引号字符串里用 '' 表示一个单引号
      const psTitle = safeTitle.replace(/'/g, "''");
      const psBody = safeBody.replace(/'/g, "''");
      cmd = [
        "powershell",
        "-NoProfile",
        "-Command",
        `Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; $notify = New-Object System.Windows.Forms.NotifyIcon; $notify.Icon = [System.Drawing.SystemIcons]::Information; $notify.Visible = $true; $notify.ShowBalloonTip(3000, '${psTitle}', '${psBody}', [System.Windows.Forms.ToolTipIcon]::Info); Start-Sleep -Seconds 4; $notify.Dispose()`,
      ];
      break;
    }
    default:
      return `不支持的平台：${plat}`;
  }
  const result = await exec(cmd, { timeoutMs: 8000 });
  if (result.exitCode !== 0) {
    // 通知失败不应当阻塞 Agent
    logEvent({
      level: "warn",
      source: "agent",
      event: "desktop.notify.failed",
      message: `系统通知失败（exit ${result.exitCode}）：${result.stderr}`,
    });
    return `系统通知发送失败（可能缺少相关组件），但不影响任务。`;
  }
  return `已发送通知：${title}`;
}

// ---------------------------------------------------------------------------
// 工具定义
// ---------------------------------------------------------------------------

/**
 * desktop 工具：让 Agent 能与操作系统 GUI 交互。
 *
 * 这是一个 gated tool（需要权限放行）：打开路径 / 发送通知有副作用。
 *
 * 操作列表：
 * - open_path: 在文件管理器中打开目录或用默认程序打开文件
 * - reveal_file: 在文件管理器中高亮显示文件
 * - notify: 发送系统通知
 * - open_url: 在右侧浏览器面板的新标签里打开 URL（不可用时报错，不回退系统浏览器）
 */
export function createDesktopTool(ctx: ToolContext, deps: DesktopToolDeps = {}): BuiltTool {
  const exec: DesktopExec = deps.exec ?? execAsync;
  const openUrlInPanel = deps.openUrlInPanel ?? openAgentUrlInPanel;
  return {
    name: "desktop",
    label: "Desktop",
    description:
      "Interact with the OS desktop: open folders, reveal files, send notifications, open URLs in the right-side browser panel.\n" +
      "Actions:\n" +
      "- open_path: Open a directory in the file manager, or open a file with its default application.\n" +
      "- reveal_file: Reveal a file in the file manager (highlight it).\n" +
      "- notify: Send a system notification (title + body).\n" +
      "- open_url: Open a public http(s) URL in a new tab of the right-side browser panel. " +
      "Fails with an actionable error if the panel browser is disabled or unavailable; never falls back to the system browser.\n\n" +
      "Use open_path when the user needs to see a file or folder you created. " +
      "Use notify when a long task finishes and the user should be alerted.",
    parameters: Type.Object({
      action: Type.String({
        description: "The action to perform: open_path | reveal_file | notify | open_url",
      }),
      path: Type.Optional(
        Type.String({
          description:
            "File or directory path (for action=open_path / reveal_file). " +
            "Relative to workspace or absolute.",
        }),
      ),
      url: Type.Optional(
        Type.String({
          description:
            "Public http(s) URL to open in a right-side browser panel tab (for action=open_url).",
        }),
      ),
      title: Type.Optional(
        Type.String({
          description: "Notification title (for action=notify).",
        }),
      ),
      body: Type.Optional(
        Type.String({
          description: "Notification body text (for action=notify).",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: {
        action: string;
        path?: string;
        url?: string;
        title?: string;
        body?: string;
      },
      _signal?: AbortSignal,
    ): Promise<AgentToolResult<any>> => {
      try {
        const action = params.action?.trim();
        if (!action) return errorResult("desktop 需要 action 参数。");

        logEvent({
          level: "info",
          source: "agent",
          event: "desktop.action",
          message: `desktop: ${action}`,
          detail: { action, path: params.path, url: params.url },
        });

        switch (action) {
          case "open_path": {
            const rawPath = params.path?.trim();
            if (!rawPath) return errorResult("open_path 需要 path 参数。");
            const target = resolvePath(ctx.workspace, rawPath);
            assertReadable(ctx, target, _toolCallId);
            if (!existsSync(target)) return errorResult(`路径不存在：${target}`);
            const msg = await openPath(target, exec);
            return textResult(msg);
          }
          case "reveal_file": {
            const rawPath = params.path?.trim();
            if (!rawPath) return errorResult("reveal_file 需要 path 参数。");
            const target = resolvePath(ctx.workspace, rawPath);
            assertReadable(ctx, target, _toolCallId);
            if (!existsSync(target)) return errorResult(`文件不存在：${target}`);
            if (!statSync(target).isFile())
              return errorResult(`reveal_file 需要指向一个文件，而不是目录：${target}`);
            const msg = await revealFile(target, exec);
            return textResult(msg);
          }
          case "notify": {
            const title = params.title?.trim() || "YANZHITI DESK Agent";
            const body = params.body?.trim() || "";
            if (!body) return errorResult("notify 需要 body 参数（通知正文）。");
            const msg = await sendNotification(title, body, exec);
            return textResult(msg);
          }
          case "open_url": {
            const url = params.url?.trim();
            if (!url) return errorResult("open_url 需要 url 参数。");
            // 校验 URL 协议
            try {
              const parsed = new URL(url);
              if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
                return errorResult("open_url 只支持 http/https URL。");
              }
            } catch {
              return errorResult(`无效的 URL：${url}`);
            }
            const opened = await openUrlInPanel(url);
            if (!opened.ok) return errorResult(opened.error ?? "右侧浏览器面板打开失败");
            return textResult(`已在右侧浏览器面板打开：${url}`);
          }
          default:
            return errorResult(
              `未知 action：${action}。可用：open_path / reveal_file / notify / open_url`,
            );
        }
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "desktop.action.failed",
          message: `desktop 失败：${msg}`,
        });
        return errorResult(`desktop 失败：${msg}`);
      }
    },
  };
}

/** 桌面工具集。 */
export function buildDesktopTools(ctx: ToolContext, deps: DesktopToolDeps = {}): BuiltTool[] {
  return [createDesktopTool(ctx, deps)];
}
