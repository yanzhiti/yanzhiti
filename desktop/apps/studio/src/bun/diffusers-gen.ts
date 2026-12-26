import { existsSync, rmSync, mkdirSync, statSync } from "fs";
import path from "path";
import { getDataDir } from "./paths";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { spawn, spawnSync } from "./proc";

/**
 * Diffusers 本地生图引擎（跨平台：Windows / macOS / Linux）。
 *
 * 基于 HuggingFace diffusers 库，支持 CUDA / Intel XPU / CPU 三档设备。
 * 模型路径可由用户自行配置（指向含 model_index.json 的目录），也可从
 * 预设列表一键下载。通过 pip 安装到 userData/engines/diffusers 独立 venv，
 * 常驻 worker（diffusers-worker.py）加载模型后反复生成。
 */

// ---------------------------------------------------------------------------
// 预设模型目录
// ---------------------------------------------------------------------------

export type DiffusersModelInfo = {
  id: string;
  label: string;
  description: string;
  /** HuggingFace 仓库 id（用于一键下载）。 */
  repoId: string;
  defaultSteps: number;
  defaultGuidance: number;
  /** 权重近似大小（GB）。 */
  approxSizeGb: number;
};

export const DIFFUSERS_MODELS: DiffusersModelInfo[] = [
  {
    id: "qwen-image",
    label: "Qwen-Image（通义万相）",
    description: "阿里通义千问文生图模型，中文理解强，质量高",
    repoId: "Qwen/Qwen-Image",
    defaultSteps: 30,
    defaultGuidance: 7.0,
    approxSizeGb: 20,
  },
  {
    id: "flux-schnell",
    label: "FLUX.1 Schnell",
    description: "Black Forest Labs 4 步蒸馏模型，速度与质量均衡",
    repoId: "black-forest-labs/FLUX.1-schnell",
    defaultSteps: 4,
    defaultGuidance: 0.0,
    approxSizeGb: 24,
  },
  {
    id: "sdxl-base",
    label: "SDXL Base 1.0",
    description: "Stability AI 旗舰模型，生态成熟、LoRA 丰富",
    repoId: "stabilityai/stable-diffusion-xl-base-1.0",
    defaultSteps: 30,
    defaultGuidance: 7.5,
    approxSizeGb: 7,
  },
  {
    id: "sd15",
    label: "Stable Diffusion 1.5",
    description: "经典轻量模型，CPU 也能跑，适合入门",
    repoId: "runwayml/stable-diffusion-v1-5",
    defaultSteps: 25,
    defaultGuidance: 7.5,
    approxSizeGb: 4,
  },
];

export function findDiffusersModel(id: string): DiffusersModelInfo | null {
  return DIFFUSERS_MODELS.find((m) => m.id === id) ?? null;
}

// ---------------------------------------------------------------------------
// 引擎环境（venv）管理 —— 跨平台（Windows: Scripts/，Unix: bin/）
// ---------------------------------------------------------------------------

export type DiffusersGenStatus = {
  /** 平台是否支持（全平台支持，始终 true）。 */
  supported: boolean;
  /** 是否找到 python3。 */
  pythonFound: boolean;
  pythonPath: string | null;
  /** venv + diffusers 是否已安装。 */
  engineInstalled: boolean;
  version: string | null;
  /** 检测到的推理设备：cuda / xpu / cpu。 */
  device: "cuda" | "xpu" | "cpu";
  binDir: string | null;
};

function getSearchPath(): string {
  const home = process.env.HOME ?? process.env.USERPROFILE ?? "";
  const sep = process.platform === "win32" ? ";" : ":";
  const extra = [
    "/opt/homebrew/bin",
    "/usr/local/bin",
    home ? `${home}/.local/bin` : "",
    home ? `${home}/bin` : "",
  ];
  const current = process.env.PATH ?? "";
  return [...extra, current].filter(Boolean).join(sep);
}

/** diffusers venv 根目录（userData/engines/diffusers）。 */
function getEngineDir(): string {
  return getDataDir("engines", "diffusers");
}

/** venv 的 bin/Scripts 目录（跨平台）。 */
function getVenvBinDir(): string {
  return path.join(getEngineDir(), process.platform === "win32" ? "Scripts" : "bin");
}

