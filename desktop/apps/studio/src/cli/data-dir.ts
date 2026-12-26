import { homedir } from "os";
import { dirname, join } from "path";
import { copyFileSync, existsSync, mkdtempSync, readFileSync, rmSync, statSync } from "fs";
import { tmpdir } from "os";
import { Database } from "bun:sqlite";

export const APP_NAME = "YANZHITI DESK";
export const APP_IDENTIFIER = "com.xze.yanzhitidesk";

type VersionInfo = { identifier: string; channel: string };

/**
 * 打包应用的安装位置候选。
 * macOS：.app bundle 在 /Applications（或 ~/Applications）。
 * Windows / Linux：安装器（NSIS / Setup）装到 `<数据根>/<identifier>/<channel>/app`
 * —— 与 electrobun 自带 Setup 的安装位置一致（见 scripts/installer/windows.nsi），
 * 可执行文件在 `app/bin/launcher(.exe)`。stable 在前：正式安装优先于 canary。
 */
const BUNDLE_CANDIDATES =
  process.platform === "win32" || process.platform === "linux"
    ? ["stable", "canary"].map((ch) => join(getAppDataDir(), APP_IDENTIFIER, ch, "app"))
    : ["/Applications/YANZHITI.app", join(homedir(), "Applications", "YANZHITI.app")];

/** 打包应用里 version.json 的位置（macOS 在 .app/Contents 下，其余在 app/Resources）。 */
function versionInfoPath(appRoot: string): string {
  return process.platform === "darwin"
    ? join(appRoot, "Contents", "Resources", "version.json")
    : join(appRoot, "Resources", "version.json");
}

/** 打包应用会写 version.json（含 identifier/channel）。 */
function findAppVersionInfo(): VersionInfo | null {
  for (const bundle of BUNDLE_CANDIDATES) {
    try {
      const p = versionInfoPath(bundle);
      if (!existsSync(p)) continue;
      const v = JSON.parse(readFileSync(p, "utf8")) as Partial<VersionInfo>;
      if (typeof v.identifier === "string" && typeof v.channel === "string") {
        return { identifier: v.identifier, channel: v.channel };
      }
    } catch {
      // try next candidate
    }
  }
  return null;
}

export function appBundlePath(): string | null {
  for (const bundle of BUNDLE_CANDIDATES) {
    if (existsSync(bundle)) return bundle;
  }
  return null;
}

/**
 * 应用根目录下可直接拉起的可执行文件（Windows / Linux 结构）。
 * macOS 没有 —— .app bundle 要用 `open` 启动，返回 null。
 */
export function launcherExecutable(appRoot: string): string | null {
  if (process.platform === "darwin") return null;
  const bin = join(appRoot, "bin", process.platform === "win32" ? "launcher.exe" : "launcher");
  return existsSync(bin) ? bin : null;
}

/** 数据目录候选：每个 channel 一份（dev / canary / stable）。 */
export type DataDirCandidate = {
  dir: string;
  /** 该目录下有控制 socket（= 大概有实例在跑，重启后可能残留）。 */
  hasSocket: boolean;
  /** yanzhiti-desk.db 的修改时间（0 = 没这个库）。越新说明最近用得越多。 */
  dbMtime: number;
};

/**
 * 从候选里挑数据目录（纯函数，便于测试）。
 *
 * 顺序：
 *   1. 有控制 socket 的目录里，库最新的那个 —— 正在运行的实例优先；
 *   2. 否则库最新的那个 —— 文档承诺的"自动探测最近用过的 channel"；
 *   3. 都没有则用默认值。
 *
 * 为什么不能只看安装包：从源码 / `build/` 里跑的 dev、canary 包不在
 * `/Applications` 下，只认安装包会**永远回落到 dev** —— 应用明明在跑，
 * `yanzhiti status` 却说"未运行"，`yanzhiti logs` 读的也是另一个 channel 的空日志。
 */
export function pickDataDir(candidates: DataDirCandidate[], fallback: string): string {
  const byMtime = (a: DataDirCandidate, b: DataDirCandidate) => b.dbMtime - a.dbMtime;
  const running = candidates.filter((c) => c.hasSocket).sort(byMtime)[0];
  if (running) return running.dir;
  const used = candidates.filter((c) => c.dbMtime > 0).sort(byMtime)[0];
  return used?.dir ?? fallback;
}

const CHANNELS = ["dev", "canary", "stable"];

