import type { Subprocess } from "bun";
import { existsSync } from "fs";
import { basename } from "path";
import { getSetting, getServerPort, ENGINE_EXTRA_ARGS_KEYS } from "../db/settings";
import { modelNameForPath } from "../model-scan";
import { slugModelFileName } from "../model-store";
import { markServerStarted } from "../stats";
import { getVenvPython as getVllmVenvPython } from "../vllm-install";
import { asQuietProbe } from "../proxy";
import { logEvent } from "../app-log";
import { detectPython, detectUv } from "../python-detect";
import { clampCtxToModel } from "../model-context-limit";
import { classifyStartupError } from "./errors";
import {
  MAX_LOG_CHARS,
  killProcessTree,
  pumpServerOutput,
  spawnServerProcess,
  waitExit,
} from "./proc";
import type {
  BinaryCheckResult,
  LogListener,
  Runtime,
  RuntimeOverrides,
  ServerStatus,
  StartResult,
  StatusListener,
} from "./types";
import { spawn } from "../proc";

const DOWNLOAD_PATTERN = /downloading|fetching|(\d+(\.\d+)?)\s*%|progress/i;

export class VllmRuntime implements Runtime {
  readonly id = "vllm";
  readonly label = "vLLM";

  constructor(private readonly overrides: RuntimeOverrides = {}) {}

  private serverProcess: Subprocess | null = null;
  private serverStatus: ServerStatus = "stopped";
  private serverLogs = "";
  private lastError = "";
  private lastDownloadActivityAt = 0;

  private logListeners = new Set<LogListener>();
  private statusListeners = new Set<StatusListener>();

  private setStatus(status: ServerStatus) {
    this.serverStatus = status;
    for (const cb of this.statusListeners) cb(status);
  }

  private appendLog(text: string) {
    this.serverLogs += text;
    if (this.serverLogs.length > MAX_LOG_CHARS) {
      this.serverLogs = this.serverLogs.slice(-MAX_LOG_CHARS);
    }
    if (DOWNLOAD_PATTERN.test(text)) {
      this.lastDownloadActivityAt = Date.now();
      if (this.serverStatus === "starting") this.setStatus("downloading");
    }
    for (const cb of this.logListeners) cb(text);
  }

  onLog(cb: LogListener): () => void {
    this.logListeners.add(cb);
    return () => this.logListeners.delete(cb);
  }

  onStatusChange(cb: StatusListener): () => void {
    this.statusListeners.add(cb);
    return () => this.statusListeners.delete(cb);
  }

  getStatus(): ServerStatus {
    return this.serverStatus;
  }

  getPid(): number | undefined {
    return this.serverProcess?.pid;
  }

  getLogs(): string {
    return this.serverLogs;
  }

  getLastError(): string {
    return this.lastError;
  }

  clearLogs() {
    this.serverLogs = "";
  }

  async checkBinary(): Promise<BinaryCheckResult> {
    // 1. Check venv python at engines/vllm (installed via downloadVllmEngine)
    const venvPython = getVllmVenvPython();
    if (existsSync(venvPython)) {
      try {
        const proc = spawn([venvPython, "-c", "import vllm; print(vllm.__version__)"], {
          stdout: "pipe",
          stderr: "pipe",
        });
        const exited = await waitExit(proc, 10000);
        if (exited && proc.exitCode === 0) {
          const version =
            (await new Response(proc.stdout).text().catch(() => "")).trim() || undefined;
          return { found: true, path: venvPython, version };
        }
        if (!exited)
          try {
            proc.kill();
          } catch {}
      } catch {
        // venv exists but import failed — fall through to system checks
      }
    }

    // 2. Check for vllm CLI in PATH
    const vllmPath = Bun.which("vllm");
    if (vllmPath) return { found: true, path: vllmPath };

    // 3. Check for python -m vllm
    const pythonPath = Bun.which("python3") ?? Bun.which("python");
    if (pythonPath) {
      try {
        const proc = spawn([pythonPath, "-c", "import vllm; print(vllm.__version__)"], {
          stdout: "pipe",
          stderr: "pipe",
        });
        const exited = await waitExit(proc, 10000);
        if (exited && proc.exitCode === 0) {
          const version =
            (await new Response(proc.stdout).text().catch(() => "")).trim() || undefined;
          return { found: true, path: pythonPath, version };
        }
        if (!exited)
          try {
            proc.kill();
          } catch {}
      } catch {
        // not available
      }
    }

    return { found: false, ...(await this.detectPythonEnv()) };
  }

