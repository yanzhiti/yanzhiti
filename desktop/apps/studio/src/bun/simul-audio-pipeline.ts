/**
 * Hy-SimulMT 音频同传 Python 管道 —— 常驻 stdio worker。
 *
 * 仿 ppocr.ts 范式：Bun.spawn python → JSON-Lines over stdio → pending Map 路由。
 * worker 加载 AudioTower + llama-cpp-python LLM 一次，后续 translate 请求直接走内存。
 *
 * - 音频 WAV base64 → Python → mel → AudioTower → embd 注入 → LLM 生成 → 翻译
 * - 不注册到 engines.ts（不是 OpenAI 兼容服务器）
 * - Python helper 须在 electrobun.config.ts build.copy 登记
 */
import { existsSync, readdirSync, statSync } from "fs";
import path from "path";

import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { spawn, spawnSync } from "./proc";

// ---------------------------------------------------------------------------
// 类型
// ---------------------------------------------------------------------------

export type SimulAudioPhase = "idle" | "loading" | "reloading" | "ready" | "translating" | "error";

export type SimulAudioStatus = {
  workerRunning: boolean;
  phase: SimulAudioPhase;
  phaseMessage: string;
};

export type SimulAudioResult = {
  source: string;
  target: string;
  raw: string;
  seconds: number;
};

type PipeProc = {
  stdout: ReadableStream<Uint8Array>;
  stderr: ReadableStream<Uint8Array>;
  stdin: {
    write: (data: Uint8Array | string) => number | Promise<number>;
    end: (error?: Error) => number | Promise<number>;
  };
  exitCode: number | null;
  exited: Promise<number>;
  kill: (signal?: string | number) => void;
};

type PendingTranslate = {
  resolve: (r: SimulAudioResult) => void;
  reject: (e: Error) => void;
  onPartial?: (text: string) => void;
};

type PendingSession = {
  resolve: (r: { source: string; target: string; seconds?: number }) => void;
  reject: (e: Error) => void;
  onPartial?: (text: string) => void;
};

type ActiveWorker = {
  proc: PipeProc;
  pendingLoad: { resolve: (r: { ok: boolean; error?: string }) => void } | null;
  pending: Map<number, PendingTranslate>;
  pendingSessions: Map<number, PendingSession>;
};

// ---------------------------------------------------------------------------
// 状态
// ---------------------------------------------------------------------------

let activeWorker: ActiveWorker | null = null;
let opSeq = 1;
let phaseListeners = new Set<(phase: SimulAudioPhase, msg: string) => void>();
const PENDING_TIMEOUT_MS = 60_000;

export function onSimulAudioPhase(cb: (phase: SimulAudioPhase, msg: string) => void): () => void {
  phaseListeners.add(cb);
  return () => phaseListeners.delete(cb);
}

function emitPhase(phase: SimulAudioPhase, msg: string): void {
  for (const cb of phaseListeners) cb(phase, msg);
}

function workerScript(): string {
  return path.join(import.meta.dir, "simul-audio-worker.py");
}

function getActiveWorker(): ActiveWorker | null {
  if (!activeWorker || activeWorker.proc.exitCode !== null) return null;
  return activeWorker;
}

export function getSimulAudioStatus(): SimulAudioStatus {
  const w = getActiveWorker();
  return {
    workerRunning: !!w,
    phase: w ? "ready" : "idle",
    phaseMessage: "",
  };
}

// ---------------------------------------------------------------------------
// 路径解析
// ---------------------------------------------------------------------------

function getDefaultGgufPath(): string {
  const home = process.env.HOME || process.env.USERPROFILE || "";
  return path.join(
    home,
    ".lmstudio",
    "models",
    "XINGZIER",
    "yanzhiti-SimulMT1.0",
    "yanzhiti-SimulMT1.0.gguf",
  );
}

function getDefaultAudioTowerPath(): string {
  const home = process.env.HOME || process.env.USERPROFILE || "";
  return path.join(
    home,
    ".lmstudio",
    "models",
    "XINGZIER",
    "yanzhiti-SimulMT1.0",
    "snapshots",
    "e988e52e19ec4002e2763ec46fdff997c68fe859",
    "model-audio-tower.safetensors",
  );
}

