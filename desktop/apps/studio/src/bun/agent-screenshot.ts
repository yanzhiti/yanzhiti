/**
 * Agent 截屏工具：让 Agent 能截取当前屏幕的截图。
 *
 * 为什么需要这个模块：
 * Agent 在桌面操作中经常需要"看看屏幕上现在有什么"——比如确认窗口是否打开、
 * 对话框内容、应用状态。没有截屏工具时，Agent 只能靠用户描述。
 *
 * 设计：
 * - 截取主屏幕全屏截图，保存为 PNG；
 * - 输出到工作区内指定路径；
 * - 如果 Agent 支持视觉输入，可以配合 view_image 工具查看截图。
 *
 * 跨平台实现：
 * - macOS：screencapture 命令（系统自带）；
 * - Linux：gnome-screenshot / scrot / import（ImageMagick）；
 * - Windows：PowerShell + System.Drawing（系统自带 .NET）。
 *
 * 安全：
 * - screenshot 是 gated tool（权限层要弹窗）：截屏涉及隐私。
 */
import { existsSync } from "fs";
import path from "path";
import { Type } from "typebox";
import type { AgentToolResult } from "@earendil-works/pi-agent-core";

import { logEvent } from "./app-log";
import {
  assertWritable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";
import { spawn } from "./proc";

function platform(): "darwin" | "linux" | "win32" {
  return process.platform as "darwin" | "linux" | "win32";
}

/** 执行一个命令（异步、超时控制）。 */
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
 * 截取屏幕截图并保存到指定路径。
 */
async function captureScreen(outputPath: string): Promise<string> {
  const plat = platform();
  let cmd: string[];
  switch (plat) {
    case "darwin":
      // screencapture -x: 不发声音
      cmd = ["screencapture", "-x", outputPath];
      break;
    case "linux": {
      // 尝试 gnome-screenshot → scrot → import
      const candidates: string[][] = [
        ["gnome-screenshot", "-f", outputPath],
        ["scrot", outputPath],
        ["import", "-window", "root", outputPath],
      ];
      for (const c of candidates) {
        const result = await execAsync(c, { timeoutMs: 5000 });
        if (result.exitCode === 0 && existsSync(outputPath)) return outputPath;
      }
      return `截屏失败：需要安装 gnome-screenshot、scrot 或 ImageMagick（import）。`;
    }
    case "win32": {
      // 使用 PowerShell + System.Drawing 截屏
      const psCmd =
        `Add-Type -AssemblyName System.Windows.Forms;` +
        `Add-Type -AssemblyName System.Drawing;` +
        `$bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds;` +
        `$bmp = New-Object System.Drawing.Bitmap($bounds.Width, $bounds.Height);` +
        `$g = [System.Drawing.Graphics]::FromImage($bmp);` +
        `$g.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size);` +
        `$bmp.Save('${outputPath.replace(/'/g, "''")}');` +
        `$g.Dispose(); $bmp.Dispose()`;
      cmd = ["powershell", "-NoProfile", "-Command", psCmd];
      break;
    }
    default:
      return `不支持的平台：${plat}`;
  }

  if (plat === "win32") {
    const result = await execAsync(cmd, { timeoutMs: 8000 });
    if (result.exitCode !== 0) {
      return `截屏失败（exit ${result.exitCode}）：${result.stderr}`;
    }
  } else {
    // macOS screencapture / Linux 工具在高分辨率多显示器下可能需要更长时间
    const result = await execAsync(cmd, { timeoutMs: 10_000 });
    if (result.exitCode !== 0) {
      return `截屏失败（exit ${result.exitCode}）：${result.stderr}`;
    }
  }

  if (!existsSync(outputPath)) {
    return `截屏失败：截图文件未生成。`;
  }
  return outputPath;
}

/**
 * screenshot 工具：截取当前屏幕。
 */
export function createScreenshotTool(ctx: ToolContext): BuiltTool {
  return {
    name: "screenshot",
    label: "Screenshot",
    description:
      "Capture a screenshot of the primary screen and save it as a PNG file in the workspace.\n" +
      "Use it to see what's currently on screen (verify a window opened, check dialog content, etc.).\n" +
      "After taking the screenshot, use view_image to look at it.\n" +
      "Parameters:\n" +
      "- output: Destination path for the PNG file (relative to workspace). Default: screenshot_<timestamp>.png",
    parameters: Type.Object({
      output: Type.Optional(
        Type.String({
          description:
            "Destination path for the PNG file (relative to workspace). Default: screenshot_<timestamp>.png",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { output?: string },
      _signal?: AbortSignal,
    ): Promise<AgentToolResult<any>> => {
      try {
        const rawOutput = params.output?.trim() || `screenshot_${Date.now()}.png`;
        const outputPath = resolvePath(ctx.workspace, rawOutput);
        assertWritable(ctx, outputPath, _toolCallId);

        // 确保目录存在
        const outDir = path.dirname(outputPath);
        if (!existsSync(outDir)) {
          const fs = await import("fs/promises");
          await fs.mkdir(outDir, { recursive: true });
        }

        logEvent({
          level: "info",
          source: "agent",
          event: "screenshot.start",
          message: `截屏 → ${outputPath}`,
        });

        const result = await captureScreen(outputPath);
        if (!existsSync(result)) {
          return errorResult(result);
        }

        const fs = await import("fs/promises");
        const stat = await fs.stat(outputPath);
        const size = stat.size;

        logEvent({
          level: "info",
          source: "agent",
          event: "screenshot.done",
          message: `截屏完成：${outputPath}（${Math.round(size / 1024)}KB）`,
        });

        return textResult(
          `截屏完成。\n` +
            `保存到：${outputPath}（${Math.round(size / 1024)}KB）\n` +
            `用 view_image 工具查看此截图。`,
        );
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "screenshot.failed",
          message: `screenshot 失败：${msg}`,
        });
        return errorResult(`screenshot 失败：${msg}`);
      }
    },
  };
}

/** 截屏工具集。 */
export function buildScreenshotTools(ctx: ToolContext): BuiltTool[] {
  return [createScreenshotTool(ctx)];
}
