import { afterEach, expect, test } from "bun:test";
import { mkdtempSync, rmSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import {
  closeAllTerminals,
  closeTerminal,
  getTerminal,
  listTerminals,
  onTerminalData,
  onTerminalExit,
  resizeTerminal,
  startTerminal,
  writeTerminal,
} from "./terminal-sessions";
import { resolveShell } from "../shared/shell";

/**
 * 跨平台：Windows 的 cmd.exe 在 PTY 里要靠 `\r`（回车）才算"敲下 Enter"，
 * 只发 `\n` 它只会把命令回显出来、不执行 —— 界面上看就像"命令没反应"。
 * Unix 的 bash 用 `\n` 即可，发 `\r\n` 也兼容（ICRNL 把 `\r` 当 `\n`）。
 */
const LINE_END = process.platform === "win32" ? "\r\n" : "\n";

/** 跨平台 shell：Windows 上没有 /bin/sh（写死它只会 ENOENT）。 */
const SHELL = resolveShell().shell;

/**
 * Windows 上删刚被 shell 进程占着的临时目录会撞 EBUSY：子进程退出后句柄释放有延迟，
 * 系统索引 / 实时扫描也会短时占住。退避重试即可，别让与被测逻辑无关的清理把用例判红。
 */
async function safeRmTree(target: string): Promise<void> {
  let lastErr: unknown;
  for (let attempt = 0; attempt < 10; attempt++) {
    try {
      rmSync(target, { recursive: true, force: true });
      return;
    } catch (e) {
      const code = (e as NodeJS.ErrnoException | null)?.code;
      if (code !== "EBUSY" && code !== "EPERM" && code !== "ENOTEMPTY") throw e;
      lastErr = e;
      await new Promise((r) => setTimeout(r, 50 * (attempt + 1)));
    }
  }
  throw lastErr;
}

/**
 * 这台机器能不能开 PTY。
 *
 * 沙箱 / 部分 CI 里 `Failed to open PTY` 是**环境**限制：四条用例会一起红，
 * 而红的原因跟终端会话的逻辑一点关系都没有。先探一次，开不了就整组跳过 ——
 * 比留着四条永远红的用例（或者干脆删掉）都诚实。
 */
async function ptyAvailable(): Promise<boolean> {
  try {
    const dir = mkdtempSync(path.join(tmpdir(), "yanzhiti-pty-probe-"));
    try {
      const info = startTerminal({ cwd: dir, shell: SHELL });
      closeTerminal(info.id);
      return true;
    } finally {
      await safeRmTree(dir);
      closeAllTerminals();
    }
  } catch {
    return false;
  }
}

const ptyTest = (await ptyAvailable()) ? test : test.skip;

/**
 * 侧边面板的终端：真的起一个 shell（PTY），验证
 * 输出能推出来、输入能写进去、尺寸能改、关掉之后会话消失。
 */

const dirs: string[] = [];

function tempDir(): string {
  const dir = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-term-"));
  dirs.push(dir);
  return dir;
}

/** 等一段输出（shell 的启动提示符时机不定，按"出现关键词"等更稳）。 */
function waitForOutput(id: string, needle: string, timeoutMs = 8000): Promise<string> {
  return new Promise((resolve, reject) => {
    let collected = "";
    const timer = setTimeout(() => {
      unsubscribe();
      reject(new Error(`timeout waiting for ${needle}; got: ${collected.slice(0, 200)}`));
    }, timeoutMs);
    const unsubscribe = onTerminalData((payload) => {
      if (payload.id !== id) return;
      collected += payload.data;
      if (collected.includes(needle)) {
        clearTimeout(timer);
        unsubscribe();
        resolve(collected);
      }
    });
  });
}

afterEach(async () => {
  closeAllTerminals();
  for (const dir of dirs.splice(0)) await safeRmTree(dir);
});

ptyTest("起会话 → 写命令 → 输出推回前端", async () => {
  const cwd = tempDir();
  const info = startTerminal({ cwd, cols: 100, rows: 30, shell: SHELL });
  expect(info.cwd).toBe(cwd);
  expect(info.running).toBe(true);

  const typed = writeTerminal(info.id, `echo TERM-OK-2${LINE_END}`);
  expect(typed).toBe(true);

  const output = await waitForOutput(info.id, "TERM-OK-2");
  expect(output).toContain("TERM-OK-2");
});

ptyTest("会话与尺寸都可以改，关掉之后查不到", () => {
  const info = startTerminal({ cwd: tempDir(), shell: SHELL });
  expect(resizeTerminal(info.id, 132, 40)).toBe(true);
  const session = getTerminal(info.id);
  expect(session?.cols).toBe(132);
  expect(session?.rows).toBe(40);
  expect(listTerminals().some((item) => item.id === info.id)).toBe(true);

  closeTerminal(info.id);
  expect(getTerminal(info.id)).toBeNull();
  // 关掉之后再写就没有去处了（不会抛异常）
  expect(writeTerminal(info.id, "echo x\n")).toBe(false);
});

ptyTest("shell 退出会通知界面", async () => {
  const info = startTerminal({ cwd: tempDir(), shell: SHELL });
  const exit = new Promise<{ exitCode: number }>((resolve) => {
    const unsubscribe = onTerminalExit((payload) => {
      if (payload.id !== info.id) return;
      unsubscribe();
      resolve({ exitCode: payload.exitCode });
    });
  });
  writeTerminal(info.id, `exit 0${LINE_END}`);
  const payload = await exit;
  expect(payload.exitCode).toBe(0);
});

ptyTest("工作区不存在时退回家目录（终端不能起不来）", () => {
  const info = startTerminal({ cwd: "/definitely/not/here", shell: SHELL });
  expect(info.cwd).not.toBe("/definitely/not/here");
  expect(info.cwd.length).toBeGreaterThan(1);
  closeTerminal(info.id);
});