function getDefaultConfigPath(): string {
  const home = process.env.HOME || process.env.USERPROFILE || "";
  return path.join(
    home,
    ".lmstudio",
    "models",
    "XINGZIER",
    "yanzhiti-SimulMT1.0",
    "snapshots",
    "e988e52e19ec4002e2763ec46fdff997c68fe859",
    "config.json",
  );
}

function findFileInDir(dir: string, predicate: (name: string) => boolean): string | null {
  if (!existsSync(dir)) return null;
  let entries: string[];
  try {
    entries = readdirSync(dir);
  } catch {
    return null;
  }
  for (const entry of entries) {
    const full = path.join(dir, entry);
    let st: ReturnType<typeof statSync>;
    try {
      st = statSync(full);
    } catch {
      continue;
    }
    if (st.isDirectory()) {
      const found = findFileInDir(full, predicate);
      if (found) return found;
    } else if (st.isFile() && predicate(entry)) {
      return full;
    }
  }
  return null;
}

export function getSimulAudioPaths(): { gguf: string; audioTower: string; config: string } {
  const dir = getSetting("SIMUL_AUDIO_DIR") || "";
  const fromDir = (pred: (n: string) => boolean): string => {
    if (!dir) return "";
    return findFileInDir(dir, pred) ?? "";
  };
  return {
    gguf:
      getSetting("SIMUL_AUDIO_GGUF") || fromDir((n) => n.endsWith(".gguf")) || getDefaultGgufPath(),
    audioTower:
      getSetting("SIMUL_AUDIO_TOWER") ||
      fromDir((n) => n === "model-audio-tower.safetensors") ||
      getDefaultAudioTowerPath(),
    config:
      getSetting("SIMUL_AUDIO_CONFIG") ||
      fromDir((n) => n === "config.json") ||
      getDefaultConfigPath(),
  };
}

export function isSimulAudioAvailable(): boolean {
  const { gguf, audioTower, config } = getSimulAudioPaths();
  return existsSync(gguf) && existsSync(audioTower) && existsSync(config);
}

// ---------------------------------------------------------------------------
// Python 发现
// ---------------------------------------------------------------------------

async function findPython(): Promise<string | null> {
  const candidates = ["python3.13", "python3.12", "python3.11", "python3", "python"];
  for (const name of candidates) {
    const p = Bun.which(name);
    if (!p) continue;
    try {
      // 探测 import 多个重量级包（torch 等）首次可能较慢，但仍需超时兜底，
      // 否则异常 python 会卡住事件循环。30s 是导入上限，超时按该候选不可用继续试下一个。
      const proc = spawnSync(
        [
          p,
          "-c",
          "import torch, llama_cpp, safetensors, gguf, simulst_mm, transformers; print('ok')",
        ],
        { stdout: "pipe", stderr: "pipe", timeout: 30_000 },
      );
      if (proc.stdout.toString().trim() === "ok") return p;
    } catch {
      /* continue */
    }
  }
  return null;
}

// ---------------------------------------------------------------------------
// Worker 通信
// ---------------------------------------------------------------------------

function workerSend(obj: Record<string, unknown>): void {
  const w = activeWorker;
  if (!w) throw new Error("worker 未运行");
  w.proc.stdin.write(new TextEncoder().encode(JSON.stringify(obj) + "\n"));
}

