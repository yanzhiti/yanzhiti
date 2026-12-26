import { existsSync, mkdirSync, readdirSync, rmSync, writeFileSync } from "fs";
import path from "path";

import { getDataDir } from "./paths";
import { logEvent } from "./app-log";
import { spawn, spawnSync } from "./proc";

/**
 * SGLang 引擎一键安装 —— 将 `sglang[all]` 装入独立 venv（`userData/engines/sglang`），
 * 安装日志实时推送到前端。与 vllm-install.ts / ppocr.ts 的安装模式同构。
 *
 * SGLang 主要面向 NVIDIA GPU（CUDA）；无 CUDA 时仍允许安装（CPU 后端可用于
 * 小模型调试），但会在日志中给出明确警告。
 */

// ---------------------------------------------------------------------------
// 引擎目录 / venv 路径
// ---------------------------------------------------------------------------

export function getEngineDir(): string {
  return getDataDir("engines", "sglang");
}

export function getVenvBinDir(): string {
  return path.join(getEngineDir(), process.platform === "win32" ? "Scripts" : "bin");
}

export function venvBinary(name: string): string {
  const exe = process.platform === "win32" && !name.endsWith(".exe") ? `${name}.exe` : name;
  return path.join(getVenvBinDir(), exe);
}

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
 * 找系统 Python。SGLang 官方支持 3.9–3.12，优先 3.12 / 3.11 / 3.10，
 * 3.13 兜底。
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

export async function hasCuda(): Promise<boolean> {
  const nvidiaSmi = Bun.which("nvidia-smi", { PATH: getSearchPath() });
  if (nvidiaSmi) return true;
  const nvcc = Bun.which("nvcc", { PATH: getSearchPath() });
  if (nvcc) return true;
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

export function onSglangInstallLog(cb: LogCallback): () => void {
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
  } catch {
    // 流中断忽略
  }
}

// ---------------------------------------------------------------------------
// 版本检测
// ---------------------------------------------------------------------------

async function getSglangVersion(): Promise<string | null> {
  const py = getVenvPython();
  if (!existsSync(py)) return null;
  try {
    // venv 内 import 元数据可能较慢，但仍需超时兜底，否则损坏的 venv 会卡住事件循环。
    const proc = spawnSync(
      [py, "-c", "import importlib.metadata as m; print(m.version('sglang'))"],
      { stdout: "pipe", stderr: "pipe", timeout: 10_000 },
    );
    const out = proc.stdout.toString().trim();
    return out || null;
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------------------
// 安装状态
// ---------------------------------------------------------------------------

export type SglangInstallStatus = {
  pythonFound: boolean;
  pythonPath: string | null;
  engineInstalled: boolean;
  version: string | null;
  hasCuda: boolean;
  installInterrupted: boolean;
};

export async function getSglangInstallStatus(): Promise<SglangInstallStatus> {
  const pythonPath = await findPython();
  const version = await getSglangVersion();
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

function installMarkerPath(): string {
  return path.join(getEngineDir(), ".installing");
}

let engineInstallInFlight: Promise<{ ok: boolean; error?: string; version?: string }> | null = null;

export function downloadSglangEngine(): Promise<{
  ok: boolean;
  error?: string;
  version?: string;
}> {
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
      return await doDownloadSglangEngine();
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

export async function cleanupSglangEngine(): Promise<{ ok: boolean; error?: string }> {
  if (engineInstallInFlight) {
    return { ok: false, error: "引擎正在安装中，请等安装结束后再清理" };
  }
  cleanVenv();
  try {
    rmSync(installMarkerPath(), { force: true });
  } catch {}
  emitLog("已清理 SGLang 引擎残留，可重新点「安装」安装");
  return { ok: true };
}

async function doDownloadSglangEngine(): Promise<{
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

  const cuda = await hasCuda();
  if (!cuda) {
    emitLog("⚠ 未检测到 NVIDIA CUDA（nvidia-smi / nvcc）。SGLang 推荐 CUDA 环境以获得最佳性能；");
    emitLog("  无 CUDA 时可使用 CPU 后端（仅适合小模型调试）。");
    emitLog("  安装将继续。");
  }

  const engineDir = getEngineDir();
  const enginePython = getVenvPython();
  const pyMinor = await getPythonVersion(python);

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

  // ---- 安装 sglang[all]（默认源失败自动换清华镜像重试） ----
  const mirror = "https://pypi.tuna.tsinghua.edu.cn/simple";
  const runInstall = async (indexArgs: string[]): Promise<number> => {
    const cmd = uv
      ? [uv, "pip", "install", "--python", enginePython, "--upgrade", "sglang[all]", ...indexArgs]
      : [venvBinary("pip"), "install", "--upgrade", "sglang[all]", ...indexArgs];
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
    emitLog("sglang 安装失败");
    logEvent({
      source: "sglang-install",
      event: "install-failed",
      level: "error",
      message: `sglang install failed (exit ${code})`,
    });
    return {
      ok: false,
      error: `sglang 安装失败（退出码 ${code}）。可能是网络问题或 CUDA 依赖缺失，请检查代理/网络后重试，详见安装日志。`,
    };
  }

  const version = await getSglangVersion();
  emitLog(version ? `安装成功：sglang ${version}` : "安装成功");
  logEvent({
    source: "sglang-install",
    event: "install-ok",
    level: "info",
    message: `sglang installed${version ? ` (${version})` : ""}`,
  });
  return { ok: true, version: version ?? undefined };
}
