import type { Subprocess } from "bun";

import { proxyChildEnv } from "../proxy";
import { spawn, spawnSync } from "../proc";

/**
 * 推理服务器子进程的公共设施：四个 runtime（llama.cpp / vLLM / SGLang / MLX）
 * 共用同一套"spawn + 管道日志 + 杀进程"逻辑，避免同一处修四遍。
 */

export const MAX_LOG_CHARS = 200_000;

/** 服务器启动日志里出现这些内容视为"正在下载模型"（进度条形态各引擎不同）。 */
export const DOWNLOAD_LOG_PATTERN = /downloading|fetching|pulling|(\d+(\.\d+)?)\s*%|progress/i;

/** 进度条用 \r 原地刷新，保留最后一段可读文本，避免日志刷屏。 */
export function collapseCarriageReturns(text: string): string {
  if (!text.includes("\r")) return text;
  const normalized = text.replace(/\r\n/g, "\n");
  if (!normalized.includes("\r")) return normalized;
  return normalized
    .split("\n")
    .map((line) => {
      if (!line.includes("\r")) return line;
      const parts = line.split("\r").filter(Boolean);
      return parts.length > 0 ? parts[parts.length - 1] : "";
    })
    .join("\n");
}

/** 把子进程输出流按块喂给日志回调。 */
export async function pipeStream(
  stream: ReadableStream<Uint8Array>,
  appendLog: (text: string) => void,
): Promise<void> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      const text = collapseCarriageReturns(decoder.decode(value, { stream: true }));
      if (text) appendLog(text);
    }
    const tail = collapseCarriageReturns(decoder.decode());
    if (tail) appendLog(tail);
  } catch {
    // stream closed
  }
}

/**
 * 启动推理服务器：独立进程组（detached）+ 管道 stdio。
 *
 * 独立进程组是为了"停服务"能真的停干净：llama.cpp 在 macOS 上会用
 * `script -q /dev/null llama-server` 包一层，vLLM/SGLang/MLX 是 python 启动器，
 * 只杀直接子进程 PID 会把真正的推理进程留成孤儿（占着显存直到重启）。
 */
export function spawnServerProcess(cmd: string[], env?: Record<string, string>) {
  // stdin 不显式设置（Bun 默认 inherit，与改造前一致）：`script` 包装的
  // llama-server 会读它的 tty。
  return spawn(cmd, {
    stdout: "pipe",
    stderr: "pipe",
    /**
     * Windows 上**不能** detached：detached + stdio pipe 时只要子进程不是 cmd 内置
     * 命令（llama-server / python 启动器当然不是），stdout 与 stderr 就永远是空 ——
     * 启动探测读不到端口、日志面板一片空白，而退出码还是 0，看起来像"起了但没说话"。
     * detached 是为了"停服务时整组杀干净"，可 Windows 没有 POSIX 进程组，
     * killProcessTree 里的 `process.kill(-pid)` 在那里本就不成立，并没有换来这个好处。
     */
    detached: process.platform !== "win32",
    // 代理环境变量：vLLM / SGLang / MLX 起服务时会自己去 HuggingFace 拉权重，
    // 这一步在子进程里，只有 env 能带上代理设置（见 bun/proxy.ts）。
    env: { ...(process.env as Record<string, string>), ...proxyChildEnv(), ...env },
  });
}

/** 把两个输出流接到日志回调上（不阻塞启动流程）。 */
export function pumpServerOutput(proc: Subprocess, appendLog: (text: string) => void): void {
  const { stdout, stderr } = proc;
  if (stdout && typeof stdout !== "number") void pipeStream(stdout, appendLog);
  if (stderr && typeof stderr !== "number") void pipeStream(stderr, appendLog);
}

/** 只要能拿到 pid 与 kill 就够（Bun 各形态的 Subprocess 泛型都满足）。 */
type KillableProc = {
  pid?: number;
  // 用方法简写声明：与 Bun 的 `Subprocess.kill` 保持双变（bivariant）兼容。
  kill?(signal?: number | string): void;
};

/**
 * 杀掉整个进程组（先 SIGTERM，调用方按需再 SIGKILL）。
 * 进程组不存在（已退出 / 未 detached）时退回单进程 kill。
 */
