/**
 * Reason Network CLI 的安装检测、状态目录与团队操作。
 *
 * 与 Craft Anything 的关键差别：这个 CLI 自己带一个后台 daemon、会写
 * `~/.reason/network`（machine.key / network.db / config.toml / relays.json）。
 * 我们绝不碰用户独立安装的 Reason 状态：所有子进程都带
 * `REASON_NETWORK_HOME=<dataDir>/reason-network/state`，身份与团队完全隔离。
 *
 * 另外 `init`/`join` 会重写 config.toml 并把 auto_update 置回 true，
 * 所以连接前与团队操作后都要调 ensureReasonNetworkState() 幂等纠正。
 */

import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from "fs";
import path from "path";
import { spawn, spawnSync, type ChildProcess } from "child_process";

import {
  REASON_NETWORK_CLI_NAME,
  REASON_NETWORK_INSTALL_DIR,
  REASON_NETWORK_LICENSE_FILES,
  REASON_NETWORK_STATE_DIR,
  REASON_NETWORK_VERSION,
  reasonNetworkMcpEnv,
  reasonNetworkConfigWithUpdatesOff,
  type ReasonNetworkInstallStatus,
  type ReasonNetworkTeamStatus,
} from "../shared/reasonnetwork";
import { getDataDir } from "./paths";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";

export function reasonNetworkManagedCliPath(): string {
  return getDataDir(REASON_NETWORK_INSTALL_DIR, REASON_NETWORK_CLI_NAME);
}

export function reasonNetworkStateDir(): string {
  return getDataDir(REASON_NETWORK_STATE_DIR);
}

function isExecutable(filePath: string): boolean {
  try {
    const st = statSync(filePath);
    return st.isFile() && st.size > 1024;
  } catch {
    return false;
  }
}

/**
 * 幂等地准备好隔离状态目录：
 * - 目录不存在则创建；
 * - config.toml 缺 auto_update=false（或仍是 true）时纠正，且只改顶层那一行。
 *
 * 为什么每次连接前都做：upstream 的 init/join 会整体重写 config.toml。
 */
export function ensureReasonNetworkState(): {
  stateDir: string;
  configPath: string;
  updatesOff: boolean;
} {
  const stateDir = reasonNetworkStateDir();
  mkdirSync(stateDir, { recursive: true });
  const configPath = path.join(stateDir, "config.toml");
  let existing: string | null = null;
  try {
    if (existsSync(configPath)) existing = readFileSync(configPath, "utf8");
  } catch {
    existing = null;
  }
  const next = reasonNetworkConfigWithUpdatesOff(existing);
  if (next !== existing) {
    writeFileSync(configPath, next, "utf8");
    logEvent({
      level: "info",
      source: "app",
      event: "reasonNetwork.state",
      message: "已关闭 Reason Network 二进制自更新（内嵌分发版本锁定）",
      detail: { configPath },
    });
  }
  return {
    stateDir,
    configPath,
    updatesOff: /^\s*auto_update\s*=\s*false\s*$/m.test(next),
  };
}

function readCliVersion(cliPath: string): string | null {
  try {
    const r = spawnSync(cliPath, ["--version"], {
      timeout: 5_000,
      windowsHide: true,
      encoding: "utf8",
    });
    if (r.status !== 0) return null;
    const m = /(\d+\.\d+\.\d+(?:[-+][\w.]+)?)/.exec(`${r.stdout ?? ""}${r.stderr ?? ""}`);
    return m?.[1] ?? null;
  } catch {
    return null;
  }
}

function cliFromPath(): string | null {
  const cmd = process.platform === "win32" ? "where" : "which";
  try {
    const r = spawnSync(cmd, [REASON_NETWORK_CLI_NAME], {
      timeout: 5_000,
      windowsHide: true,
      encoding: "utf8",
    });
    return (
      (r.stdout ?? "")
        .split(/\r?\n/)
        .map((l) => l.trim())
        .find((l) => l.length > 0 && isExecutable(l)) ?? null
    );
  } catch {
    return null;
  }
}

