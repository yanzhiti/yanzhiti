/**
 * JEV 校准评估引擎（本地开源复刻）。
 *
 * 背景：浏览器操作决策器（agent-policy-model.ts）与 MoA 进度验证器
 * （agent-moa-rail.ts）都需要「上下文 + 候选集 → 校准概率分布」的评估器
 * （原型为闭源 JEV System One API，本网络 451 地理封锁）。本模块把开源
 * Skywork-Reward-V2（Qwen3 序列分类头 reward model）完整内置到本地：
 *
 * - 引擎：独立 venv（`<dataDir>/engines/jev`，transformers + torch CPU），
 *   安装模式对齐 ppocr（uv venv 优先 / .installing 标记 / 清华镜像兜底）；
 * - 模型：主进程经 DownloadManager（hf-mirror 优先）下载到
 *   `<dataDir>/models/Skywork/.../`，worker 只按本地目录加载，完全离线；
 * - worker：`jev-worker.py` 常驻进程，JSON-lines stdio 协议（load/score/quit）。
 *
 * 约定（对齐仓库级契约）：所有对外函数 no_raise —— 失败返回
 * `{ ok: false, ... }` 并 logEvent（source: "jev"），绝不卡调用方回合。
 */
import { existsSync, mkdirSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";

import { logEvent } from "./app-log";
import { getSetting } from "./db/settings";
import { downloadManager } from "./download-manager";
import { listRepoFiles } from "./huggingface";
import { modelDestPath } from "./modelscope";
import { getDataDir } from "./paths";
import { detectPython } from "./python-detect";
import { spawn, spawnSync } from "./proc";

// ---------------------------------------------------------------------------
// 内置模型目录（"内置进去"的唯一真身：改这里即可升级 1.7B / 4B 档）
// ---------------------------------------------------------------------------

/** 内置 JEV 模型：Skywork-Reward-V2 系列 0.6B 档（Qwen3 分类头，~1.19GB）。 */
export const JEV_BUILTIN_MODEL_REPO = "Skywork/Skywork-Reward-V2-Qwen3-0.6B";
/** 可选的更高精度档位（设置里可切换）。 */
export const JEV_MODEL_OPTIONS = [
  JEV_BUILTIN_MODEL_REPO,
  "Skywork/Skywork-Reward-V2-Qwen3-1.7B",
  "Skywork/Skywork-Reward-V2-Qwen3-4B",
] as const;

export function getJevModelRepo(): string {
  const configured = getSetting("JEV_MODEL_REPO");
  return configured && configured.trim() ? configured.trim() : JEV_BUILTIN_MODEL_REPO;
}

/** 下载时排除的非必需文件（onnx 副本 / 大体积冗余权重等）。 */
function isJevModelFileWanted(name: string): boolean {
  if (name.startsWith("onnx/") || name.startsWith("original/")) return false;
  if (name.endsWith(".gguf") || name.endsWith(".pth") || name.endsWith(".bin")) return false;
  if (/\.(png|jpg|jpeg|gif|webp)$/i.test(name)) return false;
  if (name === ".gitattributes" || name === ".gitignore") return false;
  return true;
}

/** 模型目录必备文件是否齐备（config + 权重 + tokenizer）。 */
export function isJevModelReady(repo: string): boolean {
  const dir = modelDestPath(repo, ".");
  if (!dir || !existsSync(dir)) return false;
  let hasConfig = false;
  let hasWeights = false;
  let hasTokenizer = false;
  try {
    for (const f of readdirSync(dir)) {
      if (f === "config.json") hasConfig = true;
      if (f.endsWith(".safetensors")) hasWeights = true;
      if (f.startsWith("tokenizer") || f === "vocab.json" || f === "merges.txt")
        hasTokenizer = true;
    }
  } catch {
    return false;
  }
  return hasConfig && hasWeights && hasTokenizer;
}

// ---------------------------------------------------------------------------
// 引擎目录 / Python 探测（Windows: venv Scripts\python.exe；POSIX: bin/python3）
// ---------------------------------------------------------------------------

function getEngineDir(): string {
  return getDataDir("engines", "jev");
}

function venvBinary(name: string): string {
  const sub = process.platform === "win32" ? "Scripts" : "bin";
  const suffix = process.platform === "win32" ? ".exe" : "";
  return path.join(getEngineDir(), sub, `${name}${suffix}`);
}

function getSearchPath(): string {
  const home = process.env.HOME ?? process.env.USERPROFILE ?? "";
  const extra =
    process.platform === "win32"
      ? [home ? `${home}\\Scripts` : "", home ? `${home}\\AppData\\Roaming\\uv` : ""]
      : [
          "/opt/homebrew/bin",
          "/usr/local/bin",
          home ? `${home}/.local/bin` : "",
          home ? `${home}/bin` : "",
        ];
  const current = process.env.PATH ?? "";
  return [...extra.filter(Boolean), current].join(path.delimiter);
}

/** 探测系统 Python 3.10–3.13（返回可执行文件路径；找不到返回 null）。
 *  统一探测逻辑见 {@link detectPython}（LIE-01）。 */
export async function findJevPython(): Promise<string | null> {
  const py = await detectPython({ minMinor: 10, maxMinor: 13 });
  return py?.path ?? null;
}

async function getPythonVersion(python: string): Promise<string | null> {
  try {
    // spawnSync 是阻塞调用，异常 python 脚本会卡住事件循环；加 5s 超时兜底。
    const proc = spawnSync([python, "--version"], {
      stdout: "pipe",
      stderr: "pipe",
      timeout: 5_000,
    });
    const m = `${proc.stdout} ${proc.stderr}`.toString().match(/Python\s+(3\.\d+)\./);
    return m?.[1] ?? null;
  } catch {
    return null;
  }
}

/** 读取 venv 里已装的 transformers 版本（未安装返回 null）。 */
export async function getJevEngineVersion(): Promise<string | null> {
  const py = venvBinary("python");
  if (!existsSync(py)) return null;
  try {
    // venv 内 import transformers 可能较慢（首次加载），但仍需超时兜底。10s 足够。
    const proc = spawnSync([py, "-c", "import transformers; print(transformers.__version__)"], {
      stdout: "pipe",
      stderr: "pipe",
      env: { ...process.env, HF_HUB_OFFLINE: "1" },
      timeout: 10_000,
    });
    if (proc.exitCode !== 0) return null;
    const out = proc.stdout.toString().trim();
    return out.match(/^\d+\.\d+/) ? out : null;
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------------------
// 阶段事件（安装/下载/加载进度，供 RPC 推送与 UI 展示）
// ---------------------------------------------------------------------------

export type JevPhase =
  | { phase: "idle"; message?: string }
  | { phase: "installing"; message: string }
  | { phase: "downloading-model"; message: string }
  | { phase: "starting" }
  | { phase: "loading"; message: string }
  | { phase: "ready" }
  | { phase: "error"; message: string };

type PhaseListener = (p: JevPhase) => void;
const phaseListeners = new Set<PhaseListener>();

export function onJevPhase(cb: PhaseListener): () => void {
  phaseListeners.add(cb);
  return () => phaseListeners.delete(cb);
}

function emitPhase(p: JevPhase): void {
  for (const cb of phaseListeners) {
    try {
      cb(p);
    } catch {}
  }
}

// ---------------------------------------------------------------------------
// 一键安装引擎（uv venv + pip，默认源失败自动换清华镜像）
// ---------------------------------------------------------------------------

function installMarkerPath(): string {
  return path.join(getEngineDir(), ".installing");
}

let engineInstallInFlight: Promise<{ ok: boolean; error?: string; version?: string }> | null = null;

export function installJevEngine(): Promise<{ ok: boolean; error?: string; version?: string }> {
  if (engineInstallInFlight) return engineInstallInFlight;
  engineInstallInFlight = (async () => {
    try {
      if (existsSync(installMarkerPath())) {
        emitPhase({ phase: "installing", message: "检测到上次安装中断，清理残留虚拟环境后重装…" });
        cleanVenv();
      }
      mkdirSync(getEngineDir(), { recursive: true });
      writeFileSync(installMarkerPath(), String(Date.now()));
    } catch {}
    try {
      return await doInstallJevEngine();
    } finally {
      try {
        rmSync(installMarkerPath(), { force: true });
      } catch {}
      engineInstallInFlight = null;
    }
  })();
  return engineInstallInFlight;
}

function cleanVenv(): void {
  try {
    for (const entry of readdirSync(getEngineDir())) {
      if (entry === "models") continue;
      rmSync(path.join(getEngineDir(), entry), { recursive: true, force: true });
    }
  } catch {}
}

/** 清理引擎（删 venv，保留已下载模型），装坏后可重置重装。 */
export async function cleanupJevEngine(): Promise<{ ok: boolean; error?: string }> {
  if (engineInstallInFlight) return { ok: false, error: "引擎正在安装中，请稍后再清理" };
  try {
    await stopJevWorker();
  } catch {}
  cleanVenv();
  emitPhase({ phase: "idle" });
  return { ok: true };
}

async function streamLines(stream: ReadableStream<Uint8Array>, isStderr = false): Promise<void> {
  const dec = new TextDecoder();
  let buf = "";
  const reader = stream.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const lines = buf.split("\n");
    buf = lines.pop() ?? "";
    for (const line of lines) {
      const text = line.trim();
      if (!text) continue;
      emitPhase({ phase: "installing", message: text.slice(0, 300) });
      if (isStderr) {
        logEvent({
          level: "debug",
          source: "jev",
          event: "jev.install.log",
          message: text.slice(0, 300),
        });
      }
    }
  }
}

async function doInstallJevEngine(): Promise<{ ok: boolean; error?: string; version?: string }> {
  const python = await findJevPython();
  if (!python) {
    return {
      ok: false,
      error:
        "未找到 Python 3.10–3.13，请先安装 Python（Windows: python.org；macOS: brew install python）",
    };
  }

  const engineDir = getEngineDir();
  const enginePython = venvBinary("python");
  const pyMinor = await getPythonVersion(python);

  if (existsSync(enginePython)) {
    const envMinor = await getPythonVersion(enginePython);
    if (envMinor !== null && pyMinor !== null && envMinor !== pyMinor) {
      emitPhase({
        phase: "installing",
        message: `venv Python ${envMinor} 与目标 ${pyMinor} 不一致，重建…`,
      });
      try {
        rmSync(engineDir, { recursive: true, force: true });
      } catch (e) {
        return { ok: false, error: `重建虚拟环境失败：${e instanceof Error ? e.message : e}` };
      }
    }
  }

  const uv = Bun.which("uv", { PATH: getSearchPath() });

  if (!existsSync(enginePython)) {
    if (uv) {
      emitPhase({
        phase: "installing",
        message: `$ uv venv --clear --python ${python} ${engineDir}`,
      });
      const venv = spawnSync([uv, "venv", "--clear", "--python", python, engineDir], {
        stdout: "pipe",
        stderr: "pipe",
      });
      if (venv.exitCode !== 0) {
        return { ok: false, error: venv.stderr.toString().slice(0, 500) || "创建虚拟环境失败" };
      }
    } else {
      emitPhase({ phase: "installing", message: `$ ${python} -m venv --clear ${engineDir}` });
      const venv = spawnSync([python, "-m", "venv", "--clear", engineDir], {
        stdout: "pipe",
        stderr: "pipe",
      });
      if (venv.exitCode !== 0) {
        return { ok: false, error: venv.stderr.toString().slice(0, 500) || "创建虚拟环境失败" };
      }
    }
    try {
      writeFileSync(installMarkerPath(), String(Date.now()));
    } catch {}
  }

  // Qwen3 分类头需要 transformers >= 4.51；torch 走 CPU 版（Windows PyPI 默认即 CPU）。
  const mirror = "https://pypi.tuna.tsinghua.edu.cn/simple";
  const runInstall = async (indexArgs: string[]): Promise<number> => {
    const pkgs = ["transformers>=4.51,<5", "torch"];
    const cmd = uv
      ? [uv, "pip", "install", "--python", enginePython, ...pkgs, ...indexArgs]
      : [venvBinary("pip"), "install", ...pkgs, ...indexArgs];
    emitPhase({ phase: "installing", message: `$ ${cmd.join(" ")}` });
    const proc = spawn(cmd, { stdout: "pipe", stderr: "pipe" });
    await Promise.all([streamLines(proc.stdout), streamLines(proc.stderr, true)]);
    return await proc.exited;
  };

  let code = await runInstall([]);
  if (code !== 0) {
    emitPhase({ phase: "installing", message: "默认 PyPI 源安装失败，改用清华镜像重试…" });
    code = await runInstall(["-i", mirror]);
  }
  if (code !== 0) {
    const error = `transformers/torch 安装失败（退出码 ${code}），请检查网络后重试`;
    logEvent({ level: "error", source: "jev", event: "jev.install.failed", message: error });
    emitPhase({ phase: "error", message: error });
    return { ok: false, error };
  }

  const version = await getJevEngineVersion();
  emitPhase({ phase: "idle", message: version ? `安装成功：transformers ${version}` : "安装成功" });
  return { ok: true, version: version ?? undefined };
}

// ---------------------------------------------------------------------------
// 模型下载（DownloadManager + hf-mirror，断点续传/下载页可见）
// ---------------------------------------------------------------------------

let modelEnsureInFlight: Promise<{ ok: boolean; error?: string }> | null = null;

/**
 * 确保内置 JEV 模型已下载（幂等）：列 repo 文件 → 过滤 → 缺失的逐个入队
 * DownloadManager（source=huggingface，hf-mirror 优先）→ 等全部完成。
 */
export function ensureJevModel(): Promise<{ ok: boolean; error?: string }> {
  if (modelEnsureInFlight) return modelEnsureInFlight;
  modelEnsureInFlight = (async () => {
    try {
      const repo = getJevModelRepo();
      if (isJevModelReady(repo)) return { ok: true };

      emitPhase({ phase: "downloading-model", message: `获取模型文件清单：${repo}` });
      let files: { name: string; size: number }[];
      try {
        files = (await listRepoFiles(repo))
          .filter((f) => isJevModelFileWanted(f.name))
          .map((f) => ({ name: f.name, size: f.size ?? 0 }));
      } catch (e) {
        const error = `获取模型文件清单失败：${e instanceof Error ? e.message : e}`;
        logEvent({
          level: "error",
          source: "jev",
          event: "jev.model.list_failed",
          message: error,
          detail: { repo },
        });
        emitPhase({ phase: "error", message: error });
        return { ok: false, error };
      }
      if (
        !files.some((f) => f.name === "config.json") ||
        !files.some((f) => f.name.endsWith(".safetensors"))
      ) {
        const error = `模型仓库 ${repo} 缺少 config.json 或 safetensors 权重`;
        logEvent({ level: "error", source: "jev", event: "jev.model.bad_repo", message: error });
        return { ok: false, error };
      }

      for (const f of files) {
        const dest = modelDestPath(repo, f.name);
        if (dest && existsSync(dest) && statSync(dest).size > 0) continue;
        downloadManager.start(repo, f.name, "other", "huggingface", {
          size: f.size > 0 ? f.size : null,
          explicit: f.name.endsWith(".safetensors"),
        });
      }

      // 等待：全部 completed（或 failed/canceled → 立刻报错）。1.19GB 慢网络上限 60 分钟。
      const deadline = Date.now() + 60 * 60 * 1000;
      for (;;) {
        const tasks = downloadManager.list().filter((t) => t.repo === repo);
        const failed = tasks.find((t) => t.status === "failed" || t.status === "canceled");
        if (failed) {
          const error = `模型文件下载失败：${failed.fileName}${failed.error ? `（${failed.error}）` : ""}`;
          logEvent({
            level: "error",
            source: "jev",
            event: "jev.model.download_failed",
            message: error,
          });
          emitPhase({ phase: "error", message: error });
          return { ok: false, error };
        }
        const pending = tasks.filter((t) => t.status !== "completed" && t.status !== "paused");
        if (pending.length === 0) {
          if (isJevModelReady(repo)) return { ok: true };
          const error = `模型文件已下载但校验不完整：${repo}`;
          logEvent({
            level: "error",
            source: "jev",
            event: "jev.model.incomplete",
            message: error,
          });
          return { ok: false, error };
        }
        if (Date.now() > deadline) {
          const error = "模型下载超时（60 分钟），请检查网络后重试";
          logEvent({ level: "error", source: "jev", event: "jev.model.timeout", message: error });
          emitPhase({ phase: "error", message: error });
          return { ok: false, error };
        }
        const active = tasks.find((t) => t.status === "downloading");
        if (active && active.percent != null) {
          emitPhase({
            phase: "downloading-model",
            message: `${active.fileName} ${active.percent}%`,
          });
        }
        await new Promise((r) => setTimeout(r, 500));
      }
    } finally {
      modelEnsureInFlight = null;
    }
  })();
  return modelEnsureInFlight;
}

// ---------------------------------------------------------------------------
// 常驻 Python worker（JSON-lines over stdio，协议同 ppocr-worker）
// ---------------------------------------------------------------------------

type PipeProc = {
  stdout: ReadableStream<Uint8Array>;
  stderr: ReadableStream<Uint8Array>;
  stdin: {
    write: (chunk: Uint8Array) => number | Promise<number>;
    flush?: () => void;
  };
  exited: Promise<number>;
  exitCode: number | null;
  kill: () => void;
};

type PendingScore = {
  resolve: (scores: number[]) => void;
  reject: (e: Error) => void;
  timer: ReturnType<typeof setTimeout>;
};

type ActiveJevWorker = {
  modelRepo: string;
  proc: PipeProc;
  pendingLoad: { resolve: (r: { ok: boolean; error?: string }) => void } | null;
  pending: Map<number, PendingScore>;
};

let activeWorker: ActiveJevWorker | null = null;
let opSeq = 1;

function jevWorkerScript(): string {
  return path.join(import.meta.dir, "jev-worker.py");
}

export function getJevActive(): { modelRepo: string } | null {
  if (!activeWorker || activeWorker.proc.exitCode !== null) return null;
  return { modelRepo: activeWorker.modelRepo };
}

function handleWorkerLine(line: string): void {
  const w = activeWorker;
  if (!w) return;
  let obj: {
    type?: string;
    id?: number;
    phase?: string;
    seconds?: number;
    message?: string;
    scores?: number[];
  };
  try {
    obj = JSON.parse(line);
  } catch {
    return;
  }
  switch (obj.type) {
    case "phase":
      if (obj.phase === "loading") {
        emitPhase({ phase: "loading", message: `正在加载 JEV 模型… ${obj.seconds ?? 0}s` });
      } else if (obj.phase === "scoring") {
        emitPhase({ phase: "ready" });
      }
      break;
    case "loaded": {
      emitPhase({ phase: "ready" });
      const l = w.pendingLoad;
      w.pendingLoad = null;
      l?.resolve({ ok: true });
      break;
    }
    case "scored": {
      const p = w.pending.get(obj.id ?? -1);
      if (p) {
        w.pending.delete(obj.id ?? -1);
        clearTimeout(p.timer);
        p.resolve(obj.scores ?? []);
      }
      break;
    }
    case "error": {
      const err = obj.message ?? "JEV worker 错误";
      if (obj.id != null && w.pending.has(obj.id)) {
        const p = w.pending.get(obj.id)!;
        w.pending.delete(obj.id);
        clearTimeout(p.timer);
        p.reject(new Error(err));
      } else if (w.pendingLoad) {
        const l = w.pendingLoad;
        w.pendingLoad = null;
        l.resolve({ ok: false, error: err });
      }
      logEvent({ level: "error", source: "jev", event: "jev.worker.error", message: err });
      emitPhase({ phase: "error", message: err });
      break;
    }
  }
}

function pumpWorkerStreams(): void {
  const w = activeWorker;
  if (!w) return;
  const dec = new TextDecoder();
  let buf = "";
  (async () => {
    const reader = w.proc.stdout.getReader();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() ?? "";
      for (const line of lines) {
        if (line.trim()) handleWorkerLine(line.trim());
      }
    }
    buf += dec.decode();
    if (buf.trim()) handleWorkerLine(buf.trim());
  })();
  // stderr 是 transformers/torch 的日志噪音，落 app-log 便于排查。
  (async () => {
    const reader = w.proc.stderr.getReader();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      const text = dec.decode(value, { stream: true }).trim();
      if (text) {
        logEvent({
          level: "debug",
          source: "jev",
          event: "jev.worker.stderr",
          message: text.slice(0, 300),
        });
      }
    }
  })();
}

