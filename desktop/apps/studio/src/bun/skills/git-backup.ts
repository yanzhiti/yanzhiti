// Git 备份：中央库（~/.agents/skills）作为 git 仓库，init/commit/push/pull、
// 快照 tag 与恢复、自动备份（中央库变更尾去抖）、冲突整体二选一（操作前快照兜底）。
import { join } from "path";
import {
  existsSync,
  appendFileSync,
  readFileSync,
  writeFileSync,
  mkdirSync,
  readdirSync,
} from "fs";
import { getSetting, updateSettings } from "../db/settings";
import { SKILL_SIZE_LIMIT_BYTES } from "../../shared/skills";
import {
  getCentralRepoDir,
  ensureCentralRepo,
  onCentralChanged,
  muteSelfWrites,
} from "./central-repo";
import { writeAllMetadata, reindexFromMetadata } from "./meta-sync";
import { dirSizeBytes } from "./metadata";
import { audit } from "./audit";
import { spawn } from "../proc";

const GITIGNORE_LINES = [
  ".DS_Store",
  "Thumbs.db",
  "*.tmp",
  "__pycache__/",
  "*.pyc",
  ".yanzhiti-desk/tmp/",
  ".yanzhiti-desk/project-backups/",
];

/**
 * git 子进程调用 —— **必须异步**。
 *
 * 之前用 Bun.spawnSync：`git add -A` / `git status` / 尤其是走网络的
 * `git push` 会在主进程事件循环上同步阻塞数秒到数十秒，期间聊天流式、
 * 下载进度、所有 RPC 与确认弹窗全部冻结（自动备份在每次安装技能 120s 后
 * 触发，正好砸在会话进行中）。改用 Bun.spawn + Promise.all 读管道，
 * 与 installer.ts 的 git() 同一模式。
 */
async function git(
  args: string[],
  env: Record<string, string> = {},
): Promise<{ code: number; stdout: string; stderr: string }> {
  const proc = spawn(["git", "-C", getCentralRepoDir(), ...args], {
    stdout: "pipe",
    stderr: "pipe",
    env: { ...process.env, GIT_TERMINAL_PROMPT: "0", ...env },
  });
  const timer = setTimeout(() => {
    try {
      proc.kill("SIGKILL");
    } catch {}
  }, 600_000);
  try {
    const [stdout, stderr, code] = await Promise.all([
      new Response(proc.stdout).text(),
      new Response(proc.stderr).text(),
      proc.exited,
    ]);
    return { code, stdout, stderr };
  } finally {
    clearTimeout(timer);
  }
}

/**
 * 带凭据的 git 调用：PAT 经 credential helper 从环境变量读取，不写进 argv、
 * 也不落 .git/config —— `git push -u <带凭据的 URL>` 会把该 URL 记进
 * branch.<name>.remote，一旦后续步骤失败，PAT 就留在仓库配置里了。
 */
const PAT_CREDENTIAL_HELPER =
  '!f() { if [ "$1" = "get" ]; then echo username=x-access-token; echo "password=$YANZHITI_GIT_PAT"; fi; }; f';

async function gitAuthed(
  args: string[],
  pat: string,
): Promise<{ code: number; stdout: string; stderr: string }> {
  if (!pat) return git(args);
  return git(["-c", `credential.helper=${PAT_CREDENTIAL_HELPER}`, ...args], {
    YANZHITI_GIT_PAT: pat,
  });
}