/** 三层兜底：用户显式路径 → YANZHITI 托管目录 → PATH。 */
export function detectReasonNetworkInstall(): ReasonNetworkInstallStatus {
  const override = getSetting("REASONNETWORK_CLI_PATH").trim();
  const candidates = [override, reasonNetworkManagedCliPath(), cliFromPath()].filter(
    (p): p is string => Boolean(p),
  );
  let cliPath: string | null = null;
  for (const candidate of candidates) {
    if (isExecutable(candidate)) {
      cliPath = candidate;
      break;
    }
  }
  if (!cliPath) {
    return {
      installed: false,
      version: null,
      cliPath: null,
      licensesPresent: false,
      detail: "未检测到 Reason Network CLI；可在设置 → MCP 里按需下载",
    };
  }
  const dir = path.dirname(cliPath);
  const licensesPresent = REASON_NETWORK_LICENSE_FILES.every((f) => existsSync(path.join(dir, f)));
  if (!licensesPresent) {
    logEvent({
      level: "warn",
      source: "app",
      event: "reasonNetwork.install",
      message: "Reason Network CLI 目录缺少许可文件，打包再分发前必须补齐",
      detail: {
        dir,
        missing: REASON_NETWORK_LICENSE_FILES.filter((f) => !existsSync(path.join(dir, f))),
      },
    });
  }
  return {
    installed: true,
    version:
      readCliVersion(cliPath) ??
      (cliPath === reasonNetworkManagedCliPath() ? REASON_NETWORK_VERSION : null),
    cliPath,
    licensesPresent,
  };
}

// ---------------------------------------------------------------------------
// CLI 子进程（数组传参，无 shell；env 强制隔离状态目录）
// ---------------------------------------------------------------------------

interface CliResult {
  code: number | null;
  stdout: string;
  stderr: string;
  timedOut: boolean;
}

function runCli(cliPath: string, args: string[], timeoutMs: number): Promise<CliResult> {
  return new Promise((resolve) => {
    const env = { ...process.env, ...reasonNetworkMcpEnv(reasonNetworkStateDir()) };
    let child: ChildProcess;
    try {
      child = spawn(cliPath, args, { env, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
    } catch (e) {
      resolve({
        code: null,
        stdout: "",
        stderr: e instanceof Error ? e.message : String(e),
        timedOut: false,
      });
      return;
    }
    let stdout = "";
    let stderr = "";
    let done = false;
    const timer = setTimeout(() => {
      if (done) return;
      done = true;
      child.kill();
      resolve({ code: null, stdout, stderr, timedOut: true });
    }, timeoutMs);
    child.stdout?.on("data", (c: Buffer) => {
      stdout += c.toString("utf8");
    });
    child.stderr?.on("data", (c: Buffer) => {
      stderr += c.toString("utf8");
    });
    child.on("error", (e) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      resolve({ code: null, stdout, stderr: `${stderr}\n${e.message}`, timedOut: false });
    });
    child.on("close", (code) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      resolve({ code, stdout, stderr, timedOut: false });
    });
  });
}

