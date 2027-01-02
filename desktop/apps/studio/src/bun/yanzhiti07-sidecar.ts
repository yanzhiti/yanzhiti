import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync, appendFileSync } from "fs";
import { createConnection } from "net";
import { join } from "path";
import { randomBytes } from "crypto";
import { spawn as procSpawn } from "./proc";
import { detectPython } from "./python-detect";
import { getDataDir } from "./paths";
import { getSetting, type SettingsKey } from "./db/settings";

export type SidecarMode = "disabled" | "enabled";
export type SidecarState =
  | "disabled"
  | "stopped"
  | "starting"
  | "running"
  | "stopping"
  | "failed"
  | "unavailable";

export type SidecarConfig = {
  mode: string;
  port: string;
  python: string;
  repoDir: string;
  apiToken: string;
  killOrphan: boolean;
  dataDir: string;
};

export type SidecarStatus = {
  state: SidecarState;
  port: number | null;
  pid: number | null;
  reason: string | null;
  repoDir: string | null;
  startedAt: number | null;
  lastProbeAt: number | null;
};

export type LaunchResolution =
  | { available: true; python: string; repoDir: string; port: number }
  | { available: false; reason: string };

export type HttpProbeResult = {
  ok: boolean;
  status: number | null;
  body: unknown;
  error?: string;
};

export type HealthProbeResult = {
  ok: boolean;
  state: SidecarState;
  status: number | null;
  elapsedMs: number;
  error?: string;
};

export type RsiProbeResult = {
  ok: boolean;
  state: SidecarState;
  port: number | null;
  status: number | null;
  elapsedMs: number;
  data: Record<string, unknown> | null;
  error?: string;
};

export type SidecarChild = {
  pid: number;
  exited: Promise<number>;
  kill: (signal?: string | number) => void;
};

export type SidecarDeps = {
  spawnFn: (argv: string[], opts: SpawnSidecarOptions) => SidecarChild;
  fetchFn: typeof fetch;
  detectPythonFn: typeof detectPython;
  isPortFreeFn: (port: number) => Promise<boolean>;
  killTreeFn: (pid: number) => void;
  now: () => number;
  sleepFn: (ms: number) => Promise<void>;
  env: Record<string, string | undefined>;
  platform: string;
  readSettingsFn: (key: SettingsKey) => string;
  probeDeadlineMs: number;
  probeRequestTimeoutMs: number;
  probeBackoffMs: number[];
  stopGraceMs: number;
};

export type SpawnSidecarOptions = {
  cwd: string;
  env: Record<string, string>;
  stdin: "ignore";
  stdout: "ignore";
  stderr: "pipe";
};

const RESERVED_PORTS = new Set([8000, 10000, 18080, 19782]);
const PORT_MIN = 8600;
const PORT_MAX = 8699;
const PIDFILE_MARKER = "yanzhiti07-sidecar";
const DEFAULT_PORT = 8655;

function defaultSleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function isPortFree(port: number): Promise<boolean> {
  return new Promise((resolve) => {
    let settled = false;
    const sock = createConnection({ host: "127.0.0.1", port });
    const done = (free: boolean) => {
      if (settled) return;
      settled = true;
      sock.destroy();
      resolve(free);
    };
    sock.setTimeout(500, () => done(true));
    sock.once("connect", () => done(false));
    sock.once("error", () => done(true));
  });
}

function killTree(pid: number, platform: string): void {
  if (!Number.isFinite(pid) || pid <= 0) return;
  try {
    if (platform === "win32") {
      procSpawn(["taskkill", "/PID", String(pid), "/F", "/T"], {
        stdin: "ignore",
        stdout: "ignore",
        stderr: "ignore",
      });
    } else {
      process.kill(-pid, "SIGKILL");
    }
  } catch {
    try {
      process.kill(pid, "SIGKILL");
    } catch {
      // 进程已退出
    }
  }
}

/**
 * 脱敏：任何类似 key/token/secret 的值都替换为 [REDACTED]。
 * 日志只落启动参数、退出码与探活结果，不落子进程环境与凭据。
 */
