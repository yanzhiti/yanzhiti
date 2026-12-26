import { existsSync, mkdirSync, readdirSync, rmSync, writeFileSync } from "fs";
import path from "path";

import { getDataDir } from "./paths";
import { logEvent } from "./app-log";
import { spawn, spawnSync } from "./proc";

/**
 * vLLM 引擎一键安装 —— 将 `vllm` 装入独立 venv（`userData/engines/vllm`），
 * 安装日志实时推送到前端。与 ppocr.ts / mlx-gen.ts 的安装模式同构。
 *
 * vLLM 需要 NVIDIA GPU（CUDA）；无 CUDA 时仍允许安装（用户可能在 WSL 或
 * 远程机器上使用），但会在日志中给出明确警告。
 */

// ---------------------------------------------------------------------------
// 引擎目录 / venv 路径
// ---------------------------------------------------------------------------

/** venv 根目录（userData/engines/vllm）。 */
export function getEngineDir(): string {
  return getDataDir("engines", "vllm");
}

/** venv 的 bin/Scripts 目录（跨平台）。 */
export function getVenvBinDir(): string {
  return path.join(getEngineDir(), process.platform === "win32" ? "Scripts" : "bin");
}

/** venv 内可执行文件完整路径。 */
export function venvBinary(name: string): string {
  const exe = process.platform === "win32" && !name.endsWith(".exe") ? `${name}.exe` : name;
  return path.join(getVenvBinDir(), exe);
}

/** venv 内的 python 解释器路径（供 runtime checkBinary 使用）。 */
export function getVenvPython(): string {
  return venvBinary("python");
}

// ---------------------------------------------------------------------------
// Python 探测
// ---------------------------------------------------------------------------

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
  return [...extra, current].join(sep);
}

/**
 * 找系统 Python。vLLM 官方支持 3.9–3.12，优先 3.12 / 3.11 / 3.10，
 * 3.13 兜底（vLLM 正在适配中）。
 */
async function findPython(): Promise<string | null> {
  const candidates = ["python3.12", "python3.11", "python3.10", "python3.13", "python3", "python"];
  for (const name of candidates) {
    const p = Bun.which(name, { PATH: getSearchPath() });
    if (!p) continue;
    const v = await getPythonVersion(p);
    if (v && v >= 9 && v <= 13) return p;
  }
  return null;
}