  /** 检测 Python 环境（LIE-01）：引擎未安装时也返回 Python 版本 + uv 可用性。 */
  private async detectPythonEnv(): Promise<{
    pythonVersion?: string;
    pythonPath?: string;
    uvAvailable?: boolean;
  }> {
    // vLLM 要求 Python ≥ 3.10（EOL < 3.9），无上限硬约束但 3.13+ 可能有兼容问题
    const py = await detectPython({ minMinor: 10 });
    const uv = detectUv();
    return {
      pythonVersion: py?.version,
      pythonPath: py?.path,
      uvAvailable: !!uv,
    };
  }

  private resolveModel(): { model: string; servedName?: string } {
    // 显式覆盖（已启动模型注册表）优先：同引擎多实例时不能读「当前活动模型」。
    if (this.overrides.model) {
      const target = this.overrides.model;
      const fallbackName = existsSync(target)
        ? slugModelFileName(modelNameForPath(target))
        : undefined;
      return { model: target, servedName: this.overrides.servedName ?? fallbackName };
    }

    const localPath = getSetting("LOCAL_MODEL_PATH");
    if (localPath) {
      const localName = getSetting("LOCAL_MODEL_NAME");
      const servedName = localName
        ? localName.toLowerCase().replace(/[^a-z0-9_.-]/g, "-")
        : undefined;
      return { model: localPath, servedName };
    }

    const chatModel = getSetting("CHAT_MODEL");
    if (chatModel) return { model: chatModel };

    const profileId = getSetting("VLLM_MODEL_PROFILE");
    if (profileId && profileId !== "none") {
      // For vLLM, we use the HF model ID directly (not GGUF)
      const customHf = getSetting("CUSTOM_HF_MODEL");
      if (customHf) return { model: customHf.split(":")[0] ?? customHf };
    }

    const customHf = getSetting("CUSTOM_HF_MODEL");
    if (customHf) return { model: customHf.split(":")[0] ?? customHf };

    return { model: "" };
  }

  buildCommandLine(modelOverride?: string): string {
    let model: string;
    let servedName: string | undefined;
    if (modelOverride) {
      model = modelOverride;
      if (existsSync(modelOverride)) {
        servedName = slugModelFileName(modelNameForPath(modelOverride));
      }
    } else {
      const resolved = this.resolveModel();
      model = resolved.model;
      servedName = resolved.servedName;
    }

    const args = this.buildArgs(model, servedName);
    // 优先使用 venv python（一键安装的引擎），然后 vllm CLI，最后系统 python
    // vllm CLI 用 `vllm serve <model>`（位置参数），但 python 模块入口
    // `vllm.entrypoints.openai.api_server` 用 `--model <model>`（flag）——
    // args[0] 是 "serve"，args[1] 是 model；slice(1) 去掉 "serve" 后需要
    // 给 model 加 --model flag，否则 api_server 收不到模型名。
    const venvPython = getVllmVenvPython();
    if (existsSync(venvPython)) {
      return [
        venvPython,
        "-m",
        "vllm.entrypoints.openai.api_server",
        "--model",
        ...args.slice(1),
      ].join(" ");
    }
    const vllmPath = Bun.which("vllm");
    if (vllmPath) return [vllmPath, ...args].join(" ");
    const python = Bun.which("python3") ?? Bun.which("python");
    if (python)
      return [python, "-m", "vllm.entrypoints.openai.api_server", "--model", ...args.slice(1)].join(
        " ",
      );
    return ["vllm", ...args].join(" ");
  }

