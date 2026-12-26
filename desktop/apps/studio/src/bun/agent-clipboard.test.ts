import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { permissionRequestForTool } from "./permissions";
import type { BuiltTool, ToolContext } from "./agent-tools";
import { rmTree } from "./test-support/rm-tree";
import { mockModulePartial } from "./test-mocks";

/**
 * 捕获 darwin 剪贴板命令传给 spawn 的 env（记录后转调真实实现，
 * 下面的行为用例照旧真跑 pbcopy/pbpaste）。必须在 import "./agent-clipboard"
 * 之前注册 —— bun 的静态 import 会先于 mock.module 求值。
 */
const spawnCalls: Array<{ cmd: string[]; env?: Record<string, string> }> = [];

// win32 契约测试用：置为非 null 时 spawn 不真执行（macOS 上没有
// powershell / clip.exe），返回调用方预设的假结果。
let fakeSpawnResult: { stdout: string; stderr: string; exitCode: number } | null = null;
let lastSpawnOptions: { cmd?: string[] } | null = null;
/** fake spawn 记录的 stdin 文本（异步读流，测试里 await 取值）。 */
let lastStdinText: Promise<string> | null = null;

function fakeSubprocess(stdout: string, exitCode = 0) {
  return {
    exited: Promise.resolve(exitCode),
    exitCode,
    stdout: new Response(stdout).body,
    stderr: new Response("").body,
  };
}

// mock.module 会原地改写模块导出对象，必须在注册 mock **之前**把原函数取出来，
// 转调时用保存下来的引用 —— 经 realProc.spawn 动态取值会拿到 mock 自己（无限递归）。
const { spawn: realSpawn, spawnSync: realSpawnSync } = await import("./proc");
await mockModulePartial<typeof import("./proc")>("./proc", {
  spawnSync: ((cmdOrOptions: unknown, options?: unknown) => {
    const opts = (
      Array.isArray(cmdOrOptions) ? options : cmdOrOptions
    ) as { cmd?: string[]; env?: Record<string, string> } | undefined;
    if (opts?.cmd?.[0]?.includes("pbcopy") || opts?.cmd?.[0]?.includes("pbpaste")) {
      spawnCalls.push({ cmd: opts.cmd, env: opts.env });
    }
    return realSpawnSync(cmdOrOptions as never, options as never);
  }) as unknown as typeof import("./proc").spawnSync,
  spawn: ((cmdOrOptions: unknown, options?: unknown) => {
    const opts = (
      Array.isArray(cmdOrOptions) ? options : cmdOrOptions
    ) as { cmd?: string[]; env?: Record<string, string>; stdin?: unknown } | undefined;
    if (fakeSpawnResult) {
      lastSpawnOptions = { cmd: opts?.cmd };
      if (opts?.stdin && typeof opts.stdin !== "string") {
        lastStdinText = new Response(opts.stdin as ReadableStream).text();
      }
      return fakeSubprocess(fakeSpawnResult.stdout, fakeSpawnResult.exitCode) as never;
    }
    if (opts?.cmd?.[0]?.includes("pbcopy") || opts?.cmd?.[0]?.includes("pbpaste")) {
      spawnCalls.push({ cmd: opts.cmd, env: opts.env });
    }
    return realSpawn(cmdOrOptions as never, options as never);
  }) as unknown as typeof import("./proc").spawn,
});

const { buildClipboardTools, readClipboardText, writeClipboardText } = await import(
  "./agent-clipboard"
);

beforeEach(() => {
  spawnCalls.length = 0;
});

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-clip-"));
});

afterEach(async () => {
  await rmTree(workspace);
});

const ctx: ToolContext = {
  get workspace() {
    return workspace;
  },
  allowShell: true,
} as ToolContext;

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((c) => c.text ?? "").join("\n");
}

