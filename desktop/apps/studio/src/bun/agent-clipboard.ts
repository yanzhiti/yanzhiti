/**
 * Agent 剪贴板工具：让 Agent 能读写系统剪贴板。
 *
 * 为什么需要这个模块：
 * Agent 经常需要在不同的应用 / 窗口之间传递数据（比如从浏览器复制一段文本、
 * 再粘贴到另一个窗口里），或者把一段命令的输出"暂存"到剪贴板供用户手动粘贴。
 * 没有剪贴板工具时，Agent 只能把文本输出在聊天里让用户自己复制——这是它
 * "让用户手工操作"的典型场景之一。
 *
 * 设计：
 * - read：读取系统剪贴板的文本内容；
 * - write：把文本写入系统剪贴板；
 * - clear：清空剪贴板。
 *
 * 跨平台实现：
 * - macOS：pbpaste / pbcopy（系统自带），NSPasteboard via osascript（图片）；
 * - Linux：xclip / xsel（需要安装），wl-paste / wl-copy（Wayland）；
 * - Windows：PowerShell Get-Clipboard / Set-Clipboard（系统自带）。
 *
 * 安全：
 * - clipboard 是 gated tool（权限层要弹窗）：写入剪贴板可以影响其他应用粘贴行为；
 * - 读取的剪贴板内容可能包含敏感信息（密码、密钥），工具结果会原样回给模型——
 *   权限描述里标明风险。
 */
import { Type } from "typebox";
import type { AgentToolResult } from "@earendil-works/pi-agent-core";

import { logEvent } from "./app-log";
import { redactSensitive } from "./agent-sensitive-redact";
import { errorResult, textResult, type BuiltTool, type ToolContext } from "./agent-tools";
import { spawn } from "./proc";

// ---------------------------------------------------------------------------
// 跨平台剪贴板命令
// ---------------------------------------------------------------------------

/**
 * darwin 的 pbcopy / pbpaste 必须显式携带 UTF-8 locale：没有 LANG/LC_ALL 时
 * 它们按非 UTF-8 编码转换剪贴板文本（实测 osascript 以真 Unicode 写入的中文
 * 读回变 `??????`）。GUI 应用从 Finder 启动**不继承 shell 的 LANG**，不能指望
 * process.env 里有 —— 所以在这里显式补上，同时保留 PATH 等原有变量。
 * （Windows 的 Unicode 通道见 writeClipboardText win32 分支的注释。）
 */
export const DARWIN_CLIPBOARD_LOCALE = { LANG: "en_US.UTF-8", LC_ALL: "en_US.UTF-8" };

const darwinClipboardEnv = (): Record<string, string> => ({
  ...process.env,
  ...DARWIN_CLIPBOARD_LOCALE,
});

/** 判断当前操作系统。 */
function platform(): "darwin" | "linux" | "win32" {
  return process.platform as "darwin" | "linux" | "win32";
}

/**
 * 执行一个命令并返回 stdout（异步、超时 10 秒）。
 *
 * 剪贴板操作**必须异步**：这是主进程 —— 之前用 Bun.spawnSync 时，Windows 上
 * powershell 冷启动 ~3.2s / 超时 10s，期间整个应用（所有窗口、RPC、菜单）全部
 * 冻结，读剪贴板就成了"点一下卡住十秒"。Bun.spawn 不阻塞事件循环，等待子进程
 * 期间应用照常响应。
 * 10 秒默认超时：Windows 上 powershell 冷启动实测 ~3.2s（本机），
 * 给慢机器 / 安全软件扫描留余量；xclip 首次启动加载 X11 连接也在覆盖内
 * （Linux 候选命令各自传 3s，不受默认值影响）。
 */
async function exec(
  cmd: string[],
  opts?: { input?: string; timeoutMs?: number; env?: Record<string, string> },
): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const timeoutMs = opts?.timeoutMs ?? 10_000;
  try {
    const proc = spawn({
      cmd,
      stdin: opts?.input !== undefined ? (new Response(opts.input).body ?? "ignore") : "ignore",
      stdout: "pipe",
      stderr: "pipe",
      timeout: timeoutMs,
      ...(opts?.env ? { env: opts.env } : {}),
    });
    const [stdout, stderr, exitCode] = await Promise.all([
      new Response(proc.stdout).text(),
      new Response(proc.stderr).text(),
      proc.exited,
    ]);
    return { stdout, stderr, exitCode: exitCode ?? -1 };
  } catch (e) {
    return {
      stdout: "",
      stderr: e instanceof Error ? e.message : String(e),
      exitCode: -1,
    };
  }
}

