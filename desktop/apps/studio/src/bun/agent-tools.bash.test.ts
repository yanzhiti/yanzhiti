import { describe, expect, test } from "bun:test";

import { buildAgentTools } from "./agent-tools";

function bashTool(opts?: { commandTimeoutMs?: number }) {
  const tools = buildAgentTools({
    workspace: process.cwd(),
    allowShell: true,
    ...opts,
  });
  const tool = tools.find((item) => item.name === "bash");
  if (!tool) throw new Error("bash tool not found");
  return tool;
}

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((c) => c.text ?? "").join("\n");
}

/**
 * 跨平台「睡 N 秒」命令。
 *
 * Windows 的 cmd 没有 `sleep`，而 `timeout /t` 在非交互（stdin 被 ignore）下会
 * 立刻返回、根本不计时；`ping -n N+1 127.0.0.1` 是唯一稳定的选择（每次请求约
 * 间隔 1 秒，实测 N=3 耗时 2.19s），且能被杀进程组。
 *
 * 没有它，下面两条测超时 / 中止的用例在 Windows 上会退化成"'sleep' 不是内部或
 * 外部命令"—— 命令秒退，超时与中止逻辑根本没被执行到，等于没测。
 */
function sleepCmd(seconds: number): string {
  return process.platform === "win32"
    ? `ping -n ${seconds + 1} 127.0.0.1 >nul`
    : `sleep ${seconds}`;
}

describe("bash 工具", () => {
  /**
   * 回归：命令里带 `&` 拉起后台进程时，后台进程会继承 stdout 管道。
   * 老实现直接 `new Response(proc.stdout).text()` 等 EOF —— 后台进程不死就永远等不到，
   * 工具（以及整轮 Agent）会永久卡住，120 秒的超时也救不回来（定时器早就跑完了）。
   */
  test("后台进程占着 stdout 时也立刻返回，不等管道 EOF", async () => {
    const tool = bashTool();
    const started = Date.now();
    /**
     * POSIX 的 `&` 才是真后台；Windows 的 cmd 里 `&` 是**顺序**执行 —— 直接写
     * `sleep 3 & echo spawned` 会在 Windows 上变成"先睡 3 秒再 echo"，于是这条
     * 反而卡在 3 秒上超时（本机实测 3.4s > 2s 阈值）。Windows 用 `start /b`
     * 拉起一个继承控制台（也就继承了 stdout 管道）的后台进程。
     */
    const command =
      process.platform === "win32"
        ? `start /b ${sleepCmd(3)} & echo spawned`
        : `sleep 3 & echo spawned`;
    const result = await tool.execute("t1", { command }, undefined);
    const elapsed = Date.now() - started;

    expect(textOf(result)).toContain("spawned");
    expect(elapsed).toBeLessThan(2000);
  }, 20_000);

  test("超时终止整条进程组：后台孙进程不会变成孤儿", async () => {
    const tool = bashTool({ commandTimeoutMs: 400 });
    const started = Date.now();
    // 注：Windows 的 cmd 里 `&` 是顺序执行而非后台，但这里要的就是"命令跑得比
    // 超时久"，顺序执行同样成立。
    const result = await tool.execute(
      "t2",
      { command: `${sleepCmd(37)} & ${sleepCmd(37)}` },
      undefined,
    );
    const elapsed = Date.now() - started;

    expect(elapsed).toBeLessThan(3000);
    expect(textOf(result)).toContain("已连同子进程一起终止");

    // SIGKILL 进程组后不应再有残留（老实现只杀 shell，子进程会活下来）。
    // 残留检查依赖 pgrep，Windows 上没有，跳过（超时本身上面已断言）。
    if (process.platform !== "win32") {
      await Bun.sleep(300);
      const leftover = Bun.spawnSync(["pgrep", "-f", "sleep 37"]);
      expect(leftover.stdout.toString().trim()).toBe("");
    }
  });

  test("用户点停止：命令被终止并在结果里说明", async () => {
    const controller = new AbortController();
    const tool = bashTool();
    const pending = tool.execute("t3", { command: sleepCmd(30) }, controller.signal);
    setTimeout(() => controller.abort(), 100);

    const result = await pending;
    expect(textOf(result)).toContain("已随本次运行停止一并终止");
  });

  test("普通命令照常返回输出与退出码", async () => {
    const tool = bashTool();
    const result = await tool.execute("t4", { command: "echo hello && exit 3" }, undefined);
    const text = textOf(result);
    expect(text).toContain("hello");
    expect(text).toContain("[exit 3]");
  });

  /**
   * 上面那条用的是 `echo` —— 在 Windows 上它是 **cmd 的内置命令**，不经过
   * fork/exec，因此哪怕把子进程 spawn 成 detached 它也照样有输出。真实命令
   * （git / node / python…）没有一个是内置的：detached + stdio pipe 在 Windows 上
   * 会让它们的 stdout **整段变空、退出码还是 0**，Agent 于是"跑什么都没回显"。
   * 这条专门用外部程序钉住它，防止只测 echo 造成的假绿。
   */
  test("外部程序（不是 shell 内置命令）的输出也要拿得到", async () => {
    const tool = bashTool();
    // 两个坑，都是踩过才知道：
    // 1. 不带路径引号 —— `cmd /c "<以引号开头>"` 会走 cmd 那套"剥首尾引号"的特殊
    //    规则，把整条命令当成程序名（这是另一回事，别在这条里混进来测）。
    // 2. 标记字符串**不能原样出现在命令行里**：工具会把命令本身回显进结果，
    //    于是"输出丢了"的用例也能靠回显里的标记通过 —— 一次假绿。这里让脚本
    //    现拼出 FROM-EXTERNAL-PROCESS，命令行里只有零散的 'FROM','EXTERNAL','PROCESS'。
    const result = await tool.execute(
      "t5",
      { command: `${process.execPath} -e "console.log(['FROM','EXTERNAL','PROCESS'].join('-'))"` },
      undefined,
    );
    const text = textOf(result);
    expect(text).toContain("FROM-EXTERNAL-PROCESS");
    expect(text).toContain("[exit 0]");
  }, 20_000);
});