/** venv 内可执行文件完整路径。 */
function venvBinary(name: string): string {
  const exe = process.platform === "win32" && !name.endsWith(".exe") ? `${name}.exe` : name;
  return path.join(getVenvBinDir(), exe);
}

/** venv 内的 python 解释器路径。 */
function enginePython(): string {
  return venvBinary("python");
}

async function findPython(): Promise<string | null> {
  const candidates = [
    "python3.12",
    "python3.11",
    "python3.10",
    "python3.13",
    "python3",
    "python",
    "py",
  ];
  for (const name of candidates) {
    const p = Bun.which(name, { PATH: getSearchPath() });
    if (!p) continue;
    const v = await getPythonVersion(p);
    if (v && v >= 10 && v <= 14) return p;
  }
  return null;
}

async function getPythonVersion(bin: string): Promise<number | null> {
  try {
    // spawnSync 是阻塞调用，PATH 里的异常 python 脚本会卡住事件循环；加 5s 超时兜底。
    const proc = spawnSync([bin, "--version"], { stdout: "pipe", stderr: "pipe", timeout: 5_000 });
    const m = `${proc.stdout} ${proc.stderr}`.toString().match(/Python\s+3\.(\d+)\./);
    return m ? Number(m[1]) : null;
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------------------
// 安装日志广播
// ---------------------------------------------------------------------------

type LogCallback = (text: string) => void;
const logListeners = new Set<LogCallback>();

export function onInstallLog(cb: LogCallback): () => void {
  logListeners.add(cb);
  return () => logListeners.delete(cb);
}

function emitLog(text: string): void {
  for (const cb of logListeners) {
    try {
      cb(text);
    } catch {}
  }
}

async function streamLines(stream: ReadableStream<Uint8Array>, onError = false): Promise<void> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() ?? "";
      for (const line of lines) {
        if (line.trim()) emitLog((onError ? "[stderr] " : "") + line.trimEnd());
      }
    }
    if (buf.trim()) emitLog((onError ? "[stderr] " : "") + buf.trimEnd());
  } catch {}
}

async function getDiffusersVersion(): Promise<string | null> {
  const py = enginePython();
  if (!existsSync(py)) return null;
  try {
    // venv 内 python 跑 import 元数据可能较慢，但仍需超时兜底，否则损坏的 venv
    // / 异常 python 会卡住事件循环。10s 足够，超时按无版本返回。
    const proc = spawnSync(
      [py, "-c", "import importlib.metadata as m; print(m.version('diffusers'))"],
      { stdout: "pipe", stderr: "pipe", timeout: 10_000 },
    );
    const out = proc.stdout.toString().trim();
    return out || null;
  } catch {
    return null;
  }
}

/** 检测可用推理设备（通过 venv 内 python 探测，未装则回退 cpu）。 */
async function detectDevice(): Promise<"cuda" | "xpu" | "cpu"> {
  const py = enginePython();
  if (!existsSync(py)) return "cpu";
  try {
    const script =
      "import torch\n" +
      "if torch.cuda.is_available(): print('cuda')\n" +
      "else:\n" +
      "  try:\n" +
      "    import intel_extension_for_pytorch\n" +
      "    if torch.xpu.is_available(): print('xpu')\n" +
      "    else: print('cpu')\n" +
      "  except ImportError: print('cpu')\n";
    const proc = spawnSync([py, "-c", script], { stdout: "pipe", stderr: "pipe", timeout: 15_000 });
    const out = proc.stdout.toString().trim();
    if (out === "cuda" || out === "xpu" || out === "cpu") return out;
    return "cpu";
  } catch {
    return "cpu";
  }
}

export async function getDiffusersGenStatus(): Promise<DiffusersGenStatus> {
  const supported = true;
  const pythonPath = await findPython();
  const version = await getDiffusersVersion();
  const device = await detectDevice();
  return {
    supported,
    pythonFound: !!pythonPath,
    pythonPath,
    engineInstalled: version !== null,
    version,
    device,
    binDir: version ? getVenvBinDir() : null,
  };
}

// ---------------------------------------------------------------------------
// 引擎安装
// ---------------------------------------------------------------------------