  private buildArgs(model: string, servedName?: string): string[] {
    const port = this.overrides.port ?? getServerPort(this.id);
    const host = getSetting("SERVER_HOST") || "127.0.0.1";
    // max-model-len 按 config.json 的原生上限（max_position_embeddings 等）钳制
    //（探测失败不动原值）。
    const maxModelLen = clampCtxToModel(
      Number(getSetting("VLLM_MAX_MODEL_LEN")) || 32768,
      existsSync(model) ? model : null,
      "VLLM_MAX_MODEL_LEN",
    );
    const tensorParallel = getSetting("VLLM_TENSOR_PARALLEL_SIZE") || "1";
    const gpuMemUtil = getSetting("VLLM_GPU_MEMORY_UTILIZATION") || "0.9";
    const enforceEager = getSetting("VLLM_ENFORCE_EAGER") === "1";
    const dtype = getSetting("VLLM_DTYPE") || "auto";
    const swapSpace = getSetting("VLLM_SWAP_SPACE") || "0";

    const args: string[] = [
      "serve",
      model,
      "--host",
      host,
      "--port",
      port,
      "--max-model-len",
      maxModelLen,
      "--tensor-parallel-size",
      tensorParallel,
      "--gpu-memory-utilization",
      gpuMemUtil,
      "--dtype",
      dtype,
    ];

    if (servedName) args.push("--served-model-name", servedName);
    if (enforceEager) args.push("--enforce-eager");
    if (Number(swapSpace) > 0) args.push("--swap-space", swapSpace);

    const extra = getSetting(ENGINE_EXTRA_ARGS_KEYS[this.id]);
    if (extra.trim()) args.push(...extra.trim().split(/\s+/));

    return args;
  }