/** 返回 Python 的 minor 版本（3.x 中的 x），解析失败返回 null。 */
async function getPythonVersion(bin: string): Promise<number | null> {
  try {
    // spawnSync 是阻塞调用，异常 python 脚本会卡住事件循环；加 5s 超时兜底。
    const proc = spawnSync([bin, "--version"], { stdout: "pipe", stderr: "pipe", timeout: 5_000 });
    const m = `${proc.stdout} ${proc.stderr}`.toString().match(/Python\s+3\.(\d+)\./);
    return m ? Number(m[1]) : null;
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------------------
// CUDA 检测
// ---------------------------------------------------------------------------

/** 检测 NVIDIA CUDA 是否可用（nvidia-smi 或 nvcc 存在）。 */
export async function hasCuda(): Promise<boolean> {
  const nvidiaSmi = Bun.which("nvidia-smi", { PATH: getSearchPath() });
  if (nvidiaSmi) return true;
  const nvcc = Bun.which("nvcc", { PATH: getSearchPath() });
  if (nvcc) return true;
  // Windows: 检查常见安装路径
  if (process.platform === "win32") {
    const base = "C:\\Program Files\\NVIDIA Corporation";
    try {
      if (existsSync(base)) return true;
    } catch {}
  }
  return false;
}

// ---------------------------------------------------------------------------
// 安装日志广播
// ---------------------------------------------------------------------------

type LogCallback = (text: string) => void;
const logListeners = new Set<LogCallback>();

export function onVllmInstallLog(cb: LogCallback): () => void {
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

/** 逐行读取子进程输出并转发到安装日志。 */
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
  } catch {
    // 流中断忽略
  }
}

// ---------------------------------------------------------------------------
// 版本检测
// ---------------------------------------------------------------------------

/** 读取 venv 里已安装的 vllm 版本（未安装返回 null）。 */
async function getVllmVersion(): Promise<string | null> {
  const py = getVenvPython();
  if (!existsSync(py)) return null;
  try {
    // venv 内 import 元数据可能较慢，但仍需超时兜底，否则损坏的 venv 会卡住事件循环。
    const proc = spawnSync([py, "-c", "import importlib.metadata as m; print(m.version('vllm'))"], {
      stdout: "pipe",
      stderr: "pipe",
      timeout: 10_000,
    });
    const out = proc.stdout.toString().trim();
    return out || null;
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------------------
// 安装状态
// ---------------------------------------------------------------------------

export type VllmInstallStatus = {
  pythonFound: boolean;
  pythonPath: string | null;
  engineInstalled: boolean;
  version: string | null;
  hasCuda: boolean;
  installInterrupted: boolean;
};

export async function getVllmInstallStatus(): Promise<VllmInstallStatus> {
  const pythonPath = await findPython();
  const version = await getVllmVersion();
  const cuda = await hasCuda();
  return {
    pythonFound: !!pythonPath,
    pythonPath,
    engineInstalled: version !== null,
    version,
    hasCuda: cuda,
    installInterrupted: !version && existsSync(installMarkerPath()),
  };
}

// ---------------------------------------------------------------------------
// 一键安装
// ---------------------------------------------------------------------------

/** 「下载引擎」进行中的标记文件；重启后残留且引擎未装好 → 提示安装中断。 */
function installMarkerPath(): string {
  return path.join(getEngineDir(), ".installing");
}

let engineInstallInFlight: Promise<{ ok: boolean; error?: string; version?: string }> | null = null;

export function downloadVllmEngine(): Promise<{
  ok: boolean;
  error?: string;
  version?: string;
}> {
  // 防重入：双击/并发调用复用同一次安装。
  if (engineInstallInFlight) return engineInstallInFlight;
  engineInstallInFlight = (async () => {
    try {
      if (existsSync(installMarkerPath())) {
        emitLog("检测到上次安装中断，自动清理残留虚拟环境后重装…");
        cleanVenv();
      }
      mkdirSync(getEngineDir(), { recursive: true });
      writeFileSync(installMarkerPath(), String(Date.now()));
    } catch {
      // 标记写失败不影响安装
    }
    try {
      return await doDownloadVllmEngine();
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
      rmSync(path.join(getEngineDir(), entry), { recursive: true, force: true });
    }
  } catch {
    // ignore
  }
}

/** 清理引擎（删除虚拟环境），装坏后可重置重装。 */
export async function cleanupVllmEngine(): Promise<{ ok: boolean; error?: string }> {
  if (engineInstallInFlight) {
    return { ok: false, error: "引擎正在安装中，请等安装结束后再清理" };
  }
  cleanVenv();
  try {
    rmSync(installMarkerPath(), { force: true });
  } catch {}
  emitLog("已清理 vLLM 引擎残留，可重新点「安装」安装");
  return { ok: true };
}

async function doDownloadVllmEngine(): Promise<{
  ok: boolean;
  error?: string;
  version?: string;
}> {
  const python = await findPython();
  if (!python) {
    return {
      ok: false,
      error: "未找到 python3，请先安装 Python 3.10–3.12",
    };
  }

  // CUDA 检测警告（不阻止安装 —— 用户可能在 WSL / 远程机器上使用）
  const cuda = await hasCuda();
  if (!cuda) {
    emitLog("⚠ 未检测到 NVIDIA CUDA（nvidia-smi / nvcc）。vLLM 需要 CUDA 才能运行推理；");
    emitLog("  如果你在 WSL 或远程 Linux 机器上安装，请确认那边有 CUDA 环境。");
    emitLog("  安装将继续，但启动服务时可能失败。");
  }

  const engineDir = getEngineDir();
  const enginePython = getVenvPython();
  const pyMinor = await getPythonVersion(python);

  // venv 已存在但 Python 版本与目标不一致 → 删掉重建。
  if (existsSync(enginePython)) {
    const envMinor = await getPythonVersion(enginePython);
    if (envMinor !== null && pyMinor !== null && envMinor !== pyMinor) {
      emitLog(`venv Python ${envMinor} 与目标 ${pyMinor} 不一致，重建虚拟环境…`);
      try {
        rmSync(engineDir, { recursive: true, force: true });
      } catch (e) {
        return { ok: false, error: `重建虚拟环境失败：${e instanceof Error ? e.message : e}` };
      }
    }
  }

  const uv = Bun.which("uv", { PATH: getSearchPath() });

  // ---- 创建 venv ----
  if (!existsSync(enginePython)) {
    if (uv) {
      emitLog(`$ uv venv --clear --python ${python} ${engineDir}`);
      const venv = spawnSync([uv, "venv", "--clear", "--python", python, engineDir], {
        stdout: "pipe",
        stderr: "pipe",
      });
      if (venv.exitCode !== 0) {
        return {
          ok: false,
          error: venv.stderr.toString().slice(0, 500) || "创建虚拟环境失败",
        };
      }
    } else {
      emitLog(`$ ${python} -m venv --clear ${engineDir}`);
      const venv = spawnSync([python, "-m", "venv", "--clear", engineDir], {
        stdout: "pipe",
        stderr: "pipe",
      });
      if (venv.exitCode !== 0) {
        return {
          ok: false,
          error: venv.stderr.toString().slice(0, 500) || "创建虚拟环境失败",
        };
      }
    }
    try {
      writeFileSync(installMarkerPath(), String(Date.now()));
    } catch {}
  }

  // ---- 安装 vllm（默认源失败自动换清华镜像重试） ----
  const mirror = "https://pypi.tuna.tsinghua.edu.cn/simple";
  const runInstall = async (indexArgs: string[]): Promise<number> => {
    const cmd = uv
      ? [uv, "pip", "install", "--python", enginePython, "--upgrade", "vllm", ...indexArgs]
      : [venvBinary("pip"), "install", "--upgrade", "vllm", ...indexArgs];
    emitLog(`$ ${cmd.join(" ")}`);
    const proc = spawn(cmd, { stdout: "pipe", stderr: "pipe" });
    await Promise.all([streamLines(proc.stdout), streamLines(proc.stderr, true)]);
    return await proc.exited;
  };

  let code = await runInstall([]);
  if (code !== 0) {
    emitLog(`默认 PyPI 源安装失败（退出码 ${code}），改用清华镜像重试…`);
    code = await runInstall(["-i", mirror]);
  }
  if (code !== 0) {
    emitLog("vllm 安装失败");
    logEvent({
      source: "vllm-install",
      event: "install-failed",
      level: "error",
      message: `vllm install failed (exit ${code})`,
    });
    return {
      ok: false,
      error: `vllm 安装失败（退出码 ${code}）。可能是网络问题或 CUDA 依赖缺失，请检查代理/网络后重试，详见安装日志。`,
    };
  }

  const version = await getVllmVersion();
  emitLog(version ? `安装成功：vllm ${version}` : "安装成功");
  logEvent({
    source: "vllm-install",
    event: "install-ok",
    level: "info",
    message: `vllm installed${version ? ` (${version})` : ""}`,
  });
  return { ok: true, version: version ?? undefined };
}