function findTool(tools: BuiltTool[], name: string): BuiltTool {
  const found = tools.find((t) => t.name === name);
  if (!found) throw new Error(`tool not found: ${name}`);
  return found;
}

/**
 * 探测当前会话能否真的操作系统剪贴板。
 *
 * Windows 上剪贴板 API 需要交互式窗口站：定时任务 / 服务上下文 / 被安全软件
 * 拦截时 Get-Clipboard / Set-Clipboard 会直接 ExternalException（"所请求的
 * 剪贴板操作失败"）。这类环境下 OS 交互用例不是代码回归，而是测不了 ——
 * 与本文件下方 canCreateSymlink() 的处理方式一致：探测能力，不可用就跳过，
 * 交互式环境（开发机 / CI 桌面会话）下仍然真跑。
 */
async function probeClipboardUsable(): Promise<boolean> {
  try {
    const tools = buildClipboardTools(ctx);
    const tool = findTool(tools, "clipboard");
    const probe = "yanzhiti-clipboard-probe";
    const w = await tool.execute("probe", { action: "write", text: probe }, undefined);
    if (!textOf(w).includes("已写入剪贴板")) return false;
    const r = await tool.execute("probe", { action: "read" }, undefined);
    return textOf(r).includes(probe);
  } catch {
    return false;
  }
}

const clipboardUsable = await probeClipboardUsable();
const osClipboardTest = clipboardUsable ? test : test.skip;

describe("clipboard 工具", () => {
  test("buildClipboardTools 返回 clipboard 工具", () => {
    const tools = buildClipboardTools(ctx);
    expect(tools.length).toBe(1);
    expect(tools[0]!.name).toBe("clipboard");
  });

  test("缺少 action 参数时报错", async () => {
    const tools = buildClipboardTools(ctx);
    const tool = findTool(tools, "clipboard");
    const result = await tool.execute("t1", {}, undefined);
    expect(textOf(result)).toContain("需要 action");
  });

  test("未知 action 报错并列出可用操作", async () => {
    const tools = buildClipboardTools(ctx);
    const tool = findTool(tools, "clipboard");
    const result = await tool.execute("t1", { action: "fly" }, undefined);
    expect(textOf(result)).toContain("未知 action");
    expect(textOf(result)).toContain("read");
    expect(textOf(result)).toContain("write");
    expect(textOf(result)).toContain("clear");
  });

  osClipboardTest("write 操作成功写入剪贴板", async () => {
    const tools = buildClipboardTools(ctx);
    const tool = findTool(tools, "clipboard");
    const result = await tool.execute("t1", { action: "write", text: "hello world" }, undefined);
    expect(textOf(result)).toContain("已写入剪贴板");
    expect(textOf(result)).toContain("11 字符");
  });

  osClipboardTest("write 后 read 能读到内容", async () => {
    const tools = buildClipboardTools(ctx);
    const tool = findTool(tools, "clipboard");
    await tool.execute("t1", { action: "write", text: "test content 123" }, undefined);
    const result = await tool.execute("t2", { action: "read" }, undefined);
    expect(textOf(result)).toContain("test content 123");
    // 两次顺序的 OS 剪贴板操作（Windows 上读一次 powershell 就 ~3.2s），
    // 默认 5s 超时不够 —— 曾经稳定超时红。
  }, 20_000);

  osClipboardTest("clear 操作清空剪贴板", async () => {
    const tools = buildClipboardTools(ctx);
    const tool = findTool(tools, "clipboard");
    await tool.execute("t1", { action: "write", text: "temp" }, undefined);
    await tool.execute("t2", { action: "clear" }, undefined);
    const result = await tool.execute("t3", { action: "read" }, undefined);
    expect(textOf(result)).toContain("剪贴板为空");
    // 三次顺序操作（clear 走 powershell，空串不能走 clip.exe 快路径），
    // 默认 5s 超时不够 —— 曾经稳定超时红。
  }, 20_000);

  osClipboardTest("中文写入读回：非 ASCII 走 Unicode 通道，不乱码", async () => {
    const tools = buildClipboardTools(ctx);
    const tool = findTool(tools, "clipboard");
    // 回归：Windows 上非 ASCII 若误走 clip.exe 快路径，按控制台代码页解释
    // stdin 会在非 UTF-8 代码页的机器上乱码 —— 这条钉住"必须回落 powershell"。
    const cjk = "中文剪贴板测试 🎉";
    await tool.execute("t1", { action: "write", text: cjk }, undefined);
    const result = await tool.execute("t2", { action: "read" }, undefined);
    expect(textOf(result)).toContain(cjk);
    // 非 ASCII 写 + 读各一次 powershell（~6.5s），超时给足。
  }, 20_000);

  osClipboardTest("write 不传 text 参数时写入空字符串", async () => {
    const tools = buildClipboardTools(ctx);
    const tool = findTool(tools, "clipboard");
    const result = await tool.execute("t1", { action: "write" }, undefined);
    expect(textOf(result)).toContain("已写入剪贴板");
    expect(textOf(result)).toContain("0 字符");
    // 空串走 powershell 通道（clip.exe 喂空 stdin 是 no-op），单次操作在
    // 本机实测 ~4.6s，贴着默认 5s 超时的边 —— 超时给足防慢机器红。
  }, 20_000);
});

