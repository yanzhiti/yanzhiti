/**
 * 背景移除能力（rembg / u2net）——给 image_edit 的 remove_bg 动作用。
 *
 * 为什么单独一个模块：抠图需要 onnxruntime + u2net 模型，是 Python 侧能力，
 * 和 Sharp 做的.resize/crop 不是一路。按应用既有模式（ppocr/jev/diffusers），
 * 用专用 venv + 常驻 worker（rembg-worker.py，JSON-lines stdio）。
 *
 * 生命周期（显式，不隐式联网）：
 * - status：探测 Python / venv / rembg 是否就绪；
 * - install：在 userData/engines/rembg 建 venv 并 `pip install 'rembg[cpu]'`（用户主动触发）；
 * - remove：调用 worker 抠图，输出带透明通道的 PNG。
 *
 * 模型首次由 rembg 下载到 U2NET_HOME（指向 userData，离线可复用）。
 */
import { existsSync, mkdirSync, readdirSync } from "fs";
import path from "path";

import { logEvent } from "./app-log";
import { getDataDir } from "./paths";
import { detectPython, detectUv } from "./python-detect";
import { spawn, spawnSync } from "./proc";

const ENGINE = "rembg";

function engineDir(): string {
  return getDataDir("engines", ENGINE);
}
/**
 * venv 里的可执行文件：Windows 是 Scripts/python.exe，POSIX 是 bin/python3。
 * 与 jev-engine 的 venvBinary 一致 —— 之前硬编码 bin/ 导致 Windows 上
 * 装完 rembg 后 status 永远显示未安装（uv 建的是 Scripts/），抠图链路整个不通。
 */
function venvBin(name: string): string {
  const sub = process.platform === "win32" ? "Scripts" : "bin";
  return path.join(engineDir(), sub, name);
}
function workerScript(): string {
  return path.join(import.meta.dir, "rembg-worker.py");
}

export type RembgStatus = {
  pythonFound: boolean;
  pythonPath: string | null;
  installed: boolean;
  venvPath: string | null;
  modelHome: string;
};

/**
 * rembg 是否真的装进了 venv（检查 site-packages/rembg 目录）。
 * 只看 venv python 是否存在会 fail-open：uv 建的 venv 不带 pip，装包失败时
 * venv 依然存在，status 会误报 installed=true，抠图却在 worker 里才爆错。
 */
function rembgPackageInstalled(): boolean {
  const base = engineDir();
  try {
    if (process.platform === "win32") {
      return existsSync(path.join(base, "Lib", "site-packages", "rembg"));
    }
    const libDir = path.join(base, "lib");
    if (!existsSync(libDir)) return false;
    for (const d of readdirSync(libDir)) {
      if (d.startsWith("python3.") && existsSync(path.join(libDir, d, "site-packages", "rembg"))) {
        return true;
      }
    }
    return false;
  } catch {
    return false;
  }
}

/** 探测环境（只读，不安装）。 */
export async function rembgStatus(): Promise<RembgStatus> {
  const py = await detectPython({ minMinor: 10, maxMinor: 13 });
  const venvPy = venvBin(process.platform === "win32" ? "python.exe" : "python3");
  const installed = existsSync(venvPy) && rembgPackageInstalled();
  return {
    pythonFound: !!py,
    pythonPath: py?.path ?? null,
    installed,
    venvPath: installed ? engineDir() : null,
    modelHome: getDataDir("models", "rembg"),
  };
}

/** 在专用 venv 里安装 rembg[cpu]。长操作，返回日志尾部。 */
export async function installRembg(): Promise<{ ok: boolean; error?: string; log: string }> {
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
  const venvPy = venvBin(process.platform === "win32" ? "python.exe" : "python3");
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
    // 有 uv 就走 `uv pip install --python <venvPy>`，没有 uv 才回退 python -m pip
    //（python -m venv 建的 venv 是带 pip 的）。
    const pipOk = uv
      ? run([uv, "pip", "install", "--python", venvPy, "--upgrade", "rembg[cpu]"])
      : run([venvPy, "-m", "pip", "install", "--upgrade", "rembg[cpu]"]);
    if (!pipOk) {
      throw new Error("安装 rembg[cpu] 失败（见日志）");
    }
    logEvent({
      level: "info",
      source: "image",
      event: "rembg.installed",
      message: "rembg 引擎安装完成",
    });
    return { ok: true, log: log.join("\n") };
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    logEvent({ level: "error", source: "image", event: "rembg.install_failed", message: msg });
    return { ok: false, error: msg, log: log.join("\n") };
  }
}