/** 读取系统剪贴板的文本内容。 */
export async function readClipboardText(): Promise<
  { ok: true; text: string } | { ok: false; error: string }
> {
  const plat = platform();
  let cmd: string[];
  switch (plat) {
    case "darwin":
      cmd = ["pbpaste"];
      break;
    case "win32":
      // stdout 只传 base64（纯 ASCII）：Get-Clipboard 在内存里拿到的是正确的
      // Unicode 字符串，但直接输出时 PowerShell 按 [Console]::OutputEncoding
      // （中文 Windows 默认 GBK）编码字节流，Node 端按 UTF-8 解码就乱码。
      // base64 输出在任何代码页下都逐字节一致，Node 端显式解码（见下）。
      cmd = [
        "powershell",
        "-NoProfile",
        "-Command",
        "$t = Get-Clipboard -Raw; if ($null -ne $t) { [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($t)) }",
      ];
      break;
    case "linux": {
      // 优先用 wl-paste（Wayland），然后 xclip，最后 xsel
      const candidates = [
        ["wl-paste"],
        ["xclip", "-selection", "clipboard", "-o"],
        ["xsel", "--clipboard", "--output"],
      ];
      for (const c of candidates) {
        const result = await exec(c, { timeoutMs: 3000 });
        if (result.exitCode === 0) return { ok: true, text: result.stdout };
      }
      return {
        ok: false,
        error: "Linux 上需要安装 xclip、xsel 或 wl-clipboard（wl-paste）才能读取剪贴板。",
      };
    }
    default:
      return { ok: false, error: `不支持的平台：${plat}` };
  }
  const result = await exec(cmd, plat === "darwin" ? { env: darwinClipboardEnv() } : undefined);
  if (result.exitCode !== 0) {
    return { ok: false, error: `读取剪贴板失败（exit ${result.exitCode}）：${result.stderr}` };
  }
  // win32 的 stdout 是 UTF-8 文本的 base64（见上方 win32 分支注释），在此显式解码。
  if (plat === "win32") {
    return { ok: true, text: Buffer.from(result.stdout.trim(), "base64").toString("utf8") };
  }
  return { ok: true, text: result.stdout };
}

/** 写入文本到系统剪贴板。 */
export async function writeClipboardText(
  text: string,
): Promise<{ ok: true } | { ok: false; error: string }> {
  const plat = platform();
  let cmd: string[];
  switch (plat) {
    case "darwin":
      cmd = ["pbcopy"];
      break;
    case "win32": {
      // 快路径：纯 ASCII 且非空走 clip.exe（实测 ~0.2s，powershell 要 ~3.2s）。
      // 两条硬边界都是实测踩出来的，缺一不可：
      // 1. 空串必须走 powershell —— clip.exe 喂空 stdin 是静默 no-op，剪贴板
      //    原样不动（clear 就废了）；
      // 2. 非 ASCII（CJK / emoji）必须走 powershell —— clip.exe 按控制台代码页
      //    解释 stdin，非 UTF-8 代码页的机器上中文会乱码；Set-Clipboard 才是
      //    真正的 Unicode 通道。
      if (text.length > 0 && !/[^\p{ASCII}]/u.test(text)) {
        const fast = await exec(["clip"], { input: text, timeoutMs: 3000 });
        if (fast.exitCode === 0) return { ok: true };
        // clip.exe 不可用（缺失 / 被安全软件拦）→ 回落下面的 powershell 通道
      }
      // stdin 只传 base64（纯 ASCII）：[Console]::In 按 [Console]::InputEncoding
      // （中文 Windows 默认 GBK）解码字节流，UTF-8 的中文直接喂进去会乱码 ——
      // base64 在任何代码页下解码结果都一致，PowerShell 内部显式按 UTF-8 还原。
      // PowerShell 的 Set-Clipboard -Value 不接受空字符串（PS 5.1 bug），
      // 用管道传入则可以处理空字符串；不能套 Out-String —— 它会附加尾部换行，
      // 写进去的文本和原文差一个 \r\n。
      // PowerShell 5.1 的 Set-Clipboard（含管道）对空字符串会绑定为 null 并抛
      // ArgumentNullException（写入空串失败）；清空剪贴板改走 WinForms Clipboard.Clear()。
      cmd =
        text.length === 0
          ? [
              "powershell",
              "-NoProfile",
              "-Command",
              "Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.Clipboard]::Clear()",
            ]
          : [
              "powershell",
              "-NoProfile",
              "-Command",
              "$b64 = [Console]::In.ReadToEnd().Trim(); $t = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b64)); $t | Set-Clipboard",
            ];
      break;
    }
    case "linux": {
      const candidates = [
        ["wl-copy"],
        ["xclip", "-selection", "clipboard"],
        ["xsel", "--clipboard", "--input"],
      ];
      for (const c of candidates) {
        const result = await exec(c, { input: text, timeoutMs: 3000 });
        if (result.exitCode === 0) return { ok: true };
      }
      return {
        ok: false,
        error: "Linux 上需要安装 xclip、xsel 或 wl-clipboard（wl-copy）才能写入剪贴板。",
      };
    }
    default:
      return { ok: false, error: `不支持的平台：${plat}` };
  }
  const result = await exec(cmd, {
    // win32 的 powershell 通道按 base64 传（见上方 win32 分支注释），其余平台原样传。
    input: plat === "win32" ? Buffer.from(text, "utf8").toString("base64") : text,
    ...(plat === "darwin" ? { env: darwinClipboardEnv() } : {}),
  });
  if (result.exitCode !== 0) {
    return { ok: false, error: `写入剪贴板失败（exit ${result.exitCode}）：${result.stderr}` };
  }
  return { ok: true };
}