function parseJsonLoose(text: string): Record<string, unknown> | null {
  const start = text.indexOf("{");
  if (start < 0) return null;
  try {
    const parsed: unknown = JSON.parse(text.slice(start));
    return parsed && typeof parsed === "object" ? (parsed as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/** `team --json`：未加入时 upstream 返回 {"error": "not in a team yet: ..."} 且 exit 0。 */
export async function readReasonNetworkTeamStatus(): Promise<ReasonNetworkTeamStatus> {
  const install = detectReasonNetworkInstall();
  if (!install.installed || !install.cliPath) {
    return { joined: false, teamName: null, person: null, memberCount: 0, detail: "CLI 未安装" };
  }
  const r = await runCli(install.cliPath, ["team", "--json"], 20_000);
  const json = parseJsonLoose(r.stdout);
  if (r.timedOut) {
    return {
      joined: false,
      teamName: null,
      person: null,
      memberCount: 0,
      detail: "查询团队状态超时",
    };
  }
  if (!json) {
    return {
      joined: false,
      teamName: null,
      person: null,
      memberCount: 0,
      detail: r.stderr.trim().slice(0, 300) || r.stdout.trim().slice(0, 300) || "无法解析团队状态",
    };
  }
  if (typeof json.error === "string") {
    return { joined: false, teamName: null, person: null, memberCount: 0, detail: json.error };
  }
  const members = Array.isArray(json.members) ? json.members : [];
  return {
    joined: true,
    teamName: typeof json.team_name === "string" ? json.team_name : null,
    person: typeof json.person === "string" ? json.person : null,
    memberCount: members.length,
    detail: null,
  };
}

export interface ReasonNetworkTeamActionResult {
  ok: boolean;
  teamName?: string | null;
  person?: string | null;
  inviteLine?: string | null;
  error?: string;
}

/** 名称一律收紧成不含空格与短横线的 token，避免被 clap 当成选项。 */
const SAFE_NAME = /^[A-Za-z0-9._]{1,64}$/;
const SAFE_INVITE =
  /^(?:https:\/\/[^\s]{8,4096}|rn1-[A-Za-z0-9_-]{8,4096}|tincan1-[A-Za-z0-9_-]{8,4096})$/;

/**
 * 显式创建/加入团队。硬约束：
 * - 一律带 `--no-setup`：不改写 Claude Code / Cursor / Codex 等其它 agent 配置，不装后台服务；
 * - 一律 `--json`：便于解析，不需要交互 wizard；
 * - 状态目录隔离 + DO_NOT_TRACK；
 * - 成功后立刻纠正 config.toml 的 auto_update（init 会把它写回 true）。
 */
export async function runReasonNetworkTeamAction(
  action: "init" | "join",
  value: string,
  person: string,
): Promise<ReasonNetworkTeamActionResult> {
  if (!SAFE_NAME.test(person)) {
    return { ok: false, error: "显示名只允许字母、数字、点、下划线（1–64 字符）" };
  }
  if (action === "init" && !SAFE_NAME.test(value)) {
    return { ok: false, error: "团队名只允许字母、数字、点、下划线（1–64 字符）" };
  }
  if (action === "join" && !SAFE_INVITE.test(value.trim())) {
    return { ok: false, error: "邀请链接格式不正确（支持 https://…/join/#… 或 rn1-…）" };
  }
  const install = detectReasonNetworkInstall();
  if (!install.installed || !install.cliPath)
    return { ok: false, error: "请先安装 Reason Network CLI" };

  const args =
    action === "init"
      ? ["init", value, "--as", person, "--no-setup", "--json"]
      : ["join", value.trim(), "--as", person, "--no-setup", "--json"];
  logEvent({
    level: "info",
    source: "app",
    event: "reasonNetwork.team",
    message: `用户主动${action === "init" ? "创建" : "加入"} Reason Network 团队（--no-setup）`,
    detail: { person, action },
  });
  const r = await runCli(install.cliPath, args, 90_000);
  ensureReasonNetworkState();
  const json = parseJsonLoose(r.stdout);
  if (r.timedOut) return { ok: false, error: "团队操作超时（90 秒）" };
  if (r.code !== 0 || !json || typeof json.error === "string") {
    const msg =
      (json && typeof json.error === "string" ? json.error : null) ??
      r.stderr.trim().slice(0, 400) ??
      r.stdout.trim().slice(0, 400);
    logEvent({
      level: "warn",
      source: "app",
      event: "reasonNetwork.team",
      message: "Reason Network 团队操作失败",
      detail: { error: msg, action },
    });
    return { ok: false, error: msg || "团队操作失败" };
  }
  return {
    ok: true,
    teamName: typeof json.team_name === "string" ? json.team_name : null,
    person: typeof json.person === "string" ? json.person : person,
    inviteLine: typeof json.invite_line === "string" ? json.invite_line : null,
  };
}
