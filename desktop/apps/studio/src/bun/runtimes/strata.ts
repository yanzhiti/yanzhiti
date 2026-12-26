/**
 * Strata（q4_lite）Runtime —— Qwen4-35B-A3B 的高吞吐引擎。
 *
 * 与其它引擎的根本差异：Strata 不消费"单个 GGUF 路径 + 一串 flag"，而是消费
 * models/strata-engine/ 下预打包好的 pack + serve-config.json，并且 HTTP 层来自
 * 自带源码（serve-src/serve/server.py，Python），由它再 spawn strata.exe --serve。
 * 因此本 Runtime 启动的是 `python -m serve.server`，而不是 strata.exe 本身。
 *
 * 关键提速开关（本机 16GB 内存实测，见 models/strata-engine 的 SUCCESS.md）：
 *   STRATA_RESIDENT_HEADROOM_GIB=2 —— 默认 8GiB 安全余量对 16GB 机器太保守，
 *     调小后溢出专家能驻留内存而非每轮读盘（38 → 160~230 tok/s 的关键）。
 *   STRATA_ADAPT_FETCH=0 —— 关闭自适应取数，保证输出可复现。
 * 这些通过 spawnServerProcess 的 env 参数传给 serve 层，再由它透传给引擎。
 *
 * 模型选择：Strata 资产包固定服务 Qwen4-35B-A3B（UD-IQ3_XXS），模型路径由包自带，
 * 用户选哪个本地模型对启动命令行无影响 —— 这与 vLLM/SGLang 不同，属引擎设计使然。
 */