/** 清空剪贴板。 */
async function clearClipboard(): Promise<{ ok: true } | { ok: false; error: string }> {
  return writeClipboardText("");
}

// ---------------------------------------------------------------------------
// 工具定义
// ---------------------------------------------------------------------------

/**
 * clipboard 工具：让 Agent 能读写系统剪贴板。
 *
 * 这是一个 gated tool（需要权限放行）：剪贴板可以在不同应用间传递数据，
 * 写入会影响用户在其他应用里的粘贴行为。
 *
 * 操作列表：
 * - read: 读取剪贴板文本
 * - write: 写入文本到剪贴板
 * - clear: 清空剪贴板
 */
export function createClipboardTool(_ctx: ToolContext): BuiltTool {
  return {
    name: "clipboard",
    label: "Clipboard",
    description:
      "Read from or write to the system clipboard. Use it to transfer text between the agent and other applications.\n" +
      "Actions:\n" +
      "- read: Get the current clipboard text content.\n" +
      "- write: Set the clipboard text (overwrites previous content).\n" +
      "- clear: Empty the clipboard.\n\n" +
      "The clipboard is shared with all other applications — writing to it will affect what the user gets when they paste.",
    parameters: Type.Object({
      action: Type.String({
        description: "The action to perform: read | write | clear",
      }),
      text: Type.Optional(
        Type.String({
          description: "Text to write to the clipboard (for action=write).",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { action: string; text?: string },
      _signal?: AbortSignal,
    ): Promise<AgentToolResult<any>> => {
      try {
        const action = params.action?.trim();
        if (!action) return errorResult("clipboard 需要 action 参数。");

        logEvent({
          level: "info",
          source: "agent",
          event: "clipboard.action",
          message: `clipboard: ${action}`,
        });

        switch (action) {
          case "read": {
            const result = await readClipboardText();
            if (!result.ok) return errorResult(result.error);
            const text = result.text;
            if (!text.trim()) return textResult("剪贴板为空。");
            // 07-1 剪贴板敏感数据脱敏（对齐 nanoMuse：密码/密钥/银行卡不能通过 agent 路径输入模型）
            const { text: safeText, redacted } = redactSensitive(text.slice(0, 8000));
            return textResult(
              `剪贴板内容（${text.length} 字符）${redacted.length > 0 ? "（已脱敏）" : ""}：\n${safeText}`,
            );
          }
          case "write": {
            const text = params.text ?? "";
            const result = await writeClipboardText(text);
            if (!result.ok) return errorResult(result.error);
            return textResult(`已写入剪贴板（${text.length} 字符）。`);
          }
          case "clear": {
            const result = await clearClipboard();
            if (!result.ok) return errorResult(result.error);
            return textResult("已清空剪贴板。");
          }
          default:
            return errorResult(`未知 action：${action}。可用：read / write / clear`);
        }
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "clipboard.action.failed",
          message: `clipboard 失败：${msg}`,
        });
        return errorResult(`clipboard 失败：${msg}`);
      }
    },
  };
}

/** 剪贴板工具集。 */
export function buildClipboardTools(ctx: ToolContext): BuiltTool[] {
  return [createClipboardTool(ctx)];
}
