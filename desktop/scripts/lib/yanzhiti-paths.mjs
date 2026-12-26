// 跨平台定位 YANZHITI DESK 的控制 socket 与数据库，供根目录 scripts/ 下的
// 调试脚本复用。这些 .mjs 脚本不能直接 import src/ 下的 TS 模块，探测规则与
// apps/studio/src/cli/data-dir.ts 保持一致（channel 候选 + 真 ping），并额外
// 覆盖 dev 构建目录（build/<env>-<os>-<arch>/<app>-<bundle>/bin/<dataDir>）——
// 从源码 `bun run dev` 起的实例数据目录在 build/ 下，不在用户数据目录里。
import { existsSync, readdirSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const APP_IDENTIFIER = "com.xze.yanzhitidesk";
const APP_NAME = "YANZHITI";
// 当前主进程写的是 desk05 名（apps/studio/src/bun/paths.ts controlSocketPath）；
// 旧名保留兼容历史实例/构建目录。名字漂移过一次导致调试脚本永远发现不了运行中的
// 实例（resolveControlSocket 恒 null），新增通道改名时两处都要同步。
const SOCK_NAMES = ["yanzhiti-desk05-control.sock", "yanzhiti-desk-control.sock"];
const DB_NAME = "yanzhiti-desk.db";
const CHANNELS = ["dev", "canary", "stable"];

export function getAppDataDir() {
  const home = homedir();
  switch (process.platform) {
    case "win32":
      return process.env.LOCALAPPDATA || join(home, "AppData", "Local");
    case "linux":
      return process.env.XDG_DATA_HOME || join(home, ".local", "share");
    default:
      return join(home, "Library", "Application Support");
  }
}

function repoRoot() {
  return join(dirname(fileURLToPath(import.meta.url)), "..", "..");
}

function dbMtime(dir) {
  let mtime = 0;
  for (const file of [DB_NAME, `${DB_NAME}-wal`]) {
    try {
      mtime = Math.max(mtime, statSync(join(dir, file)).mtimeMs);
    } catch {
      // 该目录没用过
    }
  }
  return mtime;
}

// dev 构建目录：<repo>/apps/studio/build/<env>-<os>-<arch>/<app>-<bundle>/bin/<dataDir>。
// env/bundle/dataDir 都不止一种组合，直接枚举目录里真实存在的，不靠猜。
function buildDirCandidates() {
  const buildDir = join(repoRoot(), "apps", "studio", process.env.YANZHITI_BUILD_FOLDER || "build");
  // os 段与 Electrobun 构建器内部命名一致（.hutch devkit shared/naming.ts：
  // darwin → "macos"，构建目录形如 dev-macos-arm64）——写成 "mac" 永远匹配不上。
  const plat =
    process.platform === "darwin" ? "macos" : process.platform === "win32" ? "win" : "linux";
  const arch = process.arch === "arm64" ? "arm64" : "x64";
  const want = `${plat}-${arch}`;
  let envDirs = [];
  try {
    envDirs = readdirSync(buildDir).filter((d) => d.endsWith(want));
  } catch {
    // build/ 不存在（没做过本地构建）
  }
  const out = [];
  for (const envDir of envDirs) {
    for (const channel of CHANNELS) {
      const bin = join(buildDir, envDir, `${APP_NAME}-${channel}`, "bin");
      try {
        for (const entry of readdirSync(bin)) {
          const dir = join(bin, entry);
          if (SOCK_NAMES.some((n) => existsSync(join(dir, n))) || existsSync(join(dir, DB_NAME)))
            out.push(dir);
        }
      } catch {
        // 该 bundle 没有 bin/ 或不可读
      }
    }
  }
  return out;
}

export function dataDirCandidates() {
  const base = join(getAppDataDir(), APP_IDENTIFIER);
  return CHANNELS.map((ch) => join(base, ch)).concat(buildDirCandidates());
}

/** 目录下的候选 socket 路径（新旧名都试，当前名优先）。 */
function sockCandidates(dir) {
  return SOCK_NAMES.map((n) => join(dir, n));
}

// Bun 的 fetch `unix` 选项在 Windows 上同样可用（映射到对应 IPC 通道）。
export async function pingSocket(sockPath, timeoutMs = 1200) {
  if (!existsSync(sockPath)) return false;
  try {
    const res = await fetch("http://control", {
      unix: sockPath,
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cmd: "ping" }),
      signal: AbortSignal.timeout(timeoutMs),
    });
    return res.ok;
  } catch {
    return false;
  }
}

/** 正在运行的实例的控制 socket 路径；没有活实例时返回 null。 */
export async function resolveControlSocket() {
  if (process.env.YANZHITI_CONTROL_SOCKET) return process.env.YANZHITI_CONTROL_SOCKET;
  if (process.env.YANZHITI_DATA_DIR) {
    for (const sock of sockCandidates(process.env.YANZHITI_DATA_DIR)) {
      if (await pingSocket(sock)) return sock;
    }
    // 都没连上：回退当前主进程用的名字（调用方拿到后自行处理连不上）。
    return join(process.env.YANZHITI_DATA_DIR, SOCK_NAMES[0]);
  }
  const byMtime = (a, b) => dbMtime(b) - dbMtime(a);
  for (const dir of dataDirCandidates().sort(byMtime)) {
    for (const sock of sockCandidates(dir)) {
      if (await pingSocket(sock)) return sock;
    }
  }
  return null;
}

/** 最近使用过的数据库路径（不要求实例在跑）；完全没用过时返回 null。 */
export function resolveDbPath() {
  if (process.env.YANZHITI_DB_PATH) return process.env.YANZHITI_DB_PATH;
  if (process.env.YANZHITI_DATA_DIR) return join(process.env.YANZHITI_DATA_DIR, DB_NAME);
  let best = null;
  let bestMtime = -1;
  for (const dir of dataDirCandidates()) {
    const mtime = dbMtime(dir);
    if (mtime > bestMtime) {
      bestMtime = mtime;
      best = dir;
    }
  }
  return best ? join(best, DB_NAME) : null;
}