/**
 * 一键安装 diffusers 引擎。按检测到的设备选择 torch 安装包：
 * - CUDA: torch (自带 CUDA 运行时)
 * - XPU: torch + intel-extension-for-pytorch
 * - CPU: torch (CPU 版)
 */
export async function downloadDiffusersEngine(): Promise<{
  ok: boolean;
  error?: string;
  version?: string;
}> {
  const python = await findPython();
  if (!python) {
    return { ok: false, error: "未找到 python3，请先安装 Python 3.10+" };
  }

  const engineDir = getEngineDir();
  const enginePy = enginePython();
  const pyMinor = await getPythonVersion(python);

  if (existsSync(enginePy)) {
    const envMinor = await getPythonVersion(enginePy);
    if (envMinor !== null && pyMinor !== null && envMinor !== pyMinor) {
      emitLog(`venv Python ${envMinor} 与目标 ${pyMinor} 不一致，重建虚拟环境…`);
      try {
        rmSync(engineDir, { recursive: true, force: true });
      } catch (e) {
        const err = `重建虚拟环境失败：${e instanceof Error ? e.message : e}`;
        logEvent({
          source: "agent",
          level: "warn",
          event: "diffusers.venv_rebuild_failed",
          message: err,
        });
        return { ok: false, error: err };
      }
    }
  }

  const uv = Bun.which("uv", { PATH: getSearchPath() });

  // ---- 创建 venv ----
  if (!existsSync(enginePy)) {
    if (uv) {
      emitLog(`$ uv venv --clear --python ${python} ${engineDir}`);
      const venv = spawnSync([uv, "venv", "--clear", "--python", python, engineDir], {
        stdout: "pipe",
        stderr: "pipe",
      });
      if (venv.exitCode !== 0) {
        return { ok: false, error: venv.stderr.toString().slice(0, 500) || "创建虚拟环境失败" };
      }
    } else {
      emitLog(`$ ${python} -m venv --clear ${engineDir}`);
      const venv = spawnSync([python, "-m", "venv", "--clear", engineDir], {
        stdout: "pipe",
        stderr: "pipe",
      });
      if (venv.exitCode !== 0) {
        return { ok: false, error: venv.stderr.toString().slice(0, 500) || "创建虚拟环境失败" };
      }
    }
  }

  // ---- 安装依赖（默认源失败自动换清华镜像重试） ----
  const mirror = "https://pypi.tuna.tsinghua.edu.cn/simple";
  const deps = [
    "diffusers",
    "transformers",
    "accelerate",
    "safetensors",
    "huggingface_hub",
    "pillow",
  ];
  // torch 单独装（大包，CPU/CPU 分索引）。
  const torchInstall = uv
    ? [uv, "pip", "install", "--python", enginePy, "torch"]
    : [venvBinary("pip"), "install", "torch"];

  const runInstall = async (cmd: string[], indexArgs: string[]): Promise<number> => {
    emitLog(`$ ${[...cmd, ...indexArgs].join(" ")}`);
    const proc = spawn([...cmd, ...indexArgs], { stdout: "pipe", stderr: "pipe" });
    await Promise.all([streamLines(proc.stdout), streamLines(proc.stderr, true)]);
    return await proc.exited;
  };

  const makeCmd = (pkgs: string[]) =>
    uv
      ? [uv, "pip", "install", "--python", enginePy, ...pkgs]
      : [venvBinary("pip"), "install", ...pkgs];

  // 先装 torch
  let code = await runInstall(torchInstall, []);
  if (code !== 0) {
    emitLog(`默认源安装 torch 失败（退出码 ${code}），改用清华镜像重试…`);
    code = await runInstall(torchInstall, ["-i", mirror]);
  }
  if (code !== 0) {
    return { ok: false, error: `torch 安装失败（退出码 ${code}），请检查网络/代理后重试` };
  }

  // 再装 diffusers 系
  const depsCmd = makeCmd(deps);
  code = await runInstall(depsCmd, []);
  if (code !== 0) {
    emitLog(`默认源安装依赖失败（退出码 ${code}），改用清华镜像重试…`);
    code = await runInstall(depsCmd, ["-i", mirror]);
  }
  if (code !== 0) {
    return { ok: false, error: `diffusers 依赖安装失败（退出码 ${code}），详见安装日志` };
  }

  // 检测设备，若 Intel XPU 则额外装 IPEX
  const device = await detectDevice();
  if (device === "xpu") {
    emitLog("检测到 Intel XPU，安装 intel-extension-for-pytorch…");
    const ipexCmd = makeCmd(["intel-extension-for-pytorch"]);
    const ic = await runInstall(ipexCmd, []);
    if (ic !== 0) {
      emitLog(`IPEX 安装失败（退出码 ${ic}），将回退到 CPU 模式`);
    }
  }

  const version = await getDiffusersVersion();
  emitLog(version ? `安装成功：diffusers ${version}（设备 ${device}）` : "安装成功");
  return { ok: true, version: version ?? undefined };
}

