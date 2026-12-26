/**
 * 人声/伴奏分离引擎（demucs）——给 separate_audio 工具用。
 *
 * 为什么单独一个模块：demucs 需要 torch + 模型权重（~200MB 依赖 + ~80MB 权重），
 * 是 Python 侧能力。按应用既有模式（rembg / ppocr / jev），用专用 venv
 * （userData/engines/demucs）+ 一次性 worker（demucs-worker.py，JSON-lines stdio）。
 *
 * 生命周期（显式，不隐式联网）：
 * - status：探测 Python / venv / demucs / 模型权重是否就绪；
 * - install：建 venv，先装 CPU 版 torch（避免 Linux 拉 2GB CUDA 包），再装 demucs；
 * - separate：调用 worker 分离，输出各轨 wav。
 *
 * 模型权重经 TORCH_HOME 指到 userData/engines/demucs/models，首次分离时
 * demucs 自动下载 htdemucs（~80MB），之后离线可用。
 */
import { existsSync, mkdirSync, readdirSync } from "fs";
import path from "path";

import { logEvent } from "./app-log";
import { getDataDir } from "./paths";
import { detectPython, detectUv } from "./python-detect";
import { spawn, spawnSync } from "./proc";

const ENGINE = "demucs";
/** PyTorch CPU 轮子源：Linux 上 PyPI 的 torch 默认捆 CUDA（~2GB），CPU 源只有 ~200MB。 */
const TORCH_CPU_INDEX = "https://download.pytorch.org/whl/cpu";
/** 默认源失败时的兜底镜像（与 ppocr 安装同策略）。 */
const PYPI_MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple";

/** CPU 分离实测约为音频时长的 9-19 倍（2025 真机：20s 音频 2 轨 ~377s / 4 轨 ~176s，
 * 含模型加载）。90 分钟可覆盖约 6-9 分钟的长音频，模型首下 ~80MB 也在余量内。 */
const SEPARATE_TIMEOUT_MS = 90 * 60_000;

function engineDir(): string {
  return getDataDir("engines", ENGINE);
}
/** torch.hub 权重缓存根（TORCH_HOME）。 */
function modelHome(): string {
  return getDataDir("engines", ENGINE, "models");
}
function workerScript(): string {
  return path.join(import.meta.dir, "demucs-worker.py");
}

/**
 * venv 里的可执行文件：Windows 是 Scripts/，POSIX 是 bin/。
 * 与 agent-rembg 的 venvBin 一致 —— uv 建的是 Scripts/，硬编码 bin/ 会永远探测失败。
 */
export function demucsVenvBin(name: string): string {
  const sub = process.platform === "win32" ? "Scripts" : "bin";
  return path.join(engineDir(), sub, name);
}

function venvPython(): string {
  return demucsVenvBin(process.platform === "win32" ? "python.exe" : "python3");
}

/** 分离产物文件名（stems=2 → 人声/伴奏；stems=4 → htdemucs 四声部）。 */
export function stemOutputNames(stems: number): string[] {
  return stems === 4 ? ["vocals", "drums", "bass", "other"] : ["vocals", "accompaniment"];
}

/** 分离产物在媒体服务上的 ref（相对 images 基目录，与 ASR 的 audio/in 同构）。 */
export function stemRef(dirName: string, stem: string): string {
  return `audio/separate/${dirName}/${stem}.wav`;
}

/**
 * demucs + torch 是否真的装进了 venv（检查 site-packages 目录）。
 * 只看 venv python 是否存在会 fail-open：uv 建的 venv 不带 pip，装包失败时
 * venv 依然存在，status 会误报 installed=true，分离却在 worker 里才爆错。
 */
function demucsPackageInstalled(): boolean {
  const base = engineDir();
  try {
    const siteDirs: string[] = [];
    if (process.platform === "win32") {
      siteDirs.push(path.join(base, "Lib", "site-packages"));
    } else {
      const libDir = path.join(base, "lib");
      if (!existsSync(libDir)) return false;
      for (const d of readdirSync(libDir)) {
        if (d.startsWith("python3.")) siteDirs.push(path.join(libDir, d, "site-packages"));
      }
    }
    return siteDirs.some(
      (dir) => existsSync(path.join(dir, "demucs")) && existsSync(path.join(dir, "torch")),
    );
  } catch {
    return false;
  }
}