export function redactSecrets(input: string): string {
  return input
    .replace(/\b(sk-[A-Za-z0-9_-]{8,})\b/g, "[REDACTED]")
    .replace(
      /((?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*)([^\s,;]+)/gi,
      "$1[REDACTED]",
    )
    .slice(-4096);
}

function sanitizeReason(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  return redactSecrets(raw).replace(/\s+/g, " ").trim().slice(0, 200);
}

function settingOrEmpty(key: SettingsKey): string {
  try {
    return getSetting(key);
  } catch {
    return "";
  }
}

export function readSidecarConfig(env: Record<string, string | undefined> = process.env): SidecarConfig {
  const pick = (envKey: string, settingKey: SettingsKey, fallback: string): string => {
    const fromEnv = env[envKey];
    if (typeof fromEnv === "string" && fromEnv.trim() !== "") return fromEnv.trim();
    const fromSettings = settingOrEmpty(settingKey);
    if (fromSettings.trim() !== "") return fromSettings.trim();
    return fallback;
  };
  const killRaw = env.YANZHITI07_SIDECAR_KILL_ORPHAN;
  return {
    mode: pick("YANZHITI07_SIDECAR_MODE", "YANZHITI07_SIDECAR_MODE", "disabled").toLowerCase(),
    port: pick("YANZHITI07_PORT", "YANZHITI07_PORT", String(DEFAULT_PORT)),
    python: pick("YANZHITI07_PYTHON", "YANZHITI07_PYTHON", ""),
    repoDir: pick("YANZHITI07_REPO_DIR", "YANZHITI07_REPO_DIR", ""),
    apiToken: pick("YANZHITI07_API_TOKEN", "YANZHITI07_API_TOKEN", ""),
    killOrphan: killRaw === undefined ? true : killRaw !== "0",
    dataDir: env.YANZHITI_DATA_DIR ?? getDataDir(),
  };
}

function parsePort(raw: string): number | null {
  if (!/^\d{1,5}$/.test(raw.trim())) return null;
  const port = Number(raw.trim());
  if (!Number.isInteger(port) || port < PORT_MIN || port > PORT_MAX) return null;
  if (RESERVED_PORTS.has(port)) return null;
  return port;
}

function makeChildKill(child: SidecarChild): SidecarChild {
  return child;
}

function spawnSidecar(argv: string[], opts: SpawnSidecarOptions): SidecarChild {
  const p = procSpawn(argv, {
    cwd: opts.cwd,
    env: opts.env,
    stdin: "ignore",
    stdout: "ignore",
    stderr: "pipe",
  });
  const stderr = p.stderr;
  if (stderr) {
    void (async () => {
      let tail = "";
      try {
        const reader = stderr.getReader();
        for (;;) {
          const chunk = await reader.read();
          if (chunk.done) break;
          tail = (tail + new TextDecoder().decode(chunk.value)).slice(-8000);
        }
      } catch {
        // 排空失败不影响主流程
      } finally {
        // 只保留脱敏后的 stderr 尾部，便于失败定位（不落环境变量/密钥）。
        try {
          const logsDir = join(opts.cwd, "logs");
          mkdirSync(logsDir, { recursive: true });
          writeFileSync(join(logsDir, "sidecar-stderr.log"), redactSecrets(tail), "utf8");
        } catch {
          // 日志写入失败不阻断
        }
      }
    })();
  }
  return makeChildKill({
    pid: p.pid ?? 0,
    exited: p.exited,
    kill: (signal?: string | number) => p.kill((signal ?? "SIGTERM") as never),
  });
}

export function buildSidecarEnv(
  config: SidecarConfig,
  pythonPath: string,
  repoDir: string,
  dataRoot: string,
  baseEnv: Record<string, string | undefined>,
): Record<string, string> {
  const keep = [
    "PATH",
    "HOME",
    "USERPROFILE",
    "USERNAME",
    "SystemRoot",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
  ];
  const env: Record<string, string> = {};
  for (const key of keep) {
    const value = baseEnv[key];
    if (typeof value === "string" && value !== "") env[key] = value;
  }
  const pythonDir = pythonPath.replace(/[\\/][^\\/]+$/, "");
  env.PATH = pythonDir ? `${pythonDir};${env.PATH ?? ""}` : (env.PATH ?? "");
  env.YANZHITI_WORKING_DIR = join(dataRoot, "data");
  env.YANZHITI_SECRET_DIR = join(dataRoot, "secret");
  env.YANZHITI_AUTH_ENABLED = "false";
  env.YANZHITI07_SIDECAR = "1";
  env.PYTHONPATH = join(repoDir, "src");
  env.PYTHONIOENCODING = "utf-8";
  env.PYTHONUNBUFFERED = "1";
  env.PYTHONDONTWRITEBYTECODE = "1";
  return env;
}

export class Yanzhiti07Sidecar {
  private deps: SidecarDeps;
  private configResolver: () => SidecarConfig;
  private stateValue: SidecarState = "disabled";
  private child: SidecarChild | null = null;
  private pidValue: number | null = null;
  private portValue: number | null = null;
  private reasonValue: string | null = null;
  private repoDirValue: string | null = null;
  private startedAtValue: number | null = null;
  private lastProbeAtValue: number | null = null;
  private bridgeToken = randomBytes(16).toString("hex");
  private startPromise: Promise<SidecarStatus> | null = null;
  private stopPromise: Promise<SidecarStatus> | null = null;
  private childExited = false;

  constructor(opts?: { resolveConfig?: () => SidecarConfig; deps?: Partial<SidecarDeps> }) {
    this.configResolver = opts?.resolveConfig ?? (() => readSidecarConfig());
    const platform = opts?.deps?.platform ?? process.platform;
    this.deps = {
      spawnFn: spawnSidecar,
      fetchFn: fetch,
      detectPythonFn: detectPython,
      isPortFreeFn: isPortFree,
      killTreeFn: (pid: number) => killTree(pid, platform),
      now: () => Date.now(),
      sleepFn: defaultSleep,
      env: process.env,
      platform,
      readSettingsFn: settingOrEmpty,
      // 冷启动实测 10–35s（隔离数据根首次导入 FastAPI/插件 + 机器负载波动），留足余量避免误判超时。
      probeDeadlineMs: 45_000,
      // 冷启动期 uvicorn 事件循环被插件加载阻塞；2s 超时会让客户端提前断开，
      // Windows Proactor 随后 accept 失败 (WinError 64) 导致监听端口消失。
      // 放宽单次请求超时，等服务端事件循环恢复后自然返回。
      probeRequestTimeoutMs: 15_000,
      probeBackoffMs: [250, 500, 1000, 2000],
      stopGraceMs: 5_000,
      ...(opts?.deps ?? {}),
    };
  }

  private bundledPythonCandidates(repoDir: string, dataDir: string): string[] {
    const rel =
      this.deps.platform === "win32"
        ? [
            ["Scripts", "python.exe"],
            ["python.exe"],
          ]
        : [
            ["bin", "python"],
            ["python"],
          ];
    const roots = [
      join(repoDir, ".venv"),
      join(repoDir, "runtime", "python"),
      join(repoDir, "..", "runtime", "python"),
      join(dataDir, "engines", "yanzhiti07", ".venv"),
    ];
    const out: string[] = [];
    for (const root of roots) {
      for (const parts of rel) {
        out.push(join(root, ...parts));
      }
    }
    return out;
  }

  private currentReason(): string | null {
    return this.reasonValue;
  }

  getStatus(): SidecarStatus {
    return {
      state: this.stateValue,
      port: this.portValue,
      pid: this.pidValue,
      reason: this.reasonValue,
      repoDir: this.repoDirValue,
      startedAt: this.startedAtValue,
      lastProbeAt: this.lastProbeAtValue,
    };
  }

  private pidFilePath(dataDir: string): string {
    return join(dataDir, "engines", "yanzhiti07", "sidecar.pid.json");
  }

  private logPath(dataDir: string): string {
    return join(dataDir, "logs", "yanzhiti07-sidecar.log");
  }

  private appendLog(dataDir: string, event: string, detail?: string): void {
    try {
      const logsDir = join(dataDir, "logs");
      mkdirSync(logsDir, { recursive: true });
      const line = `${new Date().toISOString()} ${event}${detail ? ` ${redactSecrets(detail)}` : ""}\n`;
      appendFileSync(this.logPath(dataDir), line, "utf8");
    } catch {
      // 日志失败不阻断
    }
  }

  private writePidfile(dataDir: string, pid: number, port: number, repoDir: string): void {
    try {
      const dir = join(dataDir, "engines", "yanzhiti07");
      mkdirSync(dir, { recursive: true });
      const payload = {
        marker: PIDFILE_MARKER,
        pid,
        port,
        repoDir,
        startedAt: this.startedAtValue,
      };
      writeFileSync(this.pidFilePath(dataDir), JSON.stringify(payload), "utf8");
    } catch {
      // pidfile 写入失败仅降级，不影响运行
    }
  }

  private removePidfile(dataDir: string): void {
    try {
      rmSync(this.pidFilePath(dataDir), { force: true });
    } catch {
      // ignore
    }
  }

  private readPidfile(dataDir: string): { pid: number; port: number; marker: string } | null {
    try {
      const raw = readFileSync(this.pidFilePath(dataDir), "utf8");
      const parsed = JSON.parse(raw) as { pid?: unknown; port?: unknown; marker?: unknown };
      if (
        typeof parsed.pid === "number" &&
        typeof parsed.port === "number" &&
        parsed.marker === PIDFILE_MARKER
      ) {
        return { pid: parsed.pid, port: parsed.port, marker: PIDFILE_MARKER };
      }
      return null;
    } catch {
      return null;
    }
  }

  private processAlive(pid: number): boolean {
    if (!Number.isFinite(pid) || pid <= 0) return false;
    try {
      process.kill(pid, 0);
      return true;
    } catch {
      return false;
    }
  }

  private cleanupStalePidfile(config: SidecarConfig): string | null {
    const stale = this.readPidfile(config.dataDir);
    if (!stale) return null;
    if (!this.processAlive(stale.pid)) {
      this.removePidfile(config.dataDir);
      return null;
    }
    if (!config.killOrphan) {
      return "orphan_running";
    }
    this.deps.killTreeFn(stale.pid);
    this.removePidfile(config.dataDir);
    this.appendLog(config.dataDir, "orphan_cleaned", `pid=${stale.pid} port=${stale.port}`);
    return null;
  }

  async resolve07Launch(config: SidecarConfig = this.configResolver()): Promise<LaunchResolution> {
    const repoDir = config.repoDir;
    if (!repoDir) return { available: false, reason: "repo_dir_missing" };
    if (!existsSync(repoDir)) return { available: false, reason: "repo_dir_not_found" };
    const entry = join(repoDir, "src", "yanzhiti", "app", "_app.py");
    if (!existsSync(entry)) return { available: false, reason: "repo_entry_missing" };
    if (existsSync(join(repoDir, ".env"))) return { available: false, reason: "repo_env_not_allowed" };
    const port = parsePort(config.port);
    if (port === null) return { available: false, reason: "invalid_port" };

    let python = "";
    if (config.python) {
      if (!existsSync(config.python)) return { available: false, reason: "python_not_found" };
      python = config.python;
    } else {
      // 优先使用随合并检出/隔离环境自带的 Python（MERGED/backend/.venv、
      // MERGED/runtime/python、backend/runtime/python、数据根 .venv），
      // 都没有时才回退系统探测的 Python 3.11–3.13。
      const bundled = this.bundledPythonCandidates(repoDir, config.dataDir);
      python = bundled.find((candidate) => existsSync(candidate)) ?? "";
      if (!python) {
        const detected = await this.deps.detectPythonFn({ minMinor: 11, maxMinor: 13 });
        if (!detected) return { available: false, reason: "python_missing" };
        python = detected.path;
      }
    }
    return { available: true, python, repoDir, port };
  }

  private async httpJsonGet(
    url: string,
    headers: Record<string, string>,
    timeoutMs: number,
  ): Promise<HttpProbeResult> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), Math.max(1, timeoutMs));
    try {
      const res = await this.deps.fetchFn(url, {
        method: "GET",
        headers,
        signal: controller.signal,
      });
      const text = await res.text();
      let body: unknown = null;
      try {
        body = JSON.parse(text);
      } catch {
        body = null;
      }
      if (res.status !== 200) {
        return { ok: false, status: res.status, body, error: `http_${res.status}` };
      }
      if (body === null || typeof body !== "object") {
        return { ok: false, status: res.status, body, error: "invalid_json" };
      }
      return { ok: true, status: res.status, body };
    } catch (err) {
      const timedOut = controller.signal.aborted;
      return {
        ok: false,
        status: null,
        body: null,
        error: timedOut ? "timeout" : sanitizeReason(err),
      };
    } finally {
      clearTimeout(timer);
    }
  }

  /** 单次探测请求的超时：YANZHITI07_PROBE_REQUEST_TIMEOUT_MS 可覆盖（重负载下
   *  冷启动后的首个 /api/rsi/status 可能 >15s，固定 15s 会把正常后端判成不可用）。 */
  private probeRequestTimeout(): number {
    const v = Number(this.deps.env.YANZHITI07_PROBE_REQUEST_TIMEOUT_MS);
    return Number.isFinite(v) && v > 0 ? v : this.deps.probeRequestTimeoutMs;
  }

  private async probeHealth(port: number): Promise<HttpProbeResult> {
    // 07 公开探活：/api/healthz 聚合端点，/api/health 为公开路径兼容（部分版本未注册）。
    let last: HttpProbeResult = { ok: false, status: null, body: null, error: "probe_failed" };
    for (const path of ["/api/healthz", "/api/health"]) {
      last = await this.httpJsonGet(
        `http://127.0.0.1:${port}${path}`,
        { Accept: "application/json" },
        this.probeRequestTimeout(),
      );
      this.lastProbeAtValue = this.deps.now();
      if (last.ok) return last;
    }
    return last;
  }

  async probeYanzhiti07(portOverride?: number): Promise<HealthProbeResult> {
    const started = this.deps.now();
    const port = portOverride ?? this.portValue ?? parsePort(this.configResolver().port);
    if (port === null) {
      return {
        ok: false,
        state: this.stateValue,
        status: null,
        elapsedMs: 0,
        error: "invalid_port",
      };
    }
    const result = await this.probeHealth(port);
    return {
      ok: result.ok,
      state: this.stateValue,
      status: result.status,
      elapsedMs: this.deps.now() - started,
      error: result.error,
    };
  }

  async startYanzhiti07(): Promise<SidecarStatus> {
    if (this.startPromise) return this.startPromise;
    if (this.stopPromise) await this.stopPromise;
    this.startPromise = this.doStart().finally(() => {
      this.startPromise = null;
    });
    return this.startPromise;
  }

  private fail(state: SidecarState, reason: string, config: SidecarConfig): SidecarStatus {
    this.stateValue = state;
    this.reasonValue = reason;
    this.appendLog(config.dataDir, `start_failed state=${state} reason=${reason}`);
    return this.getStatus();
  }

  private async doStart(): Promise<SidecarStatus> {
    const config = this.configResolver();
    if (config.mode !== "enabled") {
      this.stateValue = "disabled";
      this.reasonValue = null;
      this.child = null;
      this.pidValue = null;
      this.portValue = null;
      return this.getStatus();
    }
    if (this.stateValue === "running" && this.child) {
      return this.getStatus();
    }

    this.stateValue = "starting";
    this.reasonValue = null;
    this.repoDirValue = config.repoDir || null;
    this.startedAtValue = null;
    this.lastProbeAtValue = null;
    this.childExited = false;

    const launch = await this.resolve07Launch(config);
    if (!launch.available) {
      return this.fail(
        launch.reason.startsWith("python") ? "unavailable" : "failed",
        launch.reason,
        config,
      );
    }

    const gatewayPortRaw = this.deps.readSettingsFn("GATEWAY_PORT" as SettingsKey);
    if (gatewayPortRaw.trim() !== "" && parsePort(gatewayPortRaw) === launch.port) {
      return this.fail("failed", "port_conflict_gateway", config);
    }

    const orphanReason = this.cleanupStalePidfile(config);
    if (orphanReason) return this.fail("failed", orphanReason, config);

    const free = await this.deps.isPortFreeFn(launch.port);
    if (!free) return this.fail("failed", "port_in_use", config);

    const dataRoot = join(config.dataDir, "engines", "yanzhiti07");
    for (const sub of ["data", "secret", "logs"]) {
      try {
        mkdirSync(join(dataRoot, sub), { recursive: true });
      } catch (err) {
        return this.fail("failed", `data_dir_error:${sanitizeReason(err)}`, config);
      }
    }

    const env = buildSidecarEnv(config, launch.python, launch.repoDir, dataRoot, this.deps.env);
    const argv = [
      launch.python,
      "-m",
      "yanzhiti",
      "app",
      "--host",
      "127.0.0.1",
      "--port",
      String(launch.port),
      "--log-level",
      "warning",
    ];

    let child: SidecarChild;
    try {
      child = this.deps.spawnFn(argv, {
        cwd: dataRoot,
        env,
        stdin: "ignore",
        stdout: "ignore",
        stderr: "pipe",
      });
    } catch (err) {
      return this.fail("failed", `spawn_failed:${sanitizeReason(err)}`, config);
    }
    this.child = child;
    this.pidValue = child.pid > 0 ? child.pid : null;
    this.portValue = launch.port;
    this.startedAtValue = this.deps.now();
    this.appendLog(config.dataDir, "spawned", `pid=${child.pid} port=${launch.port}`);

    void child.exited.then((code) => {
      this.childExited = true;
      if (this.stateValue === "starting" || this.stateValue === "running") {
        this.stateValue = "failed";
        this.reasonValue = `process_exited:${code}`;
        this.appendLog(config.dataDir, "process_exited", `pid=${child.pid} code=${code}`);
        this.removePidfile(config.dataDir);
        this.child = null;
      }
    });

    // 允许通过 YANZHITI07_PROBE_DEADLINE_MS 覆盖（CI/并行测试负载下冷启动可能更慢）。
    const envDeadline = Number(this.deps.env.YANZHITI07_PROBE_DEADLINE_MS);
    const deadlineMs =
      Number.isFinite(envDeadline) && envDeadline > 0
        ? envDeadline
        : this.deps.probeDeadlineMs;
    const deadline = this.deps.now() + deadlineMs;
    let attempt = 0;
    let lastError = "probe_timeout";
    for (;;) {
      if (this.childExited) {
        lastError = `process_exited_early:${this.reasonValue ?? "unknown"}`;
        break;
      }
      const probe = await this.probeHealth(launch.port);
      if (probe.ok) {
        this.stateValue = "running";
        this.reasonValue = null;
        this.writePidfile(config.dataDir, child.pid, launch.port, launch.repoDir);
        this.appendLog(config.dataDir, "running", `pid=${child.pid} port=${launch.port}`);
        return this.getStatus();
      }
      lastError = probe.error ?? "probe_failed";
      const exitReason = this.currentReason();
      if (exitReason !== null && exitReason.startsWith("process_exited")) {
        lastError = `process_exited_early:${exitReason}`;
        break;
      }
      if (this.deps.now() >= deadline) break;
      const backoff =
        this.deps.probeBackoffMs[Math.min(attempt, this.deps.probeBackoffMs.length - 1)] ?? 2000;
      attempt += 1;
      await this.deps.sleepFn(backoff);
    }

    await this.terminateChild(child, config);
    this.child = null;
    this.pidValue = null;
    this.portValue = launch.port;
    this.removePidfile(config.dataDir);
    return this.fail("failed", lastError, config);
  }

  private async terminateChild(child: SidecarChild, config: SidecarConfig): Promise<void> {
    this.stateValue = "stopping";
    try {
      child.kill("SIGTERM");
    } catch {
      // ignore
    }
    const exited = await Promise.race<boolean>([
      child.exited.then(() => true).catch(() => true),
      this.deps.sleepFn(this.deps.stopGraceMs).then(() => false),
    ]);
    if (!exited) {
      this.deps.killTreeFn(child.pid);
      this.appendLog(config.dataDir, "force_killed", `pid=${child.pid}`);
    }
  }

  async stopYanzhiti07(): Promise<SidecarStatus> {
    if (this.stopPromise) return this.stopPromise;
    this.stopPromise = this.doStop().finally(() => {
      this.stopPromise = null;
    });
    return this.stopPromise;
  }

  private async doStop(): Promise<SidecarStatus> {
    const config = this.configResolver();
    if (this.stateValue === "disabled") {
      return this.getStatus();
    }
    const child = this.child;
    if (child) {
      this.stateValue = "stopping";
      await this.terminateChild(child, config);
      this.child = null;
    }
    const stale = this.readPidfile(config.dataDir);
    if (stale && this.processAlive(stale.pid)) {
      this.deps.killTreeFn(stale.pid);
    }
    this.removePidfile(config.dataDir);
    this.pidValue = null;
    this.portValue = null;
    this.repoDirValue = null;
    this.startedAtValue = null;
    this.reasonValue = null;
    this.stateValue = "stopped";
    this.appendLog(config.dataDir, "stopped");
    return this.getStatus();
  }

  stopYanzhiti07Sync(): void {
    const config = this.configResolver();
    const child = this.child;
    if (child && child.pid > 0) {
      this.deps.killTreeFn(child.pid);
    }
    const stale = this.readPidfile(config.dataDir);
    if (stale && this.processAlive(stale.pid)) {
      this.deps.killTreeFn(stale.pid);
    }
    this.removePidfile(config.dataDir);
    this.child = null;
    this.pidValue = null;
    this.portValue = null;
    if (this.stateValue !== "disabled") this.stateValue = "stopped";
  }

  async probeRsiStatus(): Promise<RsiProbeResult> {
    const started = this.deps.now();
    if (this.stateValue !== "running" || this.portValue === null) {
      return {
        ok: false,
        state: this.stateValue,
        port: this.portValue,
        status: null,
        elapsedMs: 0,
        data: null,
        error: `not_running:${this.stateValue}`,
      };
    }
    const config = this.configResolver();
    const headers: Record<string, string> = {
      Accept: "application/json",
      "X-Yanzhiti07-Bridge": this.bridgeToken,
    };
    if (config.apiToken) headers.Authorization = `Bearer ${config.apiToken}`;
    const result = await this.httpJsonGet(
      `http://127.0.0.1:${this.portValue}/api/rsi/status`,
      headers,
      this.probeRequestTimeout(),
    );
    const data =
      result.body !== null && typeof result.body === "object" && !Array.isArray(result.body)
        ? (result.body as Record<string, unknown>)
        : null;
    return {
      ok: result.ok && data !== null,
      state: this.stateValue,
      port: this.portValue,
      status: result.status,
      elapsedMs: this.deps.now() - started,
      data: result.ok ? data : null,
      error: result.ok && data === null ? "invalid_json" : result.error,
    };
  }
}