// ---------------------------------------------------------------------------
// 模型路径解析（用户自配 or 预设下载到 engines/diffusers-models/<id>）
// ---------------------------------------------------------------------------

/** 预设模型下载目录。 */
function presetModelDir(modelId: string): string {
  return getDataDir("engines", "diffusers-models", modelId);
}

/** 用户自配的模型路径（settings）。 */
function customModelPath(): string {
  return (getSetting("IMG_DIFFUSERS_MODEL_PATH") || "").trim();
}

/**
 * 解析当前要用的模型路径：
 * - 若用户填了自配路径 → 用自配路径
 * - 否则用预设模型 id 对应的下载目录
 */
export function resolveModelPath(modelId: string): string {
  const custom = customModelPath();
  if (custom) return custom;
  // 路径遍历防护：无自配路径时 modelId 直接拼进 getDataDir 路径，
  // 含分隔符或 .. 会遍历到数据目录之外。返回不存在路径让 isValidModelDir 拒绝。
  if (/[\\/]/.test(modelId) || modelId.includes("..")) return "<invalid-model-id>";
  return presetModelDir(modelId);
}

/** 校验某路径是否为有效的 diffusers 模型目录。 */
export function isValidModelDir(dir: string): boolean {
  try {
    return (
      existsSync(dir) &&
      statSync(dir).isDirectory() &&
      existsSync(path.join(dir, "model_index.json"))
    );
  } catch {
    return false;
  }
}

/** 返回已下载（可生成）的预设模型 id 列表。 */
export function getDownloadedDiffusersModels(): string[] {
  const result: string[] = [];
  for (const m of DIFFUSERS_MODELS) {
    if (isValidModelDir(presetModelDir(m.id))) result.push(m.id);
  }
  return result;
}

// ---------------------------------------------------------------------------
// 模型下载（预设模型从 HuggingFace 拉取，带进度）
// ---------------------------------------------------------------------------

export type DiffusersModelDownloadProgress = {
  modelId: string;
  fileName: string;
  received: number;
  total: number;
  doneBytes: number;
  allBytes: number;
  filesDone: number;
  filesTotal: number;
  percent: number;
  stage: "downloading" | "done" | "error";
};

type ProgressCallback = (p: DiffusersModelDownloadProgress) => void;
const progressListeners = new Set<ProgressCallback>();

export function onDiffusersModelProgress(cb: ProgressCallback): () => void {
  progressListeners.add(cb);
  return () => progressListeners.delete(cb);
}

function emitProgress(p: DiffusersModelDownloadProgress): void {
  for (const cb of progressListeners) {
    try {
      cb(p);
    } catch {}
  }
}

function modelHelperScript(): string {
  return path.join(import.meta.dir, "diffusers-model.py");
}

const activeDownloads = new Map<string, Promise<{ ok: boolean; error?: string }>>();

export function downloadDiffusersModel(modelId: string): Promise<{ ok: boolean; error?: string }> {
  const existing = activeDownloads.get(modelId);
  if (existing) return existing;
  const p = doDownloadModel(modelId).finally(() => {
    activeDownloads.delete(modelId);
  });
  activeDownloads.set(modelId, p);
  return p;
}