export type RembgResult = { ok: boolean; error?: string; output?: string; seconds?: number };

/**
 * 抠一张图：一次性 spawn worker 处理（抠图通常一次几张，常驻池的收益有限，
 * 且一次性进程避免僵尸 worker 与端口/内存占用；如后续量大再改常驻）。
 */
export async function removeBackground(
  input: string,
  output: string,
  model = "u2net",
): Promise<RembgResult> {
  const st = await rembgStatus();
  if (!st.installed) {
    return {
      ok: false,
      error: "rembg 引擎未安装。请先调用 install 动作安装，或在「设置」里安装抠图引擎。",
    };
  }
  const script = workerScript();
  if (!existsSync(script)) {
    return { ok: false, error: `rembg-worker.py 不存在（打包 copy 漏登记）：${script}` };
  }
  const py = venvBin(process.platform === "win32" ? "python.exe" : "python3");
  const modelHome = st.modelHome;
  try {
    mkdirSync(modelHome, { recursive: true });
  } catch {
    // 模型目录建不了不致命，rembg 会退回默认位置
  }

  return await new Promise<RembgResult>((resolve) => {
    const req = JSON.stringify({ op: "remove", input, output, model }) + "\n";
    const proc = spawn([py, script], {
      stdout: "pipe",
      stderr: "pipe",
      stdin: "pipe",
      env: { ...process.env, U2NET_HOME: modelHome, HF_HUB_OFFLINE: "0" },
    });
    // 模型文件不存在 = 首次运行，worker 会先下载 ~176MB 的 u2net.onnx。
    // rembg(pooch) 的实际落盘位置是 U2NET_HOME/models/<model>/<model>.onnx（嵌套目录）。
    // 实测普通网络 ~120KB/s，176MB 需 ~25 分钟；固定 120s 短超时会让首次抠图必然失败。
    const modelFile = path.join(modelHome, "models", model, `${model}.onnx`);
    const firstRun = !existsSync(modelFile);
    const timeoutMs = firstRun ? 40 * 60_000 : 120_000;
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
        error: firstRun
          ? "抠图超时（>40min）：模型首次下载过慢或被网络阻断（约 176MB）。可检查网络后重试（支持断点续传），或手动下载 u2net.onnx 放入模型目录。"
          : "抠图超时（>120s），已终止。",
      });
    }, timeoutMs);

    proc.stdin?.write(req);
    proc.stdin?.end();

    void Promise.all([proc.exited, stdoutP, stderrP]).then(([code, stdout, stderr]) => {
      clearTimeout(timer);
      if (code !== 0 && !stdout.includes('"done"')) {
        logEvent({
          level: "error",
          source: "image",
          event: "rembg.worker_failed",
          message: `worker 退出码 ${code}`,
          detail: { stderr: stderr.slice(-1000) },
        });
        resolve({
          ok: false,
          error: `抠图失败（worker 退出码 ${code}）：${stderr.slice(-500) || "无错误输出"}`,
        });
        return;
      }
      const lines = stdout.split("\n").filter(Boolean);
      let done: { output?: string; seconds?: number } | null = null;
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
      if (done) {
        resolve({
          ok: true,
          output: (done as { output: string }).output,
          seconds: (done as { seconds: number }).seconds,
        });
      } else {
        resolve({
          ok: false,
          error: lastError || `抠图未返回结果：${stderr.slice(-300) || "无输出"}`,
        });
      }
    }).catch((e) => {
      // worker 启动/收集失败（spawn 抛错等）：兜底结算，避免 unhandledRejection 且调用方永久 pending。
      clearTimeout(timer);
      resolve({ ok: false, error: `抠图 worker 异常：${e instanceof Error ? e.message : String(e)}` });
    });
  });
}
