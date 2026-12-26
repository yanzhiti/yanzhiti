import { describe, expect, test } from "bun:test";
import { mkdtempSync, statSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import {
  collapseCarriageReturns,
  killProcessTree,
  readOutputBounded,
  spawnServerProcess,
} from "./proc";
import { resolveShell } from "../../shared/shell";

/**
 * 进程组是否还存在（不存在 → ESRCH，返回 false）。
 *
 * Windows 上没有进程组概念（负 pid 不合法），只能查进程本身；杀树由
 * killProcessTree 里的 `taskkill /t /f` 负责。
 */
function groupAlive(pid: number): boolean {
  const target = process.platform === "win32" ? pid : -pid;
  try {
    process.kill(target, 0);
    return true;
  } catch {
    return false;
  }
}

/** 跨平台地"跑一条 shell 命令"：Windows 上没有 /bin/sh（写死它只会 ENOENT）。 */
function shellCmd(command: string): string[] {
  const { shell, shellFlag } = resolveShell();
  return [shell, shellFlag, command];
}

/** 跨平台"睡 N 秒"：cmd 没有 sleep，用 ping 凑（每次请求间隔约 1 秒）。 */
function sleepCmd(seconds: number): string {
  return process.platform === "win32"
    ? `ping -n ${seconds + 1} 127.0.0.1 >nul`
    : `sleep ${seconds}`;
}

const tmp = mkdtempSync(path.join(tmpdir(), "yanzhiti-proc-"));

/** 一个"活着就一直往文件里追加"的后台进程 —— 用来证明孙进程真的被杀掉了。 */
function heartbeatCommand(outFile: string): string {
  const script = path.join(tmp, `hb-${Math.random().toString(36).slice(2)}.js`);
  writeFileSync(
    script,
    `const fs = require("fs");\n` +
      `setInterval(() => { try { fs.appendFileSync(${JSON.stringify(outFile)}, "x"); } catch {} }, 100);\n`,
  );
  // Windows 上别自己加引号：Bun.spawn 会再转义一次，cmd 收到就成了 \"...\"。
  const runner =
    process.platform === "win32"
      ? `${process.execPath} ${script}`
      : `"${process.execPath}" "${script}"`;
  // `start /b` 是 cmd 里拉起后台进程的方式（它的 `&` 是**顺序**执行，不是后台）。
  // 注意只把 runner 交给 start —— 后面的"主命令"要由调用方用 & 接上。
  return process.platform === "win32" ? `start /b ${runner}` : runner;
}

function sizeOf(file: string): number {
  try {
    return statSync(file).size;
  } catch {
    return 0;
  }
}

describe("collapseCarriageReturns", () => {
  test("保留 \\r 进度条的最后一段", () => {
    expect(collapseCarriageReturns("10%\r50%\r100%\n")).toBe("100%\n");
    expect(collapseCarriageReturns("no cr")).toBe("no cr");
    expect(collapseCarriageReturns("a\r\nb")).toBe("a\nb");
  });
});

describe("killProcessTree", () => {
  test("杀掉整个进程树（孙进程不再是孤儿）", async () => {
    // 模拟真实形态：启动器（shell） -> 推理进程（心跳脚本）。
    // 只杀直接子进程的话，心跳脚本会活下来 —— 就像 llama.cpp 被 `script` 包起来时
    // 真正的推理进程留成孤儿、显存一直被占。所以这里盯的是**孙进程**的死活，
    // 用"心跳文件是否还在增长"来判断，而不是只看 shell 自己退出没有。
    const beat = path.join(tmp, "heartbeat.log");
    const command = `${heartbeatCommand(beat)} & ${sleepCmd(30)}`;
    const proc = spawnServerProcess(shellCmd(command));
    await Bun.sleep(600);
    const pid = proc.pid;
    expect(pid).toBeGreaterThan(0);
    expect(groupAlive(pid)).toBe(true);
    const running = sizeOf(beat);
    expect(running).toBeGreaterThan(0); // 孙进程确实在跑

    killProcessTree(proc, "SIGKILL");
    await Bun.sleep(800);
    const afterKill = sizeOf(beat);
    await Bun.sleep(600);
    // 文件不再变长 = 孙进程也被收掉了，没有留下孤儿。
    expect(sizeOf(beat)).toBe(afterKill);
  }, 20_000);

  test("传入 null 或已退出的进程不抛错", async () => {
    expect(() => killProcessTree(null)).not.toThrow();
    const proc = spawnServerProcess(shellCmd("exit 0"));
    await proc.exited;
    expect(() => killProcessTree(proc, "SIGTERM")).not.toThrow();
  });
});

describe("spawnServerProcess", () => {
  test("stdout/stderr 可读，退出码可获取", async () => {
    // cmd 里 `;` 不是分隔符（用 `&`），重定向到 stderr 也是 `1>&2`。
    const command =
      process.platform === "win32"
        ? "echo hello & echo err 1>&2 & exit 3"
        : "echo hello; echo err >&2; exit 3";
    const proc = spawnServerProcess(shellCmd(command));
    const [out, err, code] = await Promise.all([
      new Response(proc.stdout).text(),
      new Response(proc.stderr).text(),
      proc.exited,
    ]);
    expect(out.trim()).toBe("hello");
    expect(err.trim()).toBe("err");
    expect(code).toBe(3);
  }, 20_000);
});
describe("readOutputBounded", () => {
  test("多字节字符跨 chunk 不丢字（TextDecoder stream flush）", async () => {
    // "中" 的 UTF-8 是 0xE4 0xB8 0xAD（3 字节）。拆成 [E4 B8] + [AD] 两块，
    // stream:true 模式下第一块保留残余字节，循环后必须 decode() flush 才能拼回完整字符。
    // 修复前缺 flush → 输出含 U+FFFD（替换字符）而非"中"。
    const encoder = new TextEncoder();
    const full = encoder.encode("中");
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(full.subarray(0, 2));
        controller.enqueue(full.subarray(2));
        controller.close();
      },
    });
    const text = await readOutputBounded(stream, Promise.resolve(0));
    expect(text).toBe("中");
    expect(text).not.toContain("\uFFFD");
  });

  test("空流返回空字符串", async () => {
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.close();
      },
    });
    const text = await readOutputBounded(stream, Promise.resolve(0));
    expect(text).toBe("");
  });

  test("完整多字节字符在单 chunk 内正常解码", async () => {
    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode("你好世界"));
        controller.close();
      },
    });
    const text = await readOutputBounded(stream, Promise.resolve(0));
    expect(text).toBe("你好世界");
  });

  test("流在多字节字符中间截断时 flush 输出替换字符而非静默丢弃", async () => {
    // "中" 的 UTF-8 是 [E4 B8 AD]。只 enqueue 前 2 字节就 close，
    // 模拟进程被 kill 在多字节字符中间字节。
    // 有 flush: decoder.decode() 输出 U+FFFD（text.length === 1）
    // 无 flush: 残余字节留在 decoder 内部 buffer 被吞（text.length === 0）
    const encoder = new TextEncoder();
    const full = encoder.encode("中");
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(full.subarray(0, 2));
        controller.close();
      },
    });
    const text = await readOutputBounded(stream, Promise.resolve(0));
    expect(text.length).toBeGreaterThan(0);
  });
});