async function doDownloadModel(modelId: string): Promise<{ ok: boolean; error?: string }> {
  const model = findDiffusersModel(modelId);
  if (!model) return { ok: false, error: `未知模型：${modelId}` };
  const py = enginePython();
  if (!existsSync(py)) {
    return { ok: false, error: "Diffusers 引擎未安装，请先点击「下载引擎」" };
  }

  const dest = presetModelDir(model.id);
  if (isValidModelDir(dest)) {
    emitLog(`模型 ${model.label} 已下载，无需重复下载。`);
    return { ok: true };
  }

  emitLog(`开始下载模型：${model.label}（${model.repoId}）…`);
  mkdirSync(dest, { recursive: true });

  const proc = spawn([py, modelHelperScript(), "download", model.repoId, dest], {
    stdout: "pipe",
    stderr: "pipe",
  });

  let filesDone = 0;
  let filesTotal = 0;
  const dec = new TextDecoder();
  let buf = "";

  (async () => {
    const reader = proc.stdout.getReader();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() ?? "";
      for (const line of lines) {
        const l = line.trim();
        if (l.startsWith("FILE ")) {
          filesTotal++;
          emitProgress({
            modelId: model.id,
            fileName: l.split(" ")[1] ?? "",
            received: 0,
            total: 0,
            doneBytes: 0,
            allBytes: 0,
            filesDone,
            filesTotal,
            percent: 0,
            stage: "downloading",
          });
        } else if (l.startsWith("DONE ")) {
          filesDone++;
          emitProgress({
            modelId: model.id,
            fileName: l.split(" ")[1] ?? "",
            received: 0,
            total: 0,
            doneBytes: 0,
            allBytes: 0,
            filesDone,
            filesTotal,
            percent: filesTotal > 0 ? Math.round((filesDone / filesTotal) * 100) : 0,
            stage: "downloading",
          });
        }
      }
    }
  })();

  // stderr 转发到日志（含 tqdm 进度）
  (async () => {
    const reader = proc.stderr.getReader();
    let ebuf = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      ebuf += dec.decode(value, { stream: true });
      const lines = ebuf.split("\r");
      ebuf = lines.pop() ?? "";
      for (const line of lines) {
        if (line.trim()) emitLog(line.trimEnd());
        const m = line.match(/(\d+(?:\.\d+)?)([KMG]?)B\/(\d+(?:\.\d+)?)([KMG]?)B/);
        if (m) {
          const unit = (v: string) => (v === "K" ? 1e3 : v === "M" ? 1e6 : v === "G" ? 1e9 : 1);
          const received = parseFloat(m[1]!) * unit(m[2]!);
          const total = parseFloat(m[3]!) * unit(m[4]!);
          emitProgress({
            modelId: model.id,
            fileName: "",
            received,
            total,
            doneBytes: 0,
            allBytes: total,
            filesDone,
            filesTotal,
            percent: total > 0 ? Math.round((received / total) * 100) : 0,
            stage: "downloading",
          });
        }
      }
    }
  })();

  const code = await proc.exited;
  if (code !== 0) {
    emitLog(`模型 ${model.label} 下载失败（退出码 ${code}）`);
    return { ok: false, error: `下载失败（退出码 ${code}），详见日志` };
  }
  emitProgress({
    modelId: model.id,
    fileName: "",
    received: 0,
    total: 0,
    doneBytes: 0,
    allBytes: 0,
    filesDone,
    filesTotal,
    percent: 100,
    stage: "done",
  });
  emitLog(`模型 ${model.label} 下载完成。`);
  return { ok: true };
}

// ---------------------------------------------------------------------------
// 常驻 worker（模型驻留内存，反复生成）
// ---------------------------------------------------------------------------

export type DiffusersGenPhase = {
  modelId: string;
  phase: "idle" | "starting" | "loading" | "loaded" | "generating" | "error";
  seconds?: number;
  step?: number;
  total?: number;
  message?: string;
};

type PhaseCallback = (p: DiffusersGenPhase) => void;
const phaseListeners = new Set<PhaseCallback>();

export function onDiffusersGenPhase(cb: PhaseCallback): () => void {
  phaseListeners.add(cb);
  return () => phaseListeners.delete(cb);
}

function emitPhase(p: DiffusersGenPhase): void {
  for (const cb of phaseListeners) {
    try {
      cb(p);
    } catch {}
  }
}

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