// ---------------------------------------------------------------------------
// macOS 行为规范：pbcopy / pbpaste 没有 locale 时按非 UTF-8 编码转换剪贴板
// 文本（实测 osascript 写入的中文读回变 `??????`）。GUI 应用从 Finder 启动
// 不继承 shell 的 LANG，所以 darwin 的 pbcopy/pbpaste 调用必须**显式携带
// UTF-8 locale env**，不能指望 process.env 里有。
//
// 模拟方式：拦截 ./proc 的 spawnSync（记录 env 后转调真实实现，行为用例照旧
// 真跑 pbcopy/pbpaste）。注意不能靠 delete process.env.LANG 复现 —— bun 的
// 子进程不继承运行时对 process.env 的增删（实测子进程仍看到原值）。
// ---------------------------------------------------------------------------
const describeDarwin = process.platform === "darwin" ? describe : describe.skip;

describeDarwin("darwin 剪贴板命令显式携带 UTF-8 locale env", () => {
  test("readClipboardText 的 pbpaste 调用带 LANG/LC_ALL=en_US.UTF-8", async () => {
    await readClipboardText();
    const call = spawnCalls.find((c) => c.cmd[0]?.endsWith("pbpaste"));
    expect(call, "未发起 pbpaste 调用").toBeDefined();
    expect(call!.env?.LANG).toBe("en_US.UTF-8");
    expect(call!.env?.LC_ALL).toBe("en_US.UTF-8");
  });

  test("writeClipboardText 的 pbcopy 调用带 LANG/LC_ALL=en_US.UTF-8", async () => {
    await writeClipboardText("locale-env 测试");
    const call = spawnCalls.find((c) => c.cmd[0]?.endsWith("pbcopy"));
    expect(call, "未发起 pbcopy 调用").toBeDefined();
    expect(call!.env?.LANG).toBe("en_US.UTF-8");
    expect(call!.env?.LC_ALL).toBe("en_US.UTF-8");
  });

  test("显式 env 保留 PATH 等原有环境变量", async () => {
    await writeClipboardText("x");
    const call = spawnCalls.find((c) => c.cmd[0]?.endsWith("pbcopy"));
    expect(call!.env?.PATH).toBe(process.env.PATH);
  });
});

