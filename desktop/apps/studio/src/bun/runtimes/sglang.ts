import type { Subprocess } from "bun";
import { existsSync } from "fs";
import { getSetting, getServerPort, ENGINE_EXTRA_ARGS_KEYS } from "../db/settings";
import { markServerStarted } from "../stats";
import { getVenvPython as getSglangVenvPython } from "../sglang-install";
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

export class SglangRuntime implements Runtime {
  readonly id = "sglang";
  readonly label = "SGLang";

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
    // 1. Check venv python at engines/sglang (installed via downloadSglangEngine)
    const venvPython = getSglangVenvPython();
    if (existsSync(venvPython)) {
      try {
        const proc = spawn([venvPython, "-c", "import sglang; print(sglang.__version__)"], {
          stdout: "pipe",
          stderr: "pipe",
        });
        const exited = await waitExit(proc, 5000);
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

    // 2. Check for python3 with sglang installed in PATH
    const pythonPath = Bun.which("python3") ?? Bun.which("python");
    if (pythonPath) {
      try {
        const proc = spawn([pythonPath, "-c", "import sglang; print(sglang.__version__)"], {
          stdout: "pipe",
          stderr: "pipe",
        });
        const exited = await waitExit(proc, 5000);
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

    // LIE-01: 引擎未安装时也检测 Python 环境
    const py = await detectPython({ minMinor: 10 });
    const uv = detectUv();
    return {
      found: false,
      pythonVersion: py?.version,
      pythonPath: py?.path,
      uvAvailable: !!uv,
    };
  }

  private resolveModel(): { model: string; servedName?: string } {
    // 显式覆盖（已启动模型注册表）优先：同引擎多实例时不能读「当前活动模型」。
    if (this.overrides.model) {
      return { model: this.overrides.model, servedName: this.overrides.servedName };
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
      const customHf = getSetting("CUSTOM_HF_MODEL");
      if (customHf) return { model: customHf.split(":")[0] ?? customHf };
    }

    const customHf = getSetting("CUSTOM_HF_MODEL");
    if (customHf) return { model: customHf.split(":")[0] ?? customHf };

    return { model: "" };
  }

  private buildArgs(model: string, servedName?: string): string[] {
    const port = this.overrides.port ?? getServerPort(this.id);
    const host = getSetting("SERVER_HOST") || "127.0.0.1";
    // 上下文长度按模型 config.json 的原生上限钳制（探测失败不动原值）。
    const contextLength = clampCtxToModel(
      Number(getSetting("SGLANG_CONTEXT_LENGTH")) || 32768,
      existsSync(model) ? model : null,
      "SGLANG_CONTEXT_LENGTH",
    );
    const tpSize = getSetting("SGLANG_TP_SIZE") || "1";
    const memFraction = getSetting("SGLANG_MEM_FRACTION_STATIC") || "0.88";
    const chunkedPrefill = getSetting("SGLANG_CHUNKED_PREFILL_SIZE") || "";

    const args: string[] = [
      "-m",
      "sglang.launch_server",
      "--model-path",
      model,
      "--host",
      host,
      "--port",
      port,
      "--context-length",
      contextLength,
      "--tp",
      tpSize,
      "--mem-fraction-static",
      memFraction,
    ];

    if (servedName) args.push("--served-model-name", servedName);

    if (chunkedPrefill && chunkedPrefill !== "0") {
      args.push("--chunked-prefill-size", chunkedPrefill);
    }

    const extra = getSetting(ENGINE_EXTRA_ARGS_KEYS[this.id]);
    if (extra.trim()) args.push(...extra.trim().split(/\s+/));

    return args;
  }

  buildCommandLine(modelOverride?: string): string {
    let model: string;
    let servedName: string | undefined;
    if (modelOverride) {
      model = modelOverride;
    } else {
      const resolved = this.resolveModel();
      model = resolved.model;
      servedName = resolved.servedName;
    }
    // 优先使用 venv python（一键安装的引擎），然后系统 python
    const venvPython = getSglangVenvPython();
    if (existsSync(venvPython)) return [venvPython, ...this.buildArgs(model, servedName)].join(" ");
    const python = Bun.which("python3") ?? Bun.which("python") ?? "python3";
    return [python, ...this.buildArgs(model, servedName)].join(" ");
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
        error:
          "SGLang not found. Use Settings → Engines to install, or run: pip install 'sglang[all]'",
      };
    }

    const args = this.buildArgs(model, servedName);
    this.lastError = "";
    this.setStatus("starting");

    const cmd = [binary.path!, ...args];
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
              event: `sglang.startup.${classified.category}`,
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
      const maxIdleAttempts = 180;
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
          event: `sglang.startup.${classified.category}`,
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
          event: `sglang.startup.${c.category}`,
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