import { existsSync, readFileSync, writeFileSync } from "fs";
import path from "path";
import { getSetting, getServerPort, ENGINE_EXTRA_ARGS_KEYS } from "../db/settings";
import { getDataDir } from "../paths";
import { detectPython } from "../python-detect";
import { markServerStarted } from "../stats";
import { logEvent } from "../app-log";
import { classifyStartupError } from "./errors";
import {
  spawnServerProcess,
  pumpServerOutput,
  killProcessTree,
  MAX_LOG_CHARS,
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
import type { Subprocess } from "bun";

/**
 * 逐级向上查找含 `models/strata-engine/serve-config.json` 的目录。
 * 不硬编码层数：build 目录深度、channel（dev/stable）、YANZHITI_BUILD_FOLDER 都可能变。
 */
function findAssetDirUp(start: string): string | null {
  let dir = path.resolve(start);
  const seen = new Set<string>();
  for (;;) {
    if (seen.has(dir)) return null; // 防御性：不应成环，成环就放弃这一路
    seen.add(dir);
    const candidate = path.join(dir, "models", "strata-engine");
    if (existsSync(path.join(candidate, "serve-config.json"))) return candidate;
    const parent = path.dirname(dir);
    if (parent === dir) return null; // 已到文件系统根
    dir = parent;
  }
}

/**
 * 解析 Strata 资产包目录。
 *
 * 资产包（~16GB，模型权重内嵌）随仓库部署在 `<仓库根>/models/strata-engine/`，
 * 不进 bundle、不进 git。应用从 build 产物的 bin/ 启动时 cwd = bin/，旧代码写死
 * `cwd/models/strata-engine` 必然找不到 → 启动失败「缺少资产包」。按以下优先级探测，
 * 命中判据统一为 serve-config.json 存在：
 *   1. 环境变量 STRATA_ASSET_DIR（可选高级覆盖，绝对路径）
 *   2. 从 cwd 逐级向上（覆盖「从 bin/ 启动」这一现场）
 *   3. 从 import.meta.dir 逐级向上（覆盖「从任意 cwd 启动」）
 *   4. 均不命中 → 回退 cwd/models/strata-engine，保持原有清晰报错
 */
function getAssetDir(): string {
  const explicit = process.env.STRATA_ASSET_DIR?.trim();
  if (explicit && existsSync(path.join(explicit, "serve-config.json"))) {
    return path.resolve(explicit);
  }
  const fromCwd = findAssetDirUp(process.cwd());
  if (fromCwd) return fromCwd;
  if (import.meta.dir) {
    const fromModule = findAssetDirUp(import.meta.dir);
    if (fromModule) return fromModule;
  }
  return path.resolve(process.cwd(), "models", "strata-engine");
}

/**
 * 返回一个 serve config 路径，其 `--max-context` 已被前端设置的 STRATA_CTX_SIZE 覆盖。
 *
 * 资产包里的 serve-config.json 是只读语义的随仓库资产，不直接改它；这里读原始 config，
 * 把 args 数组里 `--max-context` 的值替换为设置值，写到 userData 下的运行时副本，
 * 再让 serve 用副本启动。这样前端档位切换 → 下一次启动即生效，且不污染资产包。
 * 未设置 / 档位非法时直接返回原始 config（沿用资产包默认值）。
 */
function resolveConfigPath(): string {
  const original = path.join(getAssetDir(), "serve-config.json");
  const ctxSize = (getSetting("STRATA_CTX_SIZE") || "").trim();
  // 只接受纯数字 token 数（前端档位都是 2 的幂），非法值不覆盖。
  if (!/^\d+$/.test(ctxSize) || !existsSync(original)) return original;

  let cfg: Record<string, unknown>;
  try {
    cfg = JSON.parse(readFileSync(original, "utf8"));
  } catch {
    return original;
  }
  const args = cfg.args;
  if (!Array.isArray(args)) return original;

  const next: unknown[] = [...args];
  let changed = false;
  for (let i = 0; i < next.length - 1; i++) {
    if (typeof next[i] === "string" && /^--(max-context|context)$/.test(next[i] as string)) {
      next[i + 1] = ctxSize;
      changed = true;
    }
  }
  if (!changed) return original;

  try {
    const runtimeCfg = { ...cfg, args: next };
    const target = getDataDir("strata-serve-config.json");
    writeFileSync(target, JSON.stringify(runtimeCfg, null, 2), "utf8");
    return target;
  } catch {
    // userData 不可写等异常：回退原始 config，不影响启动。
    return original;
  }
}

/** serve 层就绪判定：/health 返回 loaded=true。启动较慢（首次加载专家 arena 约 1 分钟）。 */
const READY_TIMEOUT_MS = 240_000;

export class StrataRuntime implements Runtime {
  readonly id = "strata";
  readonly label = "Strata";

  constructor(private readonly overrides: RuntimeOverrides = {}) {}

  private serverProcess: Subprocess | null = null;
  private serverStatus: ServerStatus = "stopped";
  private serverLogs = "";
  private lastError = "";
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

  /** 解析 Python 解释器：serve 层是纯 Python，需 numpy/regex/jinja2/yaml/psutil/requests/PIL。 */
  private async resolvePython(): Promise<string | null> {
    const explicit = getSetting("STRATA_PYTHON");
    if (explicit && existsSync(explicit)) return explicit;
    // 资产包自带的便携 Python（若随包提供）。
    const bundled = path.join(getAssetDir(), "python", process.platform === "win32" ? "python.exe" : "bin/python");
    if (existsSync(bundled)) return bundled;
    const found = await detectPython({ minMinor: 10 });
    return found?.path ?? null;
  }

  /** buildCommandLine 用的同步版本：显式设置 / bundled / PATH，不跑 async 探测。 */
  private resolvePythonSync(): string | null {
    const explicit = getSetting("STRATA_PYTHON");
    if (explicit && existsSync(explicit)) return explicit;
    const bundled = path.join(getAssetDir(), "python", process.platform === "win32" ? "python.exe" : "bin/python");
    if (existsSync(bundled)) return bundled;
    return Bun.which("python3") ?? Bun.which("python") ?? null;
  }

  async checkBinary(): Promise<BinaryCheckResult> {
    const assetDir = getAssetDir();
    const configPath = path.join(assetDir, "serve-config.json");
    if (!existsSync(configPath)) {
      return { found: false, version: `缺少资产包：${configPath}` };
    }
    const serveSrc = path.join(assetDir, "serve-src");
    if (!existsSync(path.join(serveSrc, "serve", "server.py"))) {
      return { found: false, version: "缺少 serve 层源码（serve-src/serve/server.py）" };
    }
    const exe = path.join(assetDir, "engine", process.platform === "win32" ? "strata.exe" : "strata");
    if (!existsSync(exe)) return { found: false, version: `缺少引擎：${exe}` };
    const py = await this.resolvePython();
    if (!py) {
      const env = await detectPython({ minMinor: 10 });
      return { found: false, ...env, version: "未找到 Python 3.10+（serve 层必需）" };
    }
    return { found: true, path: py, version: "strata q4_lite / engine 0.1.73" };
  }

  buildCommandLine(modelOverride?: string): string {
    const py = this.resolvePythonSync() ?? "python";
    const port = this.overrides.port ?? getServerPort(this.id);
    const host = getSetting("SERVER_HOST") || "127.0.0.1";
    const args = [
      py,
      "-m",
      "serve.server",
      "--engine",
      "strata",
      "--config",
      resolveConfigPath(),
      "--port",
      port,
      "--host",
      host,
      "--no-api-key",
    ];
    const extra = getSetting(ENGINE_EXTRA_ARGS_KEYS[this.id]);
    if (extra.trim()) args.push(...extra.trim().split(/\s+/));
    return `cd "${path.join(getAssetDir(), "serve-src")}" && ${args.join(" ")}`;
  }

  async start(): Promise<StartResult> {
    if (
      this.serverStatus === "running" ||
      this.serverStatus === "starting" ||
      this.serverStatus === "downloading"
    ) {
      return { ok: false, error: "Server already running" };
    }

    const bin = await this.checkBinary();
    if (!bin.found) {
      return { ok: false, error: bin.version || "Strata 资产包不完整" };
    }

    const py = bin.path!;
    const port = this.overrides.port ?? getServerPort(this.id);
    const host = getSetting("SERVER_HOST") || "127.0.0.1";
    const assetDir = getAssetDir();
    const configPath = resolveConfigPath();
    const serveSrc = path.join(assetDir, "serve-src");
    const args = [
      py,
      "-m",
      "serve.server",
      "--engine",
      "strata",
      "--config",
      configPath,
      "--port",
      port,
      "--host",
      host,
      "--no-api-key",
    ];
    const extra = getSetting(ENGINE_EXTRA_ARGS_KEYS[this.id]);
    if (extra.trim()) args.push(...extra.trim().split(/\s+/));

    // Strata 提速环境变量：16GB 内存机器必须调小 headroom，否则专家每轮读盘掉到 ~40 tok/s。
    const strataEnv: Record<string, string> = {
      STRATA_RESIDENT_HEADROOM_GIB: getSetting("STRATA_HEADROOM_GIB") || "2",
      STRATA_ADAPT_FETCH: "0",
      CUDA_DEVICE_ORDER: "PCI_BUS_ID",
      PYTHONIOENCODING: "utf-8",
      PYTHONPATH: serveSrc,
    };

    this.lastError = "";
    this.setStatus("starting");
    this.appendLog(`$ cd "${serveSrc}" && ${args.join(" ")}\n`);

    try {
      this.serverProcess = spawnServerProcess(args, strataEnv);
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
              event: `strata.startup.${classified.category}`,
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

      const healthUrl = `http://${host === "0.0.0.0" ? "127.0.0.1" : host}:${port}/health`;
      const deadline = Date.now() + READY_TIMEOUT_MS;
      while (Date.now() < deadline) {
        await Bun.sleep(1000);
        if (this.getStatus() !== "starting") break;
        try {
          const res = await fetch(healthUrl, { signal: AbortSignal.timeout(2000) });
          if (res.ok) {
            const body = (await res.json().catch(() => ({}))) as { loaded?: boolean };
            if (body.loaded !== false) {
              this.setStatus("running");
              this.appendLog("\n[server is ready]\n");
              markServerStarted();
              return { ok: true };
            }
          }
        } catch {
          // not ready yet
        }
      }

      if (this.getStatus() === "starting") {
        const classified = classifyStartupError(
          this.serverLogs,
          "Strata did not become ready within timeout",
        );
        logEvent({
          level: "error",
          source: "server",
          event: `strata.startup.${classified.category}`,
          message: classified.message,
          detail: { raw: classified.raw },
        });
        this.lastError = classified.message;
        if (this.serverProcess) {
          try {
            killProcessTree(this.serverProcess, "SIGKILL");
          } catch {}
          this.serverProcess = null;
        }
        this.setStatus("error");
        return { ok: false, error: this.lastError };
      }

      if (this.getStatus() === "running") return { ok: true };
      return { ok: false, error: this.lastError || "Strata failed to start" };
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
      } catch {}
      this.serverProcess = null;
    }
  }
}
