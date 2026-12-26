/**
 * KB 系列冒烟共用的 fake-embed-server 启停助手。
 *
 * 两个坑，都实测踩过（2026-10-14）：
 *
 * 1. **不能用 `spawn("bun", …)`**：Windows 上 `bun` 是 `bun.cmd` 包装器，
 *    `kill()` 只杀到包装器，真正的 bun.exe 变成孤儿继续占着端口。实测：
 *    kb-smoke 正常退出后 18777 仍被它的假服务占着，紧接着的 kb-chat-smoke
 *    再起同端口服务就 EADDRINUSE。改用 `process.execPath`（真可执行文件），
 *    kill() 才能真的杀掉。
 *
 * 2. **等就绪必须带超时**：服务起不来时 stdout 永远没有数据，那个 Promise 就
 *    永不 resolve —— kb-chat-smoke 因此静默挂了 19 分钟。而 test:smoke 是
 *    `&&` 串起来的 15 棒，一挂全停且**不报错**，看着像"门禁没跑"。
 *    现在超时就带上 stderr 打印出来并 exit(1)，红在明处。
 */
import { spawn, type ChildProcess } from "child_process";

const READY_TIMEOUT_MS = 15_000;

export function startFakeEmbedServer(opts: { port: number; label: string }): Promise<ChildProcess> {
  const proc = spawn(process.execPath, ["scripts/fake-embed-server.ts"], {
    cwd: import.meta.dir + "/..",
    stdio: ["ignore", "pipe", "pipe"],
    env: { ...process.env, FAKE_EMBED_PORT: String(opts.port) },
  });

  let stderr = "";
  proc.stderr?.on("data", (chunk) => {
    stderr += String(chunk);
  });

  return new Promise<ChildProcess>((resolve) => {
    // 只认第一次结果：resolve 之后，收尾 kill 子进程还会再发一次 exit 事件，
    // 若仍走 finish(false)，正常跑完的冒烟会在最后 1ms 变成 "exit 1" 假红。
    let settled = false;
    const finish = (ok: boolean) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (ok) {
        resolve(proc);
        return;
      }
      stopFakeEmbedServer(proc);
      console.error(
        `✗ ${opts.label}：fake-embed-server 在 ${READY_TIMEOUT_MS}ms 内没在端口 ${opts.port} 起来` +
          `（常见原因：上一个脚本的残留进程还占着这个端口）`,
      );
      if (stderr.trim()) console.error(stderr.trim());
      process.exit(1);
    };
    const timer = setTimeout(() => finish(false), READY_TIMEOUT_MS);
    proc.stdout?.on("data", () => finish(true));
    proc.on("exit", () => finish(false));
  });
}

export function stopFakeEmbedServer(proc: ChildProcess | null | undefined): void {
  if (!proc) return;
  try {
    proc.kill("SIGKILL");
  } catch {
    // 已经退出了
  }
}
