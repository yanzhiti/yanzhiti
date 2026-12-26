/**
 * CommandCenter: 跨平台输入模拟器。
 *
 * 指挥端发送的键鼠事件在被控端执行：
 * - Windows: user32 SendInput P/Invoke（真实鼠标点击/滚轮/Unicode 键入）
 * - macOS: osascript（需辅助功能权限）
 * - Linux: xdotool
 *
 * 历史教训（不要回退）：
 * - Windows 早期用 SendKeys('{Left}') 模拟鼠标点击——{Left} 是**方向键**，
 *   SendKeys 根本不支持鼠标事件，点击是假的。必须走 SendInput mouse 事件。
 * - SendKeys 不支持中文等 Unicode 文本，非 ASCII 键入必须走
 *   KEYEVENTF_UNICODE 的 SendInput。
 * - PowerShell 命令含 C# 源码与特殊字符时，argv 引号转义极易碎；
 *   统一用 -EncodedCommand（UTF-16LE base64）彻底绕开引号问题。
 *
 * 移植自 03 的 agent-screenshot.ts 子进程模式。
 */
import { logEvent } from "../../app-log";
import { spawn } from "../../proc";

function platform(): "darwin" | "linux" | "win32" {
  return process.platform as "darwin" | "linux" | "win32";
}

export type InputEvent =
  | { type: "mouse-move"; x: number; y: number }
  | {
      type: "mouse-click";
      x: number;
      y: number;
      button: "left" | "right" | "middle";
      doubleClick?: boolean;
    }
  | { type: "mouse-scroll"; x: number; y: number; deltaX: number; deltaY: number }
  | { type: "key-press"; key: string; modifiers?: string[] }
  | { type: "key-type"; text: string };