async function workerSend(obj: Record<string, unknown>): Promise<void> {
  const w = activeWorker;
  if (!w) throw new Error("JEV worker 未运行");
  await w.proc.stdin.write(new TextEncoder().encode(JSON.stringify(obj) + "\n"));
  w.proc.stdin.flush?.();
}

/**
 * 启动并加载常驻 JEV worker（模型驻留内存）。引擎/模型缺失时自动先装后启。
 * 同一模型已启动 → 直接返回 already；切换模型自动停旧 worker。
 */
export async function startJevWorker(): Promise<{
  ok: boolean;
  error?: string;
  already?: boolean;
}> {
  const py = venvBinary("python");
  if (!(await getJevEngineVersion())) {
    return { ok: false, error: "JEV 引擎未安装，请先点击「安装引擎」" };
  }
  const repo = getJevModelRepo();
  if (!isJevModelReady(repo)) {
    const r = await ensureJevModel();
    if (!r.ok) return { ok: false, error: r.error };
  }
  const modelDir = modelDestPath(repo, ".");
  if (!modelDir) return { ok: false, error: `非法的模型目录：${repo}` };

  const cur = getJevActive();
  if (cur && cur.modelRepo === repo) return { ok: true, already: true };
  await stopJevWorker();

  emitPhase({ phase: "starting" });
  let proc: PipeProc;
  try {
    proc = spawn([py, jevWorkerScript()], {
      stdout: "pipe",
      stderr: "pipe",
      stdin: "pipe",
    }) as unknown as PipeProc;
  } catch (e) {
    const error = `启动 JEV worker 失败：${e instanceof Error ? e.message : e}`;
    logEvent({ level: "error", source: "jev", event: "jev.worker.spawn_failed", message: error });
    emitPhase({ phase: "error", message: error });
    return { ok: false, error };
  }
  activeWorker = { modelRepo: repo, proc, pendingLoad: null, pending: new Map() };
  const w = activeWorker;
  pumpWorkerStreams();

  void proc.exited
    .then((code) => {
      if (activeWorker !== w) return;
      activeWorker = null;
      if (w.pendingLoad) {
        const l = w.pendingLoad;
        w.pendingLoad = null;
        l.resolve({ ok: false, error: `worker 进程提前退出（退出码 ${code}）` });
      }
      for (const [, p] of w.pending) {
        clearTimeout(p.timer);
        p.reject(new Error(`worker 进程退出（退出码 ${code}）`));
      }
      w.pending.clear();
      emitPhase({ phase: "idle" });
    })
    .catch((e) => {
      // proc.exited reject（进程启动失败等）：兜底结算挂起的 promise，避免调用方永久 pending。
      if (activeWorker !== w) return;
      activeWorker = null;
      if (w.pendingLoad) {
        const l = w.pendingLoad;
        w.pendingLoad = null;
        l.resolve({ ok: false, error: `worker 进程退出信号异常：${String(e)}` });
      }
      for (const [, p] of w.pending) {
        clearTimeout(p.timer);
        p.reject(new Error(`worker 进程退出信号异常：${String(e)}`));
      }
      w.pending.clear();
      emitPhase({ phase: "idle" });
    });

  const loadResult = new Promise<{ ok: boolean; error?: string }>((resolve) => {
    activeWorker!.pendingLoad = { resolve };
  });
  try {
    await workerSend({ msg: "load", modelDir });
  } catch (e) {
    return { ok: false, error: `发送加载指令失败：${e instanceof Error ? e.message : e}` };
  }
  // 0.6B 加载（含首次 fp32 转换）远快于 ppocr；5 分钟兜底防永久 pending。
  let loadTimer: ReturnType<typeof setTimeout> | undefined;
  const r = await Promise.race([
    loadResult,
    new Promise<{ ok: boolean; error?: string }>((resolve) => {
      loadTimer = setTimeout(
        () => resolve({ ok: false, error: "模型加载超时（5 分钟），已停止，请重试" }),
        300_000,
      );
    }),
  ]);
  if (loadTimer) clearTimeout(loadTimer);
  if (!r.ok) {
    logEvent({
      level: "error",
      source: "jev",
      event: "jev.worker.load_failed",
      message: r.error ?? "",
    });
    emitPhase({ phase: "error", message: r.error ?? "" });
    await stopJevWorker();
  }
  return r;
}