const defaultSidecar = new Yanzhiti07Sidecar();
let exitHookInstalled = false;

export function getYanzhiti07Status(): SidecarStatus {
  return defaultSidecar.getStatus();
}

export async function resolve07Launch(config?: SidecarConfig): Promise<LaunchResolution> {
  return defaultSidecar.resolve07Launch(config);
}

export async function probeYanzhiti07(port?: number): Promise<HealthProbeResult> {
  return defaultSidecar.probeYanzhiti07(port);
}

export async function startYanzhiti07(): Promise<SidecarStatus> {
  ensureExitHook();
  return defaultSidecar.startYanzhiti07();
}

export async function stopYanzhiti07(): Promise<SidecarStatus> {
  return defaultSidecar.stopYanzhiti07();
}

export function stopYanzhiti07Sync(): void {
  defaultSidecar.stopYanzhiti07Sync();
}

export async function probeYanzhiti07RsiStatus(): Promise<RsiProbeResult> {
  return defaultSidecar.probeRsiStatus();
}

export function registerYanzhiti07ExitHooks(): void {
  ensureExitHook();
}

function ensureExitHook(): void {
  if (exitHookInstalled) return;
  exitHookInstalled = true;
  process.once("exit", () => {
    try {
      defaultSidecar.stopYanzhiti07Sync();
    } catch {
      // 退出路径不抛
    }
  });
}

/** 仅在开关为 enabled 时异步拉起；默认 disabled 时完全不产生副作用。 */
export async function autoStartYanzhiti07(): Promise<SidecarStatus> {
  const config = readSidecarConfig();
  if (config.mode !== "enabled") {
    return defaultSidecar.getStatus();
  }
  return startYanzhiti07();
}