  async start(): Promise<StartResult> {
    if (
      this.serverStatus === "running" ||
      this.serverStatus === "starting" ||
      this.serverStatus === "downloading"
    ) {
      return { ok: false, error: "Server already running" };
    }

    const { model, servedName } = this.resolveModel();
    if (!model) {
      return { ok: false, error: "No model configured" };
    }

    const binary = await this.checkBinary();
    if (!binary.found) {
      return {
        ok: false,
        error: "vLLM not found. Use Settings → Engines to install, or run: pip install vllm",
      };
    }

    const args = this.buildArgs(model, servedName);
    this.lastError = "";
    this.setStatus("starting");

    // 判断「拿到的是 vllm CLI 还是 python 解释器」时不能只看 endsWith("python")：
    // Windows 上解释器叫 python.exe（winget / python.org 安装都是），判断会落空，
    // 于是把 args[0] 的 "serve" 当成脚本名交给解释器执行 —— 表现为
    // `python.exe serve <模型>` → can't open file '…/bin/serve'，vLLM 永远起不来。
    const binaryName = binary.path ? basename(binary.path).replace(/\.(exe|cmd|bat)$/i, "") : "";
    const isPython = /^python3?(\.\d+)?$/.test(binaryName);
    // python 模块入口用 --model flag，vllm CLI 用位置参数（args[0]="serve"）
    const cmd = isPython
      ? [binary.path!, "-m", "vllm.entrypoints.openai.api_server", "--model", ...args.slice(1)]
      : [binary.path!, ...args];

    this.appendLog(`$ ${cmd.join(" ")}\n`);

    try {
      this.serverProcess = spawnServerProcess(cmd);
      pumpServerOutput(this.serverProcess, this.appendLog.bind(this));

      this.serverProcess.exited
        .then((code) => {
          this.serverProcess = null;
          if (code === 0 || this.getStatus() === "stopped") {
            this.appendLog(`\n[server exited with code ${code}]\n`);
            this.setStatus("stopped");
          } else {
            const classified = classifyStartupError(
              this.serverLogs,
              `Process exited with code ${code ?? 1}`,
            );
            logEvent({
              level: "error",
              source: "server",
              event: `vllm.startup.${classified.category}`,
              message: classified.message,
              detail: { raw: classified.raw, exitCode: code },
            });
            this.lastError = classified.message;
            this.appendLog(`\n[server exited with code ${code}]\n`);
            this.setStatus("error");
          }
        })
        .catch(() => {
          this.serverProcess = null;
          this.setStatus("error");
        });

      const port = this.overrides.port ?? getServerPort(this.id);
      const healthUrl = `http://localhost:${port}/health`;
      const maxIdleAttempts = 180; // vLLM may take longer to load
      let idleCount = 0;
      this.lastDownloadActivityAt = 0;

      while (true) {
        await Bun.sleep(1000);
        const status = this.getStatus();
        if (status !== "starting" && status !== "downloading") break;
        try {
          // asQuietProbe：就绪轮询在服务绑定端口前必然拒连（见 llama.ts 同位注释）。
          const res = await fetch(
            healthUrl,
            asQuietProbe({ signal: AbortSignal.timeout(2000) }),
          );
          if (res.ok) {
            this.setStatus("running");
            this.appendLog("\n[server is ready]\n");
            markServerStarted();
            return { ok: true };
          }
        } catch {
          // not ready yet
        }

        const downloadActive = Date.now() - this.lastDownloadActivityAt < 5000;
        if (downloadActive) {
          idleCount = 0;
        } else {
          idleCount += 1;
          if (idleCount >= maxIdleAttempts) break;
        }
      }

      const status = this.getStatus();
      if (status === "starting" || status === "downloading") {
        const classified = classifyStartupError(
          this.serverLogs,
          "Server failed to become ready within timeout",
        );
        logEvent({
          level: "error",
          source: "server",
          event: `vllm.startup.${classified.category}`,
          message: classified.message,
          detail: { raw: classified.raw },
        });
        this.lastError = classified.message;
        // 超时兜底：不留继续占内存/显存的孤儿进程（防卡死防护的一部分）。
        if (this.serverProcess) {
          try {
            killProcessTree(this.serverProcess, "SIGKILL");
          } catch {
            // already dead
          }
          this.serverProcess = null;
        }
        this.setStatus("error");
        return { ok: false, error: this.lastError };
      }

      if (this.getStatus() === "running") return { ok: true };
      {
        const c = classifyStartupError(this.serverLogs, this.lastError);
        logEvent({
          level: "error",
          source: "server",
          event: `vllm.startup.${c.category}`,
          message: c.message,
          detail: { raw: c.raw },
        });
        return { ok: false, error: c.message };
      }
    } catch (e) {
      this.lastError = String(e);
      this.setStatus("error");
      return { ok: false, error: this.lastError };
    }
  }

  async stop(): Promise<void> {
    if (!this.serverProcess) {
      this.setStatus("stopped");
      return;
    }

    const proc = this.serverProcess;
    this.setStatus("stopped");
    this.appendLog("\n[stopping server...]\n");

    killProcessTree(proc, "SIGTERM");

    const exited = await Promise.race([
      proc.exited.then(() => true).catch(() => true),
      Bun.sleep(5000).then(() => false),
    ]);

    if (!exited) {
      killProcessTree(proc, "SIGKILL");
      await proc.exited.catch(() => {});
    }

    this.serverProcess = null;
  }

  async restart(): Promise<StartResult> {
    await this.stop();
    return this.start();
  }

  forceKill() {
    if (this.serverProcess) {
      try {
        killProcessTree(this.serverProcess, "SIGKILL");
      } catch {
        // already dead
      }
      this.serverProcess = null;
    }
  }
}
