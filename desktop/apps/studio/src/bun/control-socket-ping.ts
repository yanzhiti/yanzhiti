import { existsSync } from "fs";
import { controlSocketCandidates } from "./paths";

/** 二次确认的单条 socket 超时（ms）。 */
export const DEFAULT_PING_TIMEOUT_MS = 3_000;

/** 探测单条控制 socket 是否由活着的实例监听。 */
export async function pingSocketPath(socketPath: string, timeoutMs = DEFAULT_PING_TIMEOUT_MS): Promise<boolean> {
  if (!existsSync(socketPath)) return false;
  try {
    const ac = new AbortController();
    const timer = setTimeout(() => ac.abort(), timeoutMs);
    try {
      // control server 监听 Unix socket（Bun.serve({ unix: path })），
      // 必须用 fetch 的 unix 选项连接，不能走 TCP 127.0.0.1。
      const res = await fetch("http://control", {
        unix: socketPath,
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ cmd: "ping" }),
        signal: ac.signal,
      });
      if (!res.ok) return false;
      const data = (await res.json()) as { ok?: boolean };
      return data.ok === true;
    } finally {
      clearTimeout(timer);
    }
  } catch {
    return false;
  }
}

/**
 * 二次确认主进程：探测**全部**候选路径。
 * 主控制 socket 被残留占用时 startControlServer 会绑到 .alt，只探主路径会
 * 把存活的主进程误判为崩溃（watchdog.main_crashed）。
 */
export async function pingControlSocket(
  timeoutMs = DEFAULT_PING_TIMEOUT_MS,
  candidates: string[] = controlSocketCandidates(),
): Promise<boolean> {
  for (const socketPath of candidates) {
    if (await pingSocketPath(socketPath, timeoutMs)) return true;
  }
  return false;
}