type ActiveWorker = {
  modelId: string;
  proc: PipeProc;
  pendingLoad: { resolve: (r: { ok: boolean; error?: string }) => void } | null;
  pendingGen: { resolve: (r: { ok: boolean; error?: string }) => void } | null;
};

let activeWorker: ActiveWorker | null = null;

function workerScript(): string {
  return path.join(import.meta.dir, "diffusers-worker.py");
}

export function getDiffusersActiveModel(): { modelId: string } | null {
  if (!activeWorker || activeWorker.proc.exitCode !== null) return null;
  return { modelId: activeWorker.modelId };
}

function handleWorkerLine(line: string): void {
  const w = activeWorker;
  if (!w) return;
  let obj: { type?: string; phase?: string; seconds?: number; message?: string; device?: string };
  try {
    obj = JSON.parse(line);
  } catch {
    return;
  }
  switch (obj.type) {
    case "phase":
      if (obj.phase === "loading") {
        emitPhase({ modelId: w.modelId, phase: "loading", seconds: obj.seconds ?? 0 });
      } else if (obj.phase === "generating") {
        emitPhase({ modelId: w.modelId, phase: "generating" });
      }
      break;
    case "loaded": {
      emitPhase({ modelId: w.modelId, phase: "loaded", seconds: obj.seconds });
      const l = w.pendingLoad;
      w.pendingLoad = null;
      l?.resolve({ ok: true });
      break;
    }
    case "done": {
      const g = w.pendingGen;
      w.pendingGen = null;
      g?.resolve({ ok: true });
      break;
    }
    case "error": {
      const err = obj.message ?? "worker 错误";
      if (w.pendingLoad) {
        const l = w.pendingLoad;
        w.pendingLoad = null;
        l.resolve({ ok: false, error: err });
      } else if (w.pendingGen) {
        const g = w.pendingGen;
        w.pendingGen = null;
        g.resolve({ ok: false, error: err });
      }
      emitPhase({ modelId: w.modelId, phase: "error", message: err });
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
  })();
  (async () => {
    const reader = w.proc.stderr.getReader();
    let ebuf = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      ebuf += dec.decode(value, { stream: true });
      const lines = ebuf.split("\r");
      ebuf = lines.pop() ?? "";
      for (const line of lines) {
        if (line.trim()) emitLog(line.trimEnd());
        const m = line.match(/(\d+)\s*\/\s*(\d+)/);
        if (m) {
          emitPhase({
            modelId: w.modelId,
            phase: "generating",
            step: Number(m[1]),
            total: Number(m[2]),
          });
        }
      }
    }
  })();
}

async function workerSend(obj: Record<string, unknown>): Promise<void> {
  const w = activeWorker;
  if (!w) throw new Error("worker 未运行");
  await w.proc.stdin.write(new TextEncoder().encode(JSON.stringify(obj) + "\n"));
  w.proc.stdin.flush?.();
}

/**
 * 启动并加载模型到常驻 worker。同一模型已启动 → 直接返回 already。
 */