/** 与主进程 `paths.ts` 的 getAppDataDir 同一规则（三个平台各一个基准目录）。 */
function getAppDataDir(): string {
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

/**
 * 按 channel 枚举候选（dev / canary / stable）。
 *
 * 三个平台都枚举 —— 只在 macOS 枚举的话，Windows/Linux 上候选恒为空，
 * `findLiveDataDir()` 永远 ping 不到运行中的实例：`yanzhiti status` 会一直报
 * 「应用未运行」，`logs` 读的也是错误目录，CLI 与应用完全失联。
 */
function channelCandidates(): DataDirCandidate[] {
  const base = join(getAppDataDir(), APP_IDENTIFIER);
  return CHANNELS.map((channel) => {
    const dir = join(base, channel);
    let dbMtime = 0;
    for (const file of ["yanzhiti-desk.db", "yanzhiti-desk.db-wal"]) {
      try {
        dbMtime = Math.max(dbMtime, statSync(join(dir, file)).mtimeMs);
      } catch {
        // 该 channel 没用过
      }
    }
    return { dir, hasSocket: existsSync(join(dir, "yanzhiti-desk05-control.sock")), dbMtime };
  });
}

/**
 * 与主进程 `paths.getDataDir` 一致的数据目录（CLI 独立进程版，**同步**）。
 *
 * 用在"还没决定要不要连应用"的地方（读库兜底、写工具配置、日志文件路径）。
 * 顺序：显式 env → 有实例迹象且库最新的 channel → 最近用过的 channel → 安装包 → dev。
 *
 * 注意：socket 文件可能是上次崩溃留下的残留，**单靠它判断不可靠** ——
 * 要连应用请用下面的 `findLiveDataDir()`（真的去 ping）。
 */
export function resolveDataDir(): string {
  const explicitDir = process.env.YANZHITI_DATA_DIR;
  if (explicitDir) return explicitDir;
  const fromChannels = pickDataDir(channelCandidates(), "");
  if (fromChannels) return fromChannels;
  // 机器上有安装包时，它的 channel 才是"这份 CLI 该指的地方"。
  // getAppDataDir 按平台给基准目录（macOS 为 ~/Library/Application Support）。
  const info = findAppVersionInfo();
  if (info) return join(getAppDataDir(), info.identifier, info.channel);
  // 源码/开发环境下的稳定回退 —— 与主进程 paths.getUserDataDir 的默认一致
  // （Windows 必须落在 %LOCALAPPDATA%，写死 macOS 路径会让 CLI 永远指向不存在的目录）。
  return join(getAppDataDir(), APP_IDENTIFIER, "dev");
}

/** ping 一个控制 socket（真的连上去，不是看文件在不在）。 */
async function pingSocket(socketPath: string, timeoutMs = 1200): Promise<boolean> {
  if (!existsSync(socketPath)) return false;
  try {
    const res = await fetch("http://control", {
      unix: socketPath,
      method: "POST",
      body: JSON.stringify({ cmd: "ping" }),
      signal: AbortSignal.timeout(timeoutMs),
    });
    return res.ok;
  } catch {
    return false;
  }
}

let liveCache: { dir: string | null; at: number } | null = null;
/** 一次 CLI 调用里可能连发几个命令，别每次都重新探测。 */
const LIVE_TTL_MS = 1500;

/**
 * 正在运行的那个实例的数据目录（**异步**：逐个候选 socket 真 ping 一遍）。
 *
 * 为什么需要它：`dev` / `canary` / `stable` 各有一份数据目录，而 CLI 可能被从
 * 源码目录调用 —— 只看安装包会永远回落到 dev，应用明明在跑却报"应用未运行"。
 * 残留的 socket 文件也骗不过 ping。
 */
export async function findLiveDataDir(): Promise<string | null> {
  // 显式指定的一律照办（用户知道自己在指哪）。
  const explicitDir = process.env.YANZHITI_DATA_DIR;
  if (explicitDir) return explicitDir;
  const explicitSock = process.env.YANZHITI_CONTROL_SOCKET;
  if (explicitSock) return dirname(explicitSock);
  if (liveCache && Date.now() - liveCache.at < LIVE_TTL_MS) return liveCache.dir;

  let result: string | null = null;
  // 库最新的先试：正在跑的实例在写 WAL，通常就是它。
  for (const candidate of channelCandidates().sort((a, b) => b.dbMtime - a.dbMtime)) {
    if (await pingSocket(join(candidate.dir, "yanzhiti-desk05-control.sock"))) {
      result = candidate.dir;
      break;
    }
  }
  liveCache = { dir: result, at: Date.now() };
  return result;
}

/** 能连上的控制 socket 路径；没有活着的实例时返回 null。 */
export async function resolveControlSocket(): Promise<string | null> {
  const explicitSock = process.env.YANZHITI_CONTROL_SOCKET;
  if (explicitSock) return explicitSock;
  const live = await findLiveDataDir();
  return live ? join(live, "yanzhiti-desk05-control.sock") : null;
}

/** 与主进程 `paths.controlSocketPath` 相同的 socket 路径。 */
export function controlSocketPath(): string {
  return (
    process.env.YANZHITI_CONTROL_SOCKET ?? join(resolveDataDir(), "yanzhiti-desk05-control.sock")
  );
}

/** 仓库根 package.json 的版本（CLI 以源码方式运行时读取）。 */
export function rootVersion(): string | null {
  const candidates = [
    join(import.meta.dir, "..", "..", "..", "..", "package.json"),
    join(import.meta.dir, "..", "..", "package.json"),
  ];
  for (const p of candidates) {
    try {
      if (!existsSync(p)) continue;
      const pkg = JSON.parse(readFileSync(p, "utf8")) as { version?: unknown };
      if (typeof pkg.version === "string" && pkg.version) return pkg.version;
    } catch {
      // try next
    }
  }
  return null;
}

// ---------------------------------------------------------------------------
// 离线兜底读哪个库
// ---------------------------------------------------------------------------

/** 账号库路径规则（与主进程 `paths.getAccountDbPath` 一致）。 */
export function accountDbPath(dataDir: string, accountId: string): string {
  return join(dataDir, "accounts", accountId, "yanzhiti-desk.db");
}

/** accountId 只允许这个形态（guest / acc_<hex>），防路径穿越。 */
const ACCOUNT_ID_PATTERN = /^[A-Za-z0-9_-]{1,64}$/;

/**
 * 应用未运行时 CLI 兜底该读的库：**活动账号库**，不是 dataDir 根部的 yanzhiti-desk.db。
 *
 * 账号架构之后，应用的数据层绑定在 `accounts/<accountId>/yanzhiti-desk.db`，
 * 根部那份是账号架构之前的遗留主库，数据早已停更 —— CLI 指过去只会读到旧数据。
 *
 * 账号的落点与登录状态有关（登录功能尚未上线，绝大多数用户都是 guest）：
 * - 登录/切换过账号：设备库 `app_state.ACTIVE_ACCOUNT_ID` 记录当前账号；
 * - 全新安装从未登录：应用顶层直接绑 guest 库，**不写 app_state**；
 * - 打开账号库失败：回落 guest 并回写 app_state。
 * 所以解析顺序：设备库记录的账号（且库文件存在）→ guest 库（文件存在）→ 遗留主库。
 * 任何异常（无设备库 / 旧表结构 / accountId 非法）都沿这个顺序安全退回。
 */
export function resolveOfflineDbPath(dataDir: string): string {
  const legacyPath = join(dataDir, "yanzhiti-desk.db");
  const deviceDbPath = join(dataDir, "yanzhiti-desk-device.db");
  if (!existsSync(deviceDbPath)) return legacyPath;

  const guestDb = accountDbPath(dataDir, "guest");
  let accountId: string | null = null;
  let snapshotDir: string | null = null;
  try {
    // 设备库是 WAL 模式且应用可能在写：只读直开可能报 SQLITE_IOERR_TRUNCATE，
    // 拷一份快照（db + wal + shm）再读，顺带做到对运行中的实例零干扰。
    snapshotDir = mkdtempSync(join(tmpdir(), "yanzhiti-cli-snap-"));
    for (const suf of ["", "-wal", "-shm"]) {
      try {
        copyFileSync(deviceDbPath + suf, join(snapshotDir, "snap.db" + suf));
      } catch {
        // wal / shm 可能不存在
      }
    }
    const device = new Database(join(snapshotDir, "snap.db"));
    try {
      const row = device
        .query("SELECT value FROM app_state WHERE key = 'ACTIVE_ACCOUNT_ID'")
        .get() as { value?: string } | null;
      accountId = row?.value?.trim() ?? null;
    } finally {
      device.close();
    }
  } catch {
    return existsSync(guestDb) ? guestDb : legacyPath;
  } finally {
    if (snapshotDir) {
      try {
        rmSync(snapshotDir, { recursive: true, force: true });
      } catch {
        // 快照清理失败不影响结果
      }
    }
  }

  if (accountId && ACCOUNT_ID_PATTERN.test(accountId)) {
    const accountDb = accountDbPath(dataDir, accountId);
    if (existsSync(accountDb)) return accountDb;
  }
  // 没登录过的全新安装：应用绑的是 guest 库但 app_state 里没有记录。
  if (existsSync(guestDb)) return guestDb;
  return legacyPath;
}