function handleWorkerLine(line: string): void {
  const w = activeWorker;
  if (!w) return;
  let obj: {
    type?: string;
    id?: number;
    phase?: string;
    message?: string;
    seconds?: number;
    text?: string;
    source?: string;
    target?: string;
    raw?: string;
  };
  try {
    obj = JSON.parse(line);
  } catch {
    return;
  }
  switch (obj.type) {
    case "phase":
      if (obj.phase === "loading") {
        emitPhase("loading", obj.message ?? "");
      } else if (obj.phase === "reloading") {
        emitPhase("reloading", obj.message ?? "");
      } else if (obj.phase === "ready") {
        emitPhase("ready", obj.message ?? "");
      }
      break;
    case "loaded":
      emitPhase("ready", `模型已加载（${obj.seconds ?? 0}s）`);
      if (w.pendingLoad) {
        const l = w.pendingLoad;
        w.pendingLoad = null;
        l.resolve({ ok: true });
      }
      break;
    case "partial": {
      const p = w.pending.get(obj.id ?? -1);
      if (p?.onPartial && obj.text) p.onPartial(obj.text);
      const sp = w.pendingSessions.get(obj.id ?? -1);
      if (sp?.onPartial && obj.text) sp.onPartial(obj.text);
      break;
    }
    case "result": {
      const p = w.pending.get(obj.id ?? -1);
      w.pending.delete(obj.id ?? -1);
      if (p) {
        p.resolve({
          source: obj.source ?? "",
          target: obj.target ?? "",
          raw: obj.raw ?? "",
          seconds: obj.seconds ?? 0,
        });
      }
      emitPhase("ready", "");
      break;
    }
    case "session_ready": {
      const sp = w.pendingSessions.get(obj.id ?? -1);
      if (sp) sp.resolve({ source: "", target: "" });
      break;
    }
    case "chunk_result": {
      const sp = w.pendingSessions.get(obj.id ?? -1);
      w.pendingSessions.delete(obj.id ?? -1);
      if (sp) {
        sp.resolve({
          source: obj.source ?? "",
          target: obj.target ?? "",
          seconds: obj.seconds ?? 0,
        });
      }
      break;
    }
    case "session_done": {
      const sp = w.pendingSessions.get(obj.id ?? -1);
      w.pendingSessions.delete(obj.id ?? -1);
      if (sp) {
        sp.resolve({
          source: obj.source ?? "",
          target: obj.target ?? "",
        });
      }
      break;
    }
    case "error": {
      const err = obj.message ?? "worker 错误";
      if (obj.id != null && w.pending.has(obj.id)) {
        const p = w.pending.get(obj.id)!;
        w.pending.delete(obj.id);
        p.reject(new Error(err));
      } else if (w.pendingLoad) {
        const l = w.pendingLoad;
        w.pendingLoad = null;
        l.resolve({ ok: false, error: err });
      }
      emitPhase("error", err);
      logEvent({ source: "simul", event: "audio-worker-error", message: err, detail: err });
      break;
    }
  }
}

function pumpWorkerStreams(): void {
  const w = activeWorker;
  if (!w) return;
  const decoder = new TextDecoder();
  let stdoutBuf = "";
  const stdoutReader = w.proc.stdout.getReader();
  void (async () => {
    for (;;) {
      const { done, value } = await stdoutReader.read();
      if (done) break;
      stdoutBuf += decoder.decode(value, { stream: true });
      const lines = stdoutBuf.split("\n");
      stdoutBuf = lines.pop() ?? "";
      for (const line of lines) {
        if (line.trim()) handleWorkerLine(line.trim());
      }
    }
    stdoutBuf += decoder.decode();
    if (stdoutBuf.trim()) handleWorkerLine(stdoutBuf.trim());
  })();

  let stderrBuf = "";
  const stderrReader = w.proc.stderr.getReader();
  void (async () => {
    for (;;) {
      const { done, value } = await stderrReader.read();
      if (done) break;
      stderrBuf += decoder.decode(value, { stream: true });
      const lines = stderrBuf.split("\n");
      stderrBuf = lines.pop() ?? "";
      for (const line of lines) {
        if (line.trim()) {
          logEvent({
            source: "simul",
            event: "audio-worker-log",
            message: line.trim(),
            detail: line.trim(),
          });
        }
      }
    }
    stderrBuf += decoder.decode();
    if (stderrBuf.trim()) {
      logEvent({
        source: "simul",
        event: "audio-worker-log",
        message: stderrBuf.trim(),
        detail: stderrBuf.trim(),
      });
    }
  })();
}

// ---------------------------------------------------------------------------
// 对外 API
// ---------------------------------------------------------------------------