export async function startDiffusersModel(
  modelId: string,
): Promise<{ ok: boolean; error?: string; already?: boolean }> {
  const py = enginePython();
  if (!existsSync(py)) {
    return { ok: false, error: "Diffusers 引擎未安装，请先点击「下载引擎」" };
  }
  const modelPath = resolveModelPath(modelId);
  if (!isValidModelDir(modelPath)) {
    const m = findDiffusersModel(modelId);
    return {
      ok: false,
      error: `模型路径无效（未找到 model_index.json）：${modelPath}。请先下载模型或配置正确的本地路径（约 ${m?.approxSizeGb ?? "?"}GB）`,
    };
  }

  const cur = getDiffusersActiveModel();
  if (cur && cur.modelId === modelId) {
    return { ok: true, already: true };
  }
  await stopDiffusersModel();

  const model = findDiffusersModel(modelId);
  emitLog(`启动模型：${model?.label ?? modelId}…`);
  emitPhase({ modelId, phase: "starting" });
  let proc: PipeProc;
  try {
    proc = spawn([py, workerScript()], {
      stdout: "pipe",
      stderr: "pipe",
      stdin: "pipe",
    }) as unknown as PipeProc;
  } catch (e) {
    const err = `启动 worker 失败：${e instanceof Error ? e.message : e}`;
    logEvent({
      source: "agent",
      level: "warn",
      event: "diffusers.worker_spawn_failed",
      message: err,
      detail: { modelId },
    });
    emitPhase({ modelId, phase: "error", message: err });
    return { ok: false, error: err };
  }
  activeWorker = { modelId, proc, pendingLoad: null, pendingGen: null };
  pumpWorkerStreams();
  const loadResult = new Promise<{ ok: boolean; error?: string }>((resolve) => {
    activeWorker!.pendingLoad = { resolve };
  });
  void proc.exited
    .then((code) => {
      const w = activeWorker;
      if (!w) return;
      if (w.pendingLoad) {
        const l = w.pendingLoad;
        w.pendingLoad = null;
        l.resolve({ ok: false, error: `worker 进程提前退出（退出码 ${code}）` });
      }
      if (w.pendingGen) {
        const g = w.pendingGen;
        w.pendingGen = null;
        g.resolve({ ok: false, error: `worker 进程在生成过程中退出（退出码 ${code}）` });
      }
      if (activeWorker === w) activeWorker = null;
      emitPhase({ modelId: w.modelId, phase: "error", message: `worker 退出（退出码 ${code}）` });
    })
    .catch((e) => {
      // proc.exited reject 防御：Bun 通常 resolve 不 reject，但缺 catch 会成 unhandled
      // rejection 致 process.exit(1)。与 watchdog-bridge.ts 的 exited.catch 同模式。
      const w = activeWorker;
      logEvent({
        source: "agent",
        level: "warn",
        event: "diffusers.worker_exited_rejected",
        message: `worker exited rejected：${e instanceof Error ? e.message : String(e)}`,
        detail: { modelId: w?.modelId },
      });
      if (w && w.proc === proc) {
        if (w.pendingLoad) {
          const l = w.pendingLoad;
          w.pendingLoad = null;
          l.resolve({
            ok: false,
            error: `worker exited rejected：${e instanceof Error ? e.message : String(e)}`,
          });
        }
        if (w.pendingGen) {
          const g = w.pendingGen;
          w.pendingGen = null;
          g.resolve({
            ok: false,
            error: `worker exited rejected：${e instanceof Error ? e.message : String(e)}`,
          });
        }
        activeWorker = null;
      }
    });
  try {
    await workerSend({ msg: "load", modelPath, device: "auto", torchDtype: "fp16" });
  } catch (e) {
    // workerSend 失败（stdin 写入失败 / worker 已退出）：清理 activeWorker 和 pendingLoad，
    // 否则 activeWorker 残留指向坏 worker，下次 startDiffusersModel 的 stopDiffusersModel
    // 会给坏 stdin 发 quit（无效），且 pendingLoad 的 promise 永远 pending（虽无人 await，但属泄漏）。
    const w = activeWorker;
    if (w && w.proc === proc) {
      activeWorker = null;
      if (w.pendingLoad) {
        const l = w.pendingLoad;
        w.pendingLoad = null;
        l.resolve({ ok: false, error: `发送加载指令失败：${e instanceof Error ? e.message : e}` });
      }
    }
    try {
      proc.kill();
    } catch {
      /* 可能已退出 */
    }
    const err = `发送加载指令失败：${e instanceof Error ? e.message : e}`;
    logEvent({
      source: "agent",
      level: "warn",
      event: "diffusers.worker_load_failed",
      message: err,
      detail: { modelId },
    });
    emitPhase({ modelId, phase: "error", message: err });
    return { ok: false, error: err };
  }
  const r = await loadResult;
  if (r.ok) {
    emitLog(`模型 ${model?.label ?? modelId} 已加载完成，可快速生图。`);
  } else {
    emitLog(`模型 ${model?.label ?? modelId} 加载失败：${r.error}`);
  }
  return r;
}

/** 停止常驻 worker。 */
export async function stopDiffusersModel(): Promise<{ ok: boolean }> {
  const w = activeWorker;
  activeWorker = null;
  if (!w) return { ok: true };
  const modelId = w.modelId;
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
  emitPhase({ modelId, phase: "idle" });
  return { ok: true };
}