// ---------------------------------------------------------------------------
// win32 命令契约：PowerShell 与 Node 之间用 base64 传文本，stdout/stdin 里只有
// ASCII，任何控制台代码页（GBK / cp936 / cp437…）下解码结果都一致 —— 之前读路径
// 靠 Get-Clipboard 直接输出、Node 按 UTF-8 解码，中文 Windows 默认 OEM 代码页下
// stdout 是 GBK 字节，中文变乱码；写路径 Out-String 还会附加尾部换行。
// 用假 spawn 钉住命令形态与编解码往返（本机没有 powershell，不能真执行）。
// ---------------------------------------------------------------------------
describe("win32 剪贴板命令契约", () => {
  const originalPlatform = process.platform;
  const useWin32 = () => {
    Object.defineProperty(process, "platform", { value: "win32", configurable: true });
  };

  afterEach(() => {
    Object.defineProperty(process, "platform", { value: originalPlatform, configurable: true });
    fakeSpawnResult = null;
    lastSpawnOptions = null;
    lastStdinText = null;
  });

  test("write：非 ASCII 走 powershell，stdin 是 base64，命令无 Out-String", async () => {
    useWin32();
    fakeSpawnResult = { stdout: "", stderr: "", exitCode: 0 };
    const result = await writeClipboardText("中文剪贴板 🎉");
    expect(result.ok).toBe(true);
    expect(lastSpawnOptions!.cmd?.[0]).toBe("powershell");
    const command = lastSpawnOptions!.cmd?.join(" ") ?? "";
    expect(command).toContain("Set-Clipboard");
    expect(command).not.toContain("Out-String");
    // stdin 必须是 base64：按 UTF-8 解回原文，任何代码页下都无损。
    const stdinText = await lastStdinText!;
    expect(Buffer.from(stdinText, "base64").toString("utf8")).toBe("中文剪贴板 🎉");
  });

  test("write：空串也走 powershell（clip.exe 喂空 stdin 是 no-op）", async () => {
    useWin32();
    fakeSpawnResult = { stdout: "", stderr: "", exitCode: 0 };
    const result = await writeClipboardText("");
    expect(result.ok).toBe(true);
    expect(lastSpawnOptions!.cmd?.[0]).toBe("powershell");
  });

  test("read：stdout base64 按 UTF-8 解码，中文不乱码", async () => {
    useWin32();
    const payload = Buffer.from("中文剪贴板内容 🎉", "utf8").toString("base64");
    fakeSpawnResult = { stdout: payload, stderr: "", exitCode: 0 };
    const result = await readClipboardText();
    expect(result.ok).toBe(true);
    if (result.ok) expect(result.text).toBe("中文剪贴板内容 🎉");
    const command = lastSpawnOptions!.cmd?.join(" ") ?? "";
    expect(command).toContain("Get-Clipboard");
  });

  test("读写走异步 spawn：readClipboardText 返回 Promise，等待期间不阻塞调用方", async () => {
    useWin32();
    fakeSpawnResult = { stdout: "", stderr: "", exitCode: 0 };
    // 异步实现必须立刻返回未定的 Promise（事件循环不被阻塞）；同步实现会直接
    // 卡住整轮调用直到子进程退出。
    const pending = readClipboardText();
    let settled = false;
    void pending.then(() => {
      settled = true;
    });
    await Promise.resolve();
    expect(pending).toBeInstanceOf(Promise);
    // 只是同一宏任务里的落点检查：真正的非阻塞由「实现走 Bun.spawn 而非
    // Bun.spawnSync」保证（上方契约用例钉住 spawn 调用形态）。
    expect(settled).toBe(false);
    await pending;
  });
});

describe("clipboard 权限", () => {
  test("permissionRequestForTool 为 clipboard 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "clipboard",
      args: { action: "write", text: "hello" },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("clipboard");
    expect(req!.pattern).toBe("write");
    expect(req!.title).toContain("剪贴板");
  });

  test("permissionRequestForTool 为 clipboard read 生成请求", () => {
    const req = permissionRequestForTool({
      toolName: "clipboard",
      args: { action: "read" },
      workspace,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("clipboard");
    expect(req!.pattern).toBe("read");
  });
});