/** 停止常驻 worker，释放内存。 */
export async function stopJevWorker(): Promise<{ ok: boolean }> {
  const w = activeWorker;
  activeWorker = null;
  emitPhase({ phase: "idle" });
  if (!w) return { ok: true };
  try {
    await w.proc.stdin.write(new TextEncoder().encode('{"msg":"quit"}\n'));
    w.proc.stdin.flush?.();
  } catch {}
  const t = setTimeout(() => {
    try {
      w.proc.kill();
    } catch {}
  }, 3000);
  try {
    await w.proc.exited;
  } catch {}
  clearTimeout(t);
  for (const [, p] of w.pending) {
    clearTimeout(p.timer);
    p.reject(new Error("worker 已停止"));
  }
  w.pending.clear();
  return { ok: true };
}

/**
 * 评分：prompt + 候选文本数组 → 每个候选一个标量分数（未归一化）。
 * no_raise：worker 未运行/超时/异常都返回 { ok:false, code, error }。
 */
export async function jevScore(
  prompt: string,
  candidates: string[],
  opts: { timeoutMs?: number } = {},
): Promise<
  { ok: true; scores: number[]; seconds: number } | { ok: false; code: string; error: string }
> {
  const running = getJevActive();
  if (!running) return { ok: false, code: "jev_not_running", error: "JEV worker 未运行" };
  if (!prompt) return { ok: false, code: "jev_bad_request", error: "prompt 不能为空" };
  if (!candidates.length)
    return { ok: false, code: "jev_bad_request", error: "candidates 不能为空" };

  const timeoutMs = opts.timeoutMs ?? 3000;
  const id = opSeq++;
  const t0 = Date.now();
  const w = activeWorker;
  if (!w || w.proc.exitCode !== null) {
    return { ok: false, code: "jev_not_running", error: "JEV worker 未运行" };
  }
  try {
    const scores = await new Promise<number[]>((resolve, reject) => {
      const timer = setTimeout(() => {
        w.pending.delete(id);
        reject(new Error(`JEV 评分超时（${timeoutMs}ms）`));
      }, timeoutMs);
      w.pending.set(id, { resolve, reject, timer });
      void workerSend({ msg: "score", id, prompt, candidates }).catch(reject);
    });
    if (scores.length !== candidates.length) {
      return {
        ok: false,
        code: "jev_bad_response",
        error: `评分数量不匹配：${scores.length} != ${candidates.length}`,
      };
    }
    return { ok: true, scores, seconds: (Date.now() - t0) / 1000 };
  } catch (e) {
    const error = e instanceof Error ? e.message : String(e);
    const code = error.includes("超时") ? "jev_timeout" : "jev_worker_error";
    logEvent({
      level: "warn",
      source: "jev",
      event: "jev.score.failed",
      message: error,
      detail: { code },
    });
    return { ok: false, code, error };
  }
}

/** 综合状态（设置页展示 + 评估器前置检查共用）。 */
export async function getJevStatus(): Promise<{
  engineInstalled: boolean;
  engineVersion: string | null;
  pythonFound: boolean;
  pythonPath: string | null;
  modelRepo: string;
  modelReady: boolean;
  workerRunning: boolean;
}> {
  const pythonPath = await findJevPython();
  const version = await getJevEngineVersion();
  const repo = getJevModelRepo();
  return {
    engineInstalled: version !== null,
    engineVersion: version,
    pythonFound: !!pythonPath,
    pythonPath,
    modelRepo: repo,
    modelReady: isJevModelReady(repo),
    workerRunning: getJevActive() !== null,
  };
}