// ---------------------------------------------------------------------------
// 生成
// ---------------------------------------------------------------------------

export type DiffusersGenerateParams = {
  modelId: string;
  prompt: string;
  negativePrompt?: string;
  width: number;
  height: number;
  steps: number;
  seed?: number;
  guidance?: number;
  outputPath: string;
};

let activeGenerate: Promise<unknown> | null = null;

function generateViaWorker(
  params: DiffusersGenerateParams,
): Promise<{ ok: boolean; error?: string }> {
  return new Promise((resolve) => {
    const w = activeWorker;
    if (!w) {
      resolve({ ok: false, error: "worker 未运行" });
      return;
    }
    // 并发保护：如果已有 pendingGen，说明上一次生成尚未完成（可能来自 generateWithDiffusers
    // 自动启动路径中 startDiffusersModel 的 await 窗口期间另一调用抢先设置了 pendingGen）。
    // 直接覆盖会导致被覆盖方的 promise 永远 pending（hang 30min timeout），且 "done" 回复
    // 会 resolve 到错误的调用方。与 worker 端 _busy lock 对称。
    if (w.pendingGen) {
      resolve({ ok: false, error: "worker 正在生成上一条图片，请稍候" });
      return;
    }
    let settled = false;
    const settle = (r: { ok: boolean; error?: string }) => {
      if (settled) return;
      settled = true;
      resolve(r);
    };
    const timeout = setTimeout(() => {
      if (w.pendingGen) w.pendingGen = null;
      settle({ ok: false, error: "worker 生成超时（超过 30 分钟），已终止等待" });
    }, 30 * 60_000);
    w.pendingGen = {
      resolve: (r) => {
        clearTimeout(timeout);
        settle(r);
      },
    };
    workerSend({
      msg: "generate",
      prompt: params.prompt,
      negativePrompt: params.negativePrompt ?? "",
      width: params.width,
      height: params.height,
      steps: params.steps,
      seed: params.seed ?? 42,
      guidance: params.guidance ?? 7.5,
      output: params.outputPath,
    }).catch((e) => {
      const err = `发送生成指令失败：${e instanceof Error ? e.message : e}`;
      logEvent({
        source: "agent",
        level: "warn",
        event: "diffusers.worker_gen_send_failed",
        message: err,
        detail: { modelId: params.modelId },
      });
      settle({ ok: false, error: err });
    });
  });
}

export async function generateWithDiffusers(
  params: DiffusersGenerateParams,
): Promise<{ ok: boolean; error?: string }> {
  if (activeGenerate) {
    return { ok: false, error: "上一次生图仍在进行中，请稍候" };
  }
  const modelPath = resolveModelPath(params.modelId);
  if (!isValidModelDir(modelPath)) {
    const m = findDiffusersModel(params.modelId);
    return {
      ok: false,
      error: `模型路径无效：${modelPath}。请先下载模型（约 ${m?.approxSizeGb ?? "?"}GB）或配置正确的本地路径`,
    };
  }

  // 常驻 worker 已启动同模型 → 直接走内存生成。
  const worker = getDiffusersActiveModel();
  if (worker && worker.modelId === params.modelId) {
    const w = generateViaWorker(params);
    activeGenerate = w.finally(() => {
      activeGenerate = null;
    });
    return w;
  }

  // 未启动常驻 worker → 自动启动（加载一次）再生成。
  // 注意：不在 finally 里 stopDiffusersModel！image-gen.ts 的批量生成会在循环里
  // 多次调本函数，每次 stop→start 会让模型重复加载（10s+），性能灾难。
  // worker 的释放由 image-gen.ts 在批量循环结束后统一处理（仅自动启动时 stop），
  // 或由用户手动 stopDiffusersModel / 切换模型时释放。
  const startR = await startDiffusersModel(params.modelId);
  if (!startR.ok) {
    return { ok: false, error: startR.error ?? "模型启动失败" };
  }
  const w = generateViaWorker(params);
  activeGenerate = w.finally(() => {
    activeGenerate = null;
  });
  return await w;
}