/** 模型权重是否已缓存（torch.hub 在 TORCH_HOME/hub/checkpoints 下落 *.th）。 */
function modelCached(): boolean {
  const ckptDir = path.join(modelHome(), "hub", "checkpoints");
  try {
    if (!existsSync(ckptDir)) return false;
    return readdirSync(ckptDir).some((f) => f.endsWith(".th"));
  } catch {
    return false;
  }
}

export type DemucsStatus = {
  pythonFound: boolean;
  pythonPath: string | null;
  installed: boolean;
  venvPath: string | null;
  modelCached: boolean;
  modelHome: string;
};

/** 探测环境（只读，不安装）。 */
export async function demucsStatus(): Promise<DemucsStatus> {
  // 3.13 与 rembg 同范围：torch 2.6+ 已出 cp313 轮子；若某依赖在 3.13 缺轮子，
  // 安装日志会给出具体包名，按需收紧。
  const py = await detectPython({ minMinor: 10, maxMinor: 13 });
  const venvPy = venvPython();
  const installed = existsSync(venvPy) && demucsPackageInstalled();
  return {
    pythonFound: !!py,
    pythonPath: py?.path ?? null,
    installed,
    venvPath: installed ? engineDir() : null,
    modelCached: modelCached(),
    modelHome: modelHome(),
  };
}

/** 在专用 venv 里安装 demucs（torch CPU 版 + demucs）。长操作，返回日志尾部。 */
export async function installDemucs(): Promise<{ ok: boolean; error?: string; log: string }> {
  const py = await detectPython({ minMinor: 10, maxMinor: 13 });
  if (!py) {
    return { ok: false, error: "未找到 Python 3.10–3.13，请先安装 Python 后重试。", log: "" };
  }
  const dir = engineDir();
  try {
    mkdirSync(dir, { recursive: true });
  } catch (e) {
    return { ok: false, error: `无法创建引擎目录：${e instanceof Error ? e.message : e}`, log: "" };
  }

  const uv = detectUv();
  const venvPy = venvPython();
  const log: string[] = [];
  const run = (cmd: string[]) => {
    log.push(`$ ${cmd.join(" ")}`);
    const p = spawnSync(cmd, { stdout: "pipe", stderr: "pipe" });
    const out = `${p.stdout?.toString() ?? ""}\n${p.stderr?.toString() ?? ""}`.trim();
    if (out) log.push(out.slice(-2000));
    return p.exitCode === 0;
  };

  try {
    if (!existsSync(venvPy)) {
      if (uv) {
        if (!run([uv, "venv", "--clear", "--python", py.path, dir])) {
          throw new Error("uv 创建 venv 失败");
        }
      } else if (!run([py.path, "-m", "venv", "--clear", dir])) {
        throw new Error("python -m venv 创建失败");
      }
    }
    // uv 建的 venv 默认不带 pip（python -m pip 会报 No module named pip），
    // 有 uv 就走 `uv pip install --python <venvPy>`，没有 uv 才回退 python -m pip。
    const pip = (args: string[]) =>
      uv ? [uv, "pip", "install", "--python", venvPy, ...args] : [venvPy, "-m", "pip", "install", ...args];

    // 1) torch：先试 CPU 源（小 ~10 倍），失败退 PyPI / 镜像。Windows/macOS 的
    //    PyPI torch 本来就是 CPU 版，只有 Linux 会拉 CUDA 大包 —— 多花流量但可用。
    if (
      !run(pip(["--index-url", TORCH_CPU_INDEX, "torch"])) &&
      !run(pip(["--index-url", PYPI_MIRROR, "torch"])) &&
      !run(pip(["torch"]))
    ) {
      throw new Error("安装 torch 失败（CPU 源 / 镜像 / PyPI 均失败，见日志）");
    }
    // 2) demucs 本体（PyPI → 镜像）。numpy/soundfile 是 demucs 的 wav 读写
    //    依赖但不在其 requirements 里，缺了 worker 一启动就 No module named numpy。
    if (
      !run(pip(["demucs", "numpy", "soundfile"])) &&
      !run(pip(["-i", PYPI_MIRROR, "demucs", "numpy", "soundfile"]))
    ) {
      throw new Error("安装 demucs 失败（见日志）");
    }
    logEvent({
      level: "info",
      source: "audio-separate",
      event: "demucs.installed",
      message: "demucs 人声分离引擎安装完成",
    });
    return { ok: true, log: log.join("\n") };
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    logEvent({
      level: "error",
      source: "audio-separate",
      event: "demucs.install_failed",
      message: msg,
    });
    return { ok: false, error: msg, log: log.join("\n") };
  }
}