export function killProcessTree(
  proc: KillableProc | null | undefined,
  signal: "SIGTERM" | "SIGKILL" = "SIGTERM",
): void {
  if (!proc) return;
  const pid = proc.pid;
  if (typeof pid === "number" && pid > 0) {
    /**
     * Windows 没有 POSIX 进程组：负 pid 不是合法 pid，`process.kill(-pid)` 必定抛错，
     * 于是只有直接子进程被杀 —— 孙进程（llama.cpp 被 `script` 包起来的那一层、
     * python 启动器拉起的真推理进程）全变成孤儿，显存一直被占着直到重启。
     * `taskkill /t /f` 是 Windows 上杀整棵树的现成手段。
     */
    if (process.platform === "win32") {
      try {
        spawnSync(["taskkill", "/pid", String(pid), "/t", "/f"], {
          stdout: "ignore",
          stderr: "ignore",
          timeout: 10_000,
        });
        return;
      } catch {
        // taskkill 不在（极罕见）→ 落到下面按单进程处理
      }
    }
    try {
      process.kill(-pid, signal);
      return;
    } catch {
      // ESRCH：进程组已不存在，走单进程兜底
    }
  }
  try {
    proc.kill?.(signal);
  } catch {
    // already dead
  }
}

/** 等待进程退出，超时返回 false（用于分级 SIGTERM → SIGKILL）。 */
export async function waitExit(
  proc: { exited: Promise<number> },
  timeoutMs: number,
): Promise<boolean> {
  return Promise.race([
    // exited reject（进程启动失败等）视为已退出，避免异常传播给调用方。
    proc.exited.then(() => true).catch(() => true),
    Bun.sleep(timeoutMs).then(() => false),
  ]);
}
/** 直接子进程退出后，再给管道多少时间把末尾输出读干净。 */
export const PIPE_DRAIN_GRACE_MS = 200;

/**
 * 解码子进程输出。
 *
 * Windows 上 cmd.exe 内置命令（echo / cd）、icacls、部分原生程序按**控制台代码页**
 * 写字节（zh-CN 是 936/GBK），按 UTF-8 解就是 "HOOK-���������" 这类乱码：
 * hook 注入的中文变成问号、沙箱拦截回的 "拒绝访问。" 匹配不上英文规则
 * （表现为「沙箱没拦住」的假红）。这里先按严格 UTF-8 试解，不合法才回落 GBK。
 * 非 Windows 保持纯 UTF-8。
 */
export function decodeChildOutput(chunks: Uint8Array[]): string {
  if (chunks.length === 0) return "";
  const bytes = chunks.length === 1 ? chunks[0]! : Buffer.concat(chunks.map((c) => Buffer.from(c)));
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    if (process.platform !== "win32") return new TextDecoder().decode(bytes);
    try {
      return new TextDecoder("gbk").decode(bytes);
    } catch {
      return new TextDecoder().decode(bytes);
    }
  }
}

/** 读子进程输出的硬上限：超过此值截断并标注，防止 `yes` / `cat /dev/urandom` 之类 OOM。 */
export const MAX_OUTPUT_BYTES = 50 * 1024 * 1024;

/**
 * 读子进程的输出，但**不以管道 EOF 为结束条件**。
 *
 * 命令里的 `xxx &`、后台服务会把 stdout 管道一并继承过去；直接
 * `await new Response(proc.stdout).text()` 就会一直等不到 EOF —— 工具、乃至整轮
 * Agent 都永久卡在这一行（超时定时器早就跑完了，救不回来），表现就是"一直在执行中"。
 * 所以这里改成：直接子进程一退出，再宽限 PIPE_DRAIN_GRACE_MS 把已有输出读完就收工。
 *
 * 输出超过 `maxBytes`（默认 50 MiB）时截断并附加说明 —— `capToolResultText` 只在
 * **进入模型上下文前**裁剪，读取阶段无上限的话 `yes` 能在超时前吐出几 GB 把进程撑爆。
 *
 * bash 工具与 verify 工具共用这一份（同一个坑不值得踩两遍）。
 */
export async function readOutputBounded(
  stream: ReadableStream<Uint8Array> | number | undefined,
  exited: Promise<number>,
  maxBytes: number = MAX_OUTPUT_BYTES,
): Promise<string> {
  if (!stream || typeof stream === "number") return "";
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let totalBytes = 0;
  let truncated = false;
  const pump = (async () => {
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        if (value) {
          totalBytes += value.byteLength;
          if (totalBytes > maxBytes) {
            truncated = true;
            break;
          }
          chunks.push(value);
        }
      }
    } catch {
      // 管道被取消 / 关闭：保留已经读到的部分
    }
  })();
  await Promise.race([pump, exited.then(() => Bun.sleep(PIPE_DRAIN_GRACE_MS))]);
  await reader.cancel().catch(() => {
    // 已经结束的流
  });
  // 先收字节再统一解码：Windows 控制台代码页（GBK）需要整段落码，
  // 而且这样多字节字符跨 chunk 被截断也不会丢半边（见 decodeChildOutput）。
  let text = decodeChildOutput(chunks);
  if (truncated) {
    text += `\n[输出超过 ${Math.round(maxBytes / 1024 / 1024)} MiB 硬上限，已截断]`;
  }
  return text;
}