/** 远端信息：干净 URL（不含凭据）+ 仅 https 时可用的 PAT。 */
function remoteWithCredential(): { url: string; pat: string } {
  const url = getSetting("SKILLS_GIT_REMOTE").trim();
  const rawPat = getSetting("SKILLS_GIT_PAT").trim();
  if (!url) return { url: "", pat: "" };
  return { url, pat: /^https:\/\//.test(url) ? rawPat : "" };
}

export interface BackupStatus {
  initialized: boolean;
  remote: string;
  branch: string;
  ahead: number;
  behind: number;
  lastCommit: string | null;
  autoBackup: boolean;
  dirty: boolean;
}

export async function backupStatus(): Promise<BackupStatus> {
  ensureCentralRepo();
  const initialized = existsSync(join(getCentralRepoDir(), ".git"));
  if (!initialized) {
    return {
      initialized: false,
      remote: getSetting("SKILLS_GIT_REMOTE"),
      branch: "main",
      ahead: 0,
      behind: 0,
      lastCommit: null,
      autoBackup: getSetting("SKILLS_AUTO_BACKUP") === "1",
      dirty: false,
    };
  }
  const branch = (await git(["rev-parse", "--abbrev-ref", "HEAD"])).stdout.trim() || "main";
  let ahead = 0;
  let behind = 0;
  const counts = await git(["rev-list", "--left-right", "--count", `origin/${branch}...HEAD`]);
  if (counts.code === 0) {
    const parts = counts.stdout.trim().split(/\s+/);
    behind = Number(parts[0]) || 0;
    ahead = Number(parts[1]) || 0;
  }
  const last = await git(["log", "-1", "--pretty=format:%h %ad %s", "--date=short"]);
  const status = await git(["status", "--porcelain"]);
  return {
    initialized: true,
    remote: getSetting("SKILLS_GIT_REMOTE"),
    branch,
    ahead,
    behind,
    lastCommit: last.code === 0 ? last.stdout.trim() : null,
    autoBackup: getSetting("SKILLS_AUTO_BACKUP") === "1",
    dirty: status.stdout.trim().length > 0,
  };
}

/** 初始化（幂等）：git init main + .gitignore 追加。 */
export async function backupInit(): Promise<{ ok: boolean; error?: string }> {
  const r = ensureCentralRepo();
  if (!r.ok) return { ok: false, error: "central repo unavailable" };
  if (!existsSync(join(getCentralRepoDir(), ".git"))) {
    const init = await git(["init", "-b", "main"]);
    if (init.code !== 0) return { ok: false, error: init.stderr.slice(0, 200) };
  }
  // .gitignore 追加缺的行。
  const giPath = join(getCentralRepoDir(), ".gitignore");
  let gi = "";
  try {
    gi = readFileSync(giPath, "utf8");
  } catch {}
  const lines = new Set(gi.split(/\r?\n/));
  let changed = false;
  for (const line of GITIGNORE_LINES) {
    if (!lines.has(line)) {
      gi += (gi.endsWith("\n") || gi === "" ? "" : "\n") + line + "\n";
      lines.add(line);
      changed = true;
    }
  }
  if (changed) writeFileSync(giPath, gi);
  audit("backup_init", getCentralRepoDir());
  return { ok: true };
}

export async function setBackupRemote(
  url: string,
  pat?: string,
): Promise<{ ok: boolean; error?: string }> {
  updateSettings({
    SKILLS_GIT_REMOTE: url.trim(),
    ...(pat !== undefined ? { SKILLS_GIT_PAT: pat.trim() } : {}),
  });
  if (!url.trim()) return { ok: true };
  await backupInit();
  const r = await git(["remote", "set-url", "origin", url.trim()]);
  if (r.code !== 0) {
    const add = await git(["remote", "add", "origin", url.trim()]);
    if (add.code !== 0) return { ok: false, error: add.stderr.slice(0, 200) };
  }
  return { ok: true };
}

/** 写元数据 + 全量提交。 */
export async function backupCommit(message = "backup"): Promise<{ ok: boolean; error?: string }> {
  if (!existsSync(join(getCentralRepoDir(), ".git")))
    return { ok: false, error: "not initialized" };
  try {
    muteSelfWrites();
    writeAllMetadata();
  } catch (e) {
    return { ok: false, error: `metadata: ${e}` };
  }
  await git(["add", "-A"]);
  const status = await git(["status", "--porcelain"]);
  if (status.stdout.trim() === "") return { ok: true };
  const c = await git(["commit", "-m", message]);
  if (c.code !== 0) return { ok: false, error: c.stderr.slice(0, 200) };
  audit("backup_commit", message);
  return { ok: true };
}

export async function backupPush(): Promise<{ ok: boolean; error?: string }> {
  const { url, pat } = remoteWithCredential();
  if (!url) return { ok: false, error: "no remote" };
  const branch = (await git(["rev-parse", "--abbrev-ref", "HEAD"])).stdout.trim() || "main";
  // 首推：set upstream。
  const push = await gitAuthed(["push", "-u", url, `HEAD:${branch}`], pat);
  if (push.code !== 0) {
    return { ok: false, error: classifyPushError(push.stderr) };
  }
  // 指向真实 remote 名（供 ahead/behind 统计）。
  await git(["remote", "set-url", "origin", getSetting("SKILLS_GIT_REMOTE")]);
  await git(["branch", "--set-upstream-to=origin/" + branch, branch]);
  return { ok: true };
}

function classifyPushError(stderr: string): string {
  if (
    stderr.includes("non-fast-forward") ||
    stderr.includes("fetch first") ||
    stderr.includes("rejected")
  ) {
    return "SYNC_CONFLICT";
  }
  if (stderr.includes("Authentication failed") || stderr.includes("403")) {
    return "AUTH_FAILED";
  }
  return stderr.slice(0, 200);
}

export async function backupPull(): Promise<{ ok: boolean; error?: string }> {
  const { url, pat } = remoteWithCredential();
  if (!url) return { ok: false, error: "no remote" };
  const branch = (await git(["rev-parse", "--abbrev-ref", "HEAD"])).stdout.trim() || "main";
  const fetch = await gitAuthed(["fetch", url, branch], pat);
  if (fetch.code !== 0) return { ok: false, error: fetch.stderr.slice(0, 200) };
  const merge = await git(["merge", "--no-edit", "FETCH_HEAD"]);
  if (merge.code !== 0) {
    await git(["merge", "--abort"]);
    return { ok: false, error: "MERGE_CONFLICT" };
  }
  // pull 后从元数据重建 DB（跨设备恢复）。
  muteSelfWrites();
  const restored = reindexFromMetadata();
  audit("backup_pull", `restored ${restored.restored}`);
  return { ok: true };
}

/** 快照 tag：yanzhiti-desk-v-{时间戳}-{shortsha}。 */
export async function createSnapshot(
  name?: string,
): Promise<{ ok: boolean; tag?: string; error?: string }> {
  const commit = await backupCommit(name ? `snapshot: ${name}` : "snapshot");
  if (!commit.ok) return { ok: false, error: commit.error };
  const sha = (await git(["rev-parse", "--short", "HEAD"])).stdout.trim() || "nosh";
  const ts = new Date()
    .toISOString()
    .replace(/[-:.TZ]/g, "")
    .slice(0, 14);
  let tag = `yanzhiti-desk-v-${ts}-${sha}`;
  if ((await git(["tag", "-l", tag])).stdout.trim()) tag += `-${Date.now() % 1000}`;
  const t = await git(["tag", tag]);
  if (t.code !== 0) return { ok: false, error: t.stderr.slice(0, 200) };
  audit("snapshot", tag);
  return { ok: true, tag };
}

export async function listSnapshots(): Promise<{ tag: string; date: string; subject: string }[]> {
  const out: { tag: string; date: string; subject: string }[] = [];
  const tags = (await git(["tag", "-l", "yanzhiti-desk-v-*"])).stdout.trim();
  if (!tags) return out;
  for (const tag of tags.split("\n").reverse()) {
    const info = await git(["log", "-1", "--pretty=format:%ad %s", "--date=short", tag]);
    const [date, ...rest] = info.stdout.trim().split(" ");
    out.push({ tag, date: date ?? "", subject: rest.join(" ") });
  }
  return out;
}

/** 恢复到快照：当前状态先自动快照，再 checkout tag 内容。 */
export async function restoreSnapshot(tag: string): Promise<{ ok: boolean; error?: string }> {
  if (!/^yanzhiti-desk-v-[\w-]+$/.test(tag)) return { ok: false, error: "invalid tag" };
  await createSnapshot("pre-restore");
  const c = await git(["checkout", tag, "--", "."]);
  if (c.code !== 0) return { ok: false, error: c.stderr.slice(0, 200) };
  await backupCommit(`restore: switch skills library to ${tag}`);
  muteSelfWrites();
  reindexFromMetadata();
  audit("restore", tag);
  return { ok: true };
}

/** 冲突二选一：保留本地（强推，先推快照 tag 保底）/ 使用远端（reset --hard）。 */
export async function resolveConflict(
  keep: "local" | "remote",
): Promise<{ ok: boolean; error?: string }> {
  const branch = (await git(["rev-parse", "--abbrev-ref", "HEAD"])).stdout.trim() || "main";
  if (keep === "local") {
    await createSnapshot("pre-force-push");
    const { url, pat } = remoteWithCredential();
    if (!url) return { ok: false, error: "no remote" };
    const push = await gitAuthed(["push", "-u", url, `+HEAD:${branch}`], pat);
    return push.code === 0 ? { ok: true } : { ok: false, error: push.stderr.slice(0, 200) };
  }
  await createSnapshot("pre-reset-remote");
  const { url, pat } = remoteWithCredential();
  if (!url) return { ok: false, error: "no remote" };
  const fetch = await gitAuthed(["fetch", url, branch], pat);
  if (fetch.code !== 0) return { ok: false, error: fetch.stderr.slice(0, 200) };
  const reset = await git(["reset", "--hard", "FETCH_HEAD"]);
  if (reset.code !== 0) return { ok: false, error: reset.stderr.slice(0, 200) };
  muteSelfWrites();
  reindexFromMetadata();
  return { ok: true };
}

export function setAutoBackup(enabled: boolean) {
  updateSettings({ SKILLS_AUTO_BACKUP: enabled ? "1" : "0" });
}

/** 体积报告：仓库总大小 + 超过 100MB 的技能列表。 */
export function sizeReport(): { totalBytes: number; oversized: { id: string; bytes: number }[] } {
  const central = getCentralRepoDir();
  const total = dirSizeBytes(central);
  const oversized: { id: string; bytes: number }[] = [];
  try {
    for (const e of readdirSync(central, { withFileTypes: true })) {
      if (!e.isDirectory() || e.name.startsWith(".")) continue;
      const bytes = dirSizeBytes(join(central, e.name));
      if (bytes > SKILL_SIZE_LIMIT_BYTES) oversized.push({ id: e.name, bytes });
    }
  } catch {}
  return { totalBytes: total, oversized };
}

// ---------------------------------------------------------------------------
// 自动备份：中央库外部变更 → 尾去抖 120s → commit + push（失败指数退避）。
// ---------------------------------------------------------------------------

let autoTimer: ReturnType<typeof setTimeout> | null = null;
let retryTimer: ReturnType<typeof setTimeout> | null = null;
let autoBackupOff: (() => void) | null = null;
let failures = 0;
let running = false;

function scheduleAutoBackup() {
  if (getSetting("SKILLS_AUTO_BACKUP") !== "1") return;
  if (autoTimer) clearTimeout(autoTimer);
  autoTimer = setTimeout(() => {
    autoTimer = null;
    void runAutoBackup();
  }, 120_000);
}

async function runAutoBackup() {
  if (running) return;
  running = true;
  try {
    const commit = await backupCommit("auto backup");
    if (!commit.ok) throw new Error(commit.error);
    if (getSetting("SKILLS_GIT_REMOTE")) {
      const push = await backupPush();
      if (!push.ok && push.error === "SYNC_CONFLICT") {
        // 自动模式保守处理：拉取合并一次，再失败就留给用户手动处理。
        try {
          await backupPull();
        } catch {}
      } else if (!push.ok) {
        throw new Error(push.error);
      }
    }
    failures = 0;
  } catch {
    failures++;
  } finally {
    running = false;
    if (failures > 0) {
      // 指数退避：2^failures 分钟后重试（上限 60 分钟）。
      const delay = Math.min(2 ** failures, 60) * 60_000;
      if (retryTimer) clearTimeout(retryTimer);
      retryTimer = setTimeout(() => {
        retryTimer = null;
        void runAutoBackup();
      }, delay);
    }
  }
}

/** 启动自动备份监听（应用启动时调用一次）。 */
export function startAutoBackup() {
  if (autoBackupOff) autoBackupOff();
  autoBackupOff = onCentralChanged(() => scheduleAutoBackup());
}

export function stopAutoBackup() {
  if (autoTimer) {
    clearTimeout(autoTimer);
    autoTimer = null;
  }
  if (retryTimer) {
    clearTimeout(retryTimer);
    retryTimer = null;
  }
  if (autoBackupOff) {
    autoBackupOff();
    autoBackupOff = null;
  }
}

export function appendBackupLog(line: string) {
  try {
    mkdirSync(join(getCentralRepoDir(), ".yanzhiti-desk"), { recursive: true });
    appendFileSync(
      join(getCentralRepoDir(), ".yanzhiti-desk", "backup.log"),
      `${new Date().toISOString()} ${line}\n`,
    );
  } catch {}
}