export async function startSimulAudio(): Promise<{
  ok: boolean;
  error?: string;
  already?: boolean;
}> {
  const cur = getActiveWorker();
  if (cur) return { ok: true, already: true };

  const py = await findPython();
  if (!py) {
    return { ok: false, error: "未找到含 torch/llama_cpp/simulst_mm 的 Python 环境" };
  }

  const { gguf, audioTower, config } = getSimulAudioPaths();
  if (!existsSync(gguf)) return { ok: false, error: `GGUF 不存在: ${gguf}` };
  if (!existsSync(audioTower)) return { ok: false, error: `AudioTower 权重不存在: ${audioTower}` };
  if (!existsSync(config)) return { ok: false, error: `config.json 不存在: ${config}` };

  emitPhase("loading", "启动 Python worker...");
  let proc: PipeProc;
  try {
    proc = spawn([py, workerScript()], {
      stdout: "pipe",
      stderr: "pipe",
      stdin: "pipe",
    }) as unknown as PipeProc;
  } catch (e) {
    const err = `启动 worker 失败：${e instanceof Error ? e.message : e}`;
    emitPhase("error", err);
    return { ok: false, error: err };
  }

  activeWorker = { proc, pendingLoad: null, pending: new Map(), pendingSessions: new Map() };
  const w = activeWorker;
  pumpWorkerStreams();

  void proc.exited
    .then((code) => {
      if (activeWorker !== w) return;
      activeWorker = null;
      if (w.pendingLoad) {
        w.pendingLoad.resolve({ ok: false, error: `worker 提前退出（退出码 ${code}）` });
        w.pendingLoad = null;
      }
      for (const [, p] of w.pending) p.reject(new Error(`worker 退出（退出码 ${code}）`));
      w.pending.clear();
      for (const [, sp] of w.pendingSessions) sp.reject(new Error(`worker 退出（退出码 ${code}）`));
      w.pendingSessions.clear();
      emitPhase("idle", "");
    })
    .catch((e) => {
      // proc.exited reject（进程启动失败等）：兜底 reject 所有挂起的 promise，避免调用方永久挂起。
      if (activeWorker === w) {
        activeWorker = null;
        if (w.pendingLoad) {
          w.pendingLoad.resolve({ ok: false, error: `worker 退出信号异常：${String(e)}` });
          w.pendingLoad = null;
        }
        for (const [, p] of w.pending) p.reject(new Error(`worker 退出信号异常：${String(e)}`));
        w.pending.clear();
        for (const [, sp] of w.pendingSessions)
          sp.reject(new Error(`worker 退出信号异常：${String(e)}`));
        w.pendingSessions.clear();
        emitPhase("idle", "");
      }
    });

  const loadResult = new Promise<{ ok: boolean; error?: string }>((resolve) => {
    activeWorker!.pendingLoad = { resolve };
  });

  try {
    workerSend({ msg: "load", gguf, audio_tower: audioTower, config });
  } catch (e) {
    return { ok: false, error: `发送加载指令失败：${e instanceof Error ? e.message : e}` };
  }

  // 加载超时 5 分钟
  const timeout = new Promise<{ ok: false; error: string }>((resolve) =>
    setTimeout(() => resolve({ ok: false, error: "加载超时（5 分钟）" }), 300_000),
  );

  const result = await Promise.race([loadResult, timeout]);
  if (!result.ok) {
    await stopSimulAudio();
    return result;
  }
  return { ok: true };
}

export async function stopSimulAudio(): Promise<void> {
  const w = activeWorker;
  if (!w) return;
  activeWorker = null;
  try {
    w.proc.stdin.write(new TextEncoder().encode(JSON.stringify({ msg: "quit" }) + "\n"));
  } catch {
    /* ignore */
  }
  setTimeout(() => {
    try {
      w.proc.kill("SIGKILL");
    } catch {
      /* ignore */
    }
  }, 3000);
  emitPhase("idle", "");
  await w.proc.exited.catch(() => {});
}