export type SeparateResult = {
  ok: boolean;
  error?: string;
  /** 声部名 → wav 绝对路径。 */
  files?: Record<string, string>;
  seconds?: number;
};

/**
 * 分离一段 wav：一次性 spawn worker（同 rembg 的取舍 —— 单次分离以分钟计，
 * 常驻省下的 10-20s 加载不值得 1.5GB 常驻内存与僵尸风险）。
 * 输入必须是 wav（视频/其它格式的抽取由调用方用 ffmpeg 完成）。
 */
export async function runDemucsSeparation(
  input: string,
  outDir: string,
  stems: 2 | 4,
  model = "htdemucs",
): Promise<SeparateResult> {
  const st = await demucsStatus();
  if (!st.installed) {
    return {
      ok: false,
      error: "demucs 引擎未安装。请先用 separate_audio 的 install 动作安装引擎。",
    };
  }
  const script = workerScript();
  if (!existsSync(script)) {
    return { ok: false, error: `demucs-worker.py 不存在（打包 copy 漏登记）：${script}` };
  }
  try {
    mkdirSync(outDir, { recursive: true });
  } catch (e) {
    return { ok: false, error: `无法创建输出目录：${e instanceof Error ? e.message : e}` };
  }

  return await new Promise<SeparateResult>((resolve) => {
    const req = JSON.stringify({ op: "separate", input, stems, outDir, model }) + "\n";
    const proc = spawn([venvPython(), script], {
      stdout: "pipe",
      stderr: "pipe",
      stdin: "pipe",
      env: { ...process.env, TORCH_HOME: modelHome() },
    });
    const stdoutP = new Response(proc.stdout).text();
    const stderrP = new Response(proc.stderr).text();
    const timer = setTimeout(() => {
      try {
        proc.kill();
      } catch {
        /* already gone */
      }
      resolve({
        ok: false,
        error:
          "分离超时（>90min）：CPU 推理速度约为音频时长的 10-20 倍，音频过长或机器过慢都会超时。可改用更短的音频，或检查模型下载是否卡住。",
      });
    }, SEPARATE_TIMEOUT_MS);

    proc.stdin?.write(req);
    proc.stdin?.end();

    void Promise.all([proc.exited, stdoutP, stderrP]).then(([code, stdout, stderr]) => {
      clearTimeout(timer);
      const lines = stdout.split("\n").filter(Boolean);
      let done: { files?: Record<string, string>; seconds?: number } | null = null;
      let lastError = "";
      for (const line of lines) {
        try {
          const msg = JSON.parse(line);
          if (msg.type === "done") done = msg;
          if (msg.type === "error") lastError = msg.message ?? String(msg.message);
        } catch {
          /* 非 JSON 行忽略 */
        }
      }
      if (done?.files) {
        resolve({ ok: true, files: done.files, seconds: done.seconds });
        return;
      }
      if (code !== 0 && !lastError) {
        lastError = `worker 退出码 ${code}：${stderr.slice(-500) || "无错误输出"}`;
        logEvent({
          level: "error",
          source: "audio-separate",
          event: "demucs.worker_failed",
          message: lastError,
        });
      }
      resolve({ ok: false, error: lastError || "分离未返回结果" });
    });
  });
}
