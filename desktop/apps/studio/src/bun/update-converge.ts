import { existsSync } from "fs";
import { controlSocketCandidates } from "./paths";
import { logEvent } from "./app-log";

/**
 * 应用内更新前的「多实例收敛」。
 *
 * Electrobun 更新的 swap 阶段要求 app/ 目录零占用：任何存活的实例，其 bun.exe
 * 都以 app/bin/ 为工作目录并持有加载中的 DLL（ElectrobunCore.dll 等），swap 换目录
 * 必然 AccessDenied——表现为「点重启更新→应用退出→换版本失败→双击打开仍是旧版→
 * 再次提示更新」的死循环（现场证据：.electrobun-update-*.result.json 里
 * phase=swapping / message=AccessDenied）。
 *
 * 本文件在触发 applyUpdate 前枚举同数据目录的全部控制 socket（主路径 + .alt 系列，
 * 与 control-server 的绑定序列一致），请求其他实例退出并等待，确保 swap 时只剩
 * 即将退出的当前实例。本实例自己的 socket 路径由 control-server 经
 * setOwnControlSocket 注入（依赖反转：这里不 import control-server，
 * 纯 Bun 测试环境也就不必加载 Electrobun FFI）。
 */

export type ApplyReadiness = { ok: true } | { ok: false; error: string };

let ownSocketPath: string | undefined;

/** control-server 绑定成功 / 停止时注入自己的 socket 路径。 */
export function setOwnControlSocket(path: string | undefined): void {
  ownSocketPath = path;
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** socket 文件存在不代表实例活着（崩溃实例会留下残留），必须真 ping。 */
async function pingControlSocket(sockPath: string, timeoutMs = 1500): Promise<boolean> {
  if (!existsSync(sockPath)) return false;
  try {
    const res = await fetch("http://control", {
      unix: sockPath,
      method: "POST",
      body: JSON.stringify({ cmd: "ping" }),
      signal: AbortSignal.timeout(timeoutMs),
    });
    return res.ok;
  } catch {
    return false;
  }
}

async function requestInstanceExit(sockPath: string): Promise<boolean> {
  try {
    const res = await fetch("http://control", {
      unix: sockPath,
      method: "POST",
      body: JSON.stringify({ cmd: "prepareUpdate" }),
      signal: AbortSignal.timeout(3000),
    });
    return res.ok;
  } catch {
    return false;
  }
}

async function listLiveSockets(candidates: string[]): Promise<string[]> {
  const alive = await Promise.all(candidates.map((p) => pingControlSocket(p)));
  return candidates.filter((_, i) => alive[i]);
}

/**
 * 请求同数据目录的其他实例退出，并等待它们走完清理链（停推理服务器等）。
 * 返回 ok 后才允许调用 Updater.applyUpdate()。
 */
export async function prepareApplyUpdate(waitTimeoutMs = 20000): Promise<ApplyReadiness> {
  const own = ownSocketPath;
  const candidates = controlSocketCandidates().filter(
    (path) => path !== own && existsSync(path),
  );

  let live = await listLiveSockets(candidates);
  if (live.length === 0) return { ok: true };

  logEvent({
    level: "info",
    source: "app",
    event: "update.converge.request_exit",
    message: `更新前请求其他实例退出：${live.length} 个`,
    detail: { sockets: live },
  });

  for (const sock of live) {
    const accepted = await requestInstanceExit(sock);
    if (!accepted) {
      logEvent({
        level: "warn",
        source: "app",
        event: "update.converge.exit_rejected",
        message: "实例未响应更新让位请求",
        detail: { socket: sock },
      });
    }
  }

  const deadline = Date.now() + waitTimeoutMs;
  while (Date.now() < deadline) {
    await sleep(500);
    live = await listLiveSockets(candidates);
    if (live.length === 0) {
      logEvent({
        level: "info",
        source: "app",
        event: "update.converge.ok",
        message: "其他实例均已退出，可以安全应用更新",
      });
      return { ok: true };
    }
  }

  const error = `有 ${live.length} 个 YANZHITI 实例未能退出，无法安全替换程序文件。请手动关闭所有 YANZHITI 窗口后重试。`;
  logEvent({
    level: "error",
    source: "app",
    event: "update.converge.timeout",
    message: error,
    detail: { sockets: live },
  });
  return { ok: false, error };
}