export async function translateSimulAudio(
  wavBase64: string,
  direction: "zh-en" | "en-zh" = "zh-en",
  onPartial?: (text: string) => void,
): Promise<SimulAudioResult> {
  const w = getActiveWorker();
  if (!w) throw new Error("音频同传 worker 未启动");

  const id = opSeq++;
  return new Promise<SimulAudioResult>((resolve, reject) => {
    const timer = setTimeout(() => {
      w.pending.delete(id);
      reject(new Error("音频同传请求超时"));
    }, PENDING_TIMEOUT_MS);
    w.pending.set(id, {
      resolve: (v) => {
        clearTimeout(timer);
        resolve(v);
      },
      reject: (e) => {
        clearTimeout(timer);
        reject(e);
      },
      onPartial,
    });
    try {
      w.proc.stdin.write(
        new TextEncoder().encode(
          JSON.stringify({ msg: "translate", id, wav_b64: wavBase64, direction }) + "\n",
        ),
      );
    } catch (e) {
      w.pending.delete(id);
      reject(e instanceof Error ? e : new Error(String(e)));
    }
    emitPhase("translating", "");
  });
}
// ---------------------------------------------------------------------------
// 流式分块会话 API
// ---------------------------------------------------------------------------

export async function startAudioSession(
  direction: "zh-en" | "en-zh" = "zh-en",
  onPartial?: (text: string) => void,
): Promise<number> {
  const w = getActiveWorker();
  if (!w) throw new Error("音频同传 worker 未启动");
  const id = opSeq++;
  return new Promise<number>((resolve, reject) => {
    const timer = setTimeout(() => {
      w.pendingSessions.delete(id);
      reject(new Error("音频会话启动超时"));
    }, PENDING_TIMEOUT_MS);
    w.pendingSessions.set(id, {
      resolve: () => {
        clearTimeout(timer);
        resolve(id);
      },
      reject: (e) => {
        clearTimeout(timer);
        reject(e);
      },
      onPartial,
    });
    try {
      w.proc.stdin.write(
        new TextEncoder().encode(JSON.stringify({ msg: "session_start", id, direction }) + "\n"),
      );
    } catch (e) {
      w.pendingSessions.delete(id);
      reject(e instanceof Error ? e : new Error(String(e)));
    }
  });
}

export async function pushAudioChunk(
  sessionId: number,
  wavBase64: string,
): Promise<{ source: string; target: string; seconds?: number }> {
  const w = getActiveWorker();
  if (!w) throw new Error("音频同传 worker 未启动");
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      w.pendingSessions.delete(sessionId);
      reject(new Error("音频分块推送超时"));
    }, PENDING_TIMEOUT_MS);
    w.pendingSessions.set(sessionId, {
      resolve: (v) => {
        clearTimeout(timer);
        resolve(v);
      },
      reject: (e) => {
        clearTimeout(timer);
        reject(e);
      },
    });
    try {
      w.proc.stdin.write(
        new TextEncoder().encode(
          JSON.stringify({ msg: "session_push", id: sessionId, wav_b64: wavBase64 }) + "\n",
        ),
      );
    } catch (e) {
      clearTimeout(timer);
      w.pendingSessions.delete(sessionId);
      reject(e instanceof Error ? e : new Error(String(e)));
    }
  });
}

export async function finishAudioSession(
  sessionId: number,
): Promise<{ source: string; target: string }> {
  const w = getActiveWorker();
  if (!w) throw new Error("音频同传 worker 未启动");
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      w.pendingSessions.delete(sessionId);
      reject(new Error("音频会话结束超时"));
    }, PENDING_TIMEOUT_MS);
    w.pendingSessions.set(sessionId, {
      resolve: (v) => {
        clearTimeout(timer);
        resolve(v);
      },
      reject: (e) => {
        clearTimeout(timer);
        reject(e);
      },
    });
    try {
      w.proc.stdin.write(
        new TextEncoder().encode(JSON.stringify({ msg: "session_finish", id: sessionId }) + "\n"),
      );
    } catch (e) {
      clearTimeout(timer);
      w.pendingSessions.delete(sessionId);
      reject(e instanceof Error ? e : new Error(String(e)));
    }
  });
}

export const FIRST_CHUNK_SAMPLES = 12_800;
export const LATER_CHUNK_SAMPLES = 12_800;