async function execAsync(
  cmd: string[],
  timeoutMs = 3000,
): Promise<{ exitCode: number; stderr: string }> {
  try {
    const proc = spawn(cmd, { stdout: "ignore", stderr: "pipe", stdin: "ignore" });
    const timer = setTimeout(() => {
      try {
        proc.kill();
      } catch {}
    }, timeoutMs);
    try {
      const stderr = await new Response(proc.stderr).text();
      const exitCode = await proc.exited;
      return { exitCode, stderr };
    } finally {
      clearTimeout(timer);
    }
  } catch (e) {
    return { exitCode: -1, stderr: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * 模拟一次输入事件。
 */
export async function simulateInput(event: InputEvent): Promise<{ ok: boolean; error?: string }> {
  const plat = platform();

  try {
    switch (plat) {
      case "win32":
        return await simulateWindows(event);
      case "darwin":
        return await simulateMacOS(event);
      case "linux":
        return await simulateLinux(event);
      default:
        return { ok: false, error: `不支持的平台: ${plat}` };
    }
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    logEvent({ level: "warn", source: "input-sim", event: "simulate.error", message: msg });
    return { ok: false, error: msg };
  }
}

// ── Windows: user32 SendInput P/Invoke（经 -EncodedCommand，免引号转义） ──

/** C# 辅助类：真实鼠标事件 + Unicode 键入。含 MOUSEINPUT 联合体补齐，
 *  保证 x64 下 Marshal.SizeOf(INPUT)=40 与系统一致（小了 SendInput 会失败）。 */
const WIN32_INPUT_CS = `
using System;
using System.Runtime.InteropServices;
public static class YzInput {
  [StructLayout(LayoutKind.Sequential)] struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Sequential)] struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Explicit)] struct InputUnion { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; }
  [StructLayout(LayoutKind.Sequential)] struct INPUT { public uint type; public InputUnion u; }
  [DllImport("user32.dll", SetLastError = true)] static extern uint SendInput(uint n, INPUT[] inputs, int cb);
  [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
  const uint KEYUP = 2, UNICODE = 4, WHEEL = 0x0800;
  public static int SendText(string text) {
    int sent = 0;
    foreach (char c in text) {
      INPUT down = new INPUT(); down.type = 1; down.u.ki.wScan = (ushort)c; down.u.ki.dwFlags = UNICODE;
      INPUT up = new INPUT(); up.type = 1; up.u.ki.wScan = (ushort)c; up.u.ki.dwFlags = UNICODE | KEYUP;
      INPUT[] a = new INPUT[] { down, up };
      if (SendInput(2, a, Marshal.SizeOf(typeof(INPUT))) == 2) sent++;
    }
    return sent;
  }
  public static bool Move(int x, int y) { return SetCursorPos(x, y); }
  public static void Click(string button, int x, int y, bool dbl) {
    SetCursorPos(x, y);
    uint df = button == "right" ? 8u : button == "middle" ? 32u : 2u;
    uint uf = button == "right" ? 16u : button == "middle" ? 64u : 4u;
    int times = dbl ? 2 : 1;
    for (int i = 0; i < times; i++) {
      INPUT d = new INPUT(); d.type = 0; d.u.mi.dwFlags = df;
      INPUT u = new INPUT(); u.type = 0; u.u.mi.dwFlags = uf;
      SendInput(2, new INPUT[] { d, u }, Marshal.SizeOf(typeof(INPUT)));
      if (dbl) System.Threading.Thread.Sleep(60);
    }
  }
  public static void Wheel(int notches) {
    INPUT e = new INPUT(); e.type = 0; e.u.mi.mouseData = (uint)(notches * 120); e.u.mi.dwFlags = WHEEL;
    SendInput(1, new INPUT[] { e }, Marshal.SizeOf(typeof(INPUT)));
  }
}
`;

const ADD_TYPE_SNIPPET = `
if (-not ('YzInput' -as [type])) {
  Add-Type -TypeDefinition $yzCs
}
`;

function psEncodedCommand(script: string): string {
  return Buffer.from(script, "utf16le").toString("base64");
}

async function runPowerShellScript(
  script: string,
  timeoutMs = 8000,
): Promise<{ exitCode: number; stderr: string }> {
  const full = `$yzCs = @'\n${WIN32_INPUT_CS.trim()}\n'@\n${ADD_TYPE_SNIPPET}\n${script}`;
  return execAsync(
    ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", psEncodedCommand(full)],
    timeoutMs,
  );
}

function b64Arg(text: string): string {
  return Buffer.from(text, "utf8").toString("base64");
}

async function simulateWindows(event: InputEvent): Promise<{ ok: boolean; error?: string }> {
  switch (event.type) {
    case "mouse-move": {
      const ix = Math.round(Number(event.x));
      const iy = Math.round(Number(event.y));
      if (!Number.isFinite(ix) || !Number.isFinite(iy))
        return { ok: false, error: `无效坐标: (${event.x}, ${event.y})` };
      const r = await runPowerShellScript(`[void][YzInput]::Move(${ix}, ${iy})`);
      if (r.exitCode !== 0) return { ok: false, error: `SetCursorPos failed: ${r.stderr}` };
      return { ok: true };
    }
    case "mouse-click": {
      const ix = Math.round(Number(event.x));
      const iy = Math.round(Number(event.y));
      if (!Number.isFinite(ix) || !Number.isFinite(iy))
        return { ok: false, error: `无效坐标: (${event.x}, ${event.y})` };
      const btn = event.button === "left" ? "left" : event.button === "right" ? "right" : "middle";
      const dbl = event.doubleClick === true ? "$true" : "$false";
      const r = await runPowerShellScript(`[YzInput]::Click('${btn}', ${ix}, ${iy}, ${dbl})`);
      if (r.exitCode !== 0) return { ok: false, error: `SendInput(mouse) failed: ${r.stderr}` };
      return { ok: true };
    }
    case "mouse-scroll": {
      // deltaY 单位 = 滚轮格（notch），正 = 向上；x/y 先移动光标让目标窗口获得位置
      const notches = Math.round(Number(event.deltaY));
      if (!Number.isFinite(notches) || notches === 0)
        return { ok: false, error: `无效滚动量: ${event.deltaY}` };
      const ix = Number.isFinite(Number(event.x)) ? Math.round(Number(event.x)) : null;
      const iy = Number.isFinite(Number(event.y)) ? Math.round(Number(event.y)) : null;
      const movePart = ix !== null && iy !== null ? `[void][YzInput]::Move(${ix}, ${iy})\n` : "";
      const r = await runPowerShellScript(`${movePart}[YzInput]::Wheel(${notches})`);
      if (r.exitCode !== 0) return { ok: false, error: `SendInput(wheel) failed: ${r.stderr}` };
      return { ok: true };
    }
    case "key-press": {
      const prefix = winModifierPrefix(event.modifiers);
      if (prefix === null)
        return { ok: false, error: "SendKeys 不支持 Windows 键（win/meta），请改用其它修饰键。" };
      const key = winKeyToken(event.key);
      const psCmd = `Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SendKeys]::SendWait('${prefix}${key.replace(/'/g, "''")}')`;
      const r = await execAsync(["powershell", "-NoProfile", "-Command", psCmd]);
      if (r.exitCode !== 0) return { ok: false, error: `SendInput failed: ${r.stderr}` };
      return { ok: true };
    }
    case "key-type": {
      const text = event.text;
      if (!text) return { ok: true };
      // 纯 ASCII 走 SendKeys（快）；含中文等 Unicode 必须走 KEYEVENTF_UNICODE
      if (/^[\x20-\x7E\r\n\t]+$/.test(text)) {
        const escaped = text
          .replace(/'/g, "''")
          .replace(/[{}]/g, (c) => (c === "{" ? "{{" : "}}"))
          .replace(/[\\^%~+()]/g, (c) => `{${c}}`)
          .replace(/\r?\n/g, "{ENTER}")
          .replace(/\t/g, "{TAB}");
        const psCmd = `Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SendKeys]::SendWait('${escaped}')`;
        const r = await execAsync(["powershell", "-NoProfile", "-Command", psCmd]);
        if (r.exitCode !== 0) return { ok: false, error: `SendKeys failed: ${r.stderr}` };
        return { ok: true };
      }
      const normalized = text.replace(/\r\n/g, "\n").replace(/\n/g, "\r");
      const r = await runPowerShellScript(
        `$t = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('${b64Arg(normalized)}'))\n$n = [YzInput]::SendText($t)\nif ($n -lt $t.Length) { exit 2 }`,
        8000 + Math.min(text.length * 40, 20000),
      );
      if (r.exitCode === 2)
        return { ok: false, error: "部分字符被前台窗口丢弃（焦点变化？），键入未完整送达。" };
      if (r.exitCode !== 0) return { ok: false, error: `SendInput(unicode) failed: ${r.stderr}` };
      return { ok: true };
    }
  }
}

/** SendKeys 修饰键前缀：^=Ctrl %=Alt +=Shift；win/meta 不支持，返回 null 表示错误。 */
function winModifierPrefix(modifiers?: string[]): string | null {
  let s = "";
  for (const m of modifiers ?? []) {
    const k = m.toLowerCase();
    if (k === "ctrl" || k === "control") s += "^";
    else if (k === "alt") s += "%";
    else if (k === "shift") s += "+";
    else if (k === "win" || k === "meta" || k === "cmd" || k === "command") return null;
  }
  return s;
}

/** SendKeys 键名映射；单字符特殊键加花括号防语法冲突。 */
function winKeyToken(key: string): string {
  const keyMap: Record<string, string> = {
    Enter: "{ENTER}",
    Tab: "{TAB}",
    Escape: "{ESC}",
    Backspace: "{BS}",
    Delete: "{DEL}",
    Home: "{HOME}",
    End: "{END}",
    PageUp: "{PGUP}",
    PageDown: "{PGDN}",
    ArrowUp: "{UP}",
    ArrowDown: "{DOWN}",
    ArrowLeft: "{LEFT}",
    ArrowRight: "{RIGHT}",
    F1: "{F1}",
    F2: "{F2}",
    F3: "{F3}",
    F4: "{F4}",
    F5: "{F5}",
    F6: "{F6}",
    F7: "{F7}",
    F8: "{F8}",
    F9: "{F9}",
    F10: "{F10}",
    F11: "{F11}",
    F12: "{F12}",
  };
  if (keyMap[key]) return keyMap[key];
  if (key.length === 1 && "+^%~(){}".includes(key)) return `{${key}}`;
  return key;
}

// ── macOS: osascript ──
async function simulateMacOS(event: InputEvent): Promise<{ ok: boolean; error?: string }> {
  let cmd: string[] = [];

  switch (event.type) {
    case "mouse-move":
      cmd = [
        "osascript",
        "-e",
        `tell application "System Events" to set position of the mouse to {${event.x}, ${event.y}}`,
      ];
      break;
    case "mouse-click":
      cmd = [
        "osascript",
        "-e",
        `tell application "System Events" to click at {${event.x}, ${event.y}}`,
      ];
      break;
    case "key-type":
      cmd = [
        "osascript",
        "-e",
        `tell application "System Events" to keystroke "${event.text.replace(/"/g, '\\"')}"`,
      ];
      break;
    case "key-press": {
      const usingClause = macUsingClause(event.modifiers);
      if (usingClause === null)
        return { ok: false, error: `未知修饰键: ${(event.modifiers ?? []).join(",")}` };
      const named = macKeyCode(event.key);
      if (named > 0) {
        cmd = [
          "osascript",
          "-e",
          `tell application "System Events" to key code ${named}${usingClause}`,
        ];
      } else if (event.key.length === 1) {
        cmd = [
          "osascript",
          "-e",
          `tell application "System Events" to keystroke "${event.key.replace(/"/g, '\\"')}"${usingClause}`,
        ];
      } else {
        return { ok: false, error: `未知按键: ${event.key}` };
      }
      break;
    }
    case "mouse-scroll": {
      // AppleScript 无滚轮原语；退化为 Page Up / Down 键码（116/121）
      const named = event.deltaY > 0 ? 116 : 121;
      cmd = ["osascript", "-e", `tell application "System Events" to key code ${named}`];
      break;
    }
  }

  if (cmd.length === 0) return { ok: true };
  const result = await execAsync(cmd);
  if (result.exitCode !== 0) return { ok: false, error: `osascript failed: ${result.stderr}` };
  return { ok: true };
}

/** macOS 修饰键 → AppleScript using 子句；未知修饰键返回 null。 */
function macUsingClause(modifiers?: string[]): string | null {
  const map: Record<string, string> = {
    ctrl: "control",
    control: "control",
    cmd: "command",
    command: "command",
    meta: "command",
    win: "command",
    alt: "option",
    option: "option",
    shift: "shift",
  };
  const parts: string[] = [];
  for (const m of modifiers ?? []) {
    const k = map[m.toLowerCase()];
    if (!k) return null;
    parts.push(`${k} down`);
  }
  return parts.length ? ` using {${parts.join(", ")}}` : "";
}

function macKeyCode(key: string): number {
  const map: Record<string, number> = {
    Enter: 36,
    Tab: 48,
    Escape: 53,
    Delete: 51,
    Backspace: 51,
    Home: 115,
    End: 119,
    PageUp: 116,
    PageDown: 121,
    ArrowUp: 126,
    ArrowDown: 125,
    ArrowLeft: 123,
    ArrowRight: 124,
    F5: 96,
    F6: 97,
    F7: 98,
    F8: 100,
    F9: 101,
    F10: 109,
    F11: 103,
    F12: 111,
  };
  return map[key] ?? 0;
}

// ── Linux: xdotool ──
async function simulateLinux(event: InputEvent): Promise<{ ok: boolean; error?: string }> {
  let cmd: string[] = [];

  switch (event.type) {
    case "mouse-move":
      cmd = ["xdotool", "mousemove", String(event.x), String(event.y)];
      break;
    case "mouse-click": {
      const button = event.button === "left" ? "1" : event.button === "right" ? "3" : "2";
      const repeat = event.doubleClick ? "--repeat 2" : "";
      cmd = (
        ["xdotool", "mousemove", String(event.x), String(event.y), "click"] as string[]
      ).concat(repeat ? repeat.split(" ") : [], [button]);
      break;
    }
    case "key-type":
      cmd = ["xdotool", "type", event.text];
      break;
    case "key-press": {
      const k = linuxKeyToken(event.key);
      if (!k) return { ok: false, error: `未知按键: ${event.key}` };
      const mods = linuxModifierTokens(event.modifiers);
      if (mods === null)
        return { ok: false, error: `未知修饰键: ${(event.modifiers ?? []).join(",")}` };
      cmd = ["xdotool", "key", [...mods, k].join("+")];
      break;
    }
    case "mouse-scroll":
      cmd = ["xdotool", "click", event.deltaY > 0 ? "4" : "5"];
      break;
  }

  if (cmd.length === 0) return { ok: true };
  const result = await execAsync(cmd);
  if (result.exitCode !== 0) return { ok: false, error: `xdotool failed: ${result.stderr}` };
  return { ok: true };
}

/** Linux 键名 → xdotool keysym；未知返回 null。 */
function linuxKeyToken(key: string): string | null {
  const map: Record<string, string> = {
    Enter: "Return",
    Tab: "Tab",
    Escape: "Escape",
    Backspace: "BackSpace",
    Delete: "Delete",
    Home: "Home",
    End: "End",
    PageUp: "Page_Up",
    PageDown: "Page_Down",
    ArrowUp: "Up",
    ArrowDown: "Down",
    ArrowLeft: "Left",
    ArrowRight: "Right",
  };
  if (map[key]) return map[key];
  if (key.length === 1) return key;
  return null;
}

/** Linux 修饰键 → xdotool 前缀；未知返回 null。 */
function linuxModifierTokens(modifiers?: string[]): string[] | null {
  const map: Record<string, string> = {
    ctrl: "ctrl",
    control: "ctrl",
    alt: "alt",
    option: "alt",
    shift: "shift",
    cmd: "super",
    command: "super",
    meta: "super",
    win: "super",
  };
  const out: string[] = [];
  for (const m of modifiers ?? []) {
    const k = map[m.toLowerCase()];
    if (!k) return null;
    out.push(k);
  }
  return out;
}
