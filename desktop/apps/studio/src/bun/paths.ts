import { createHash } from "crypto";
import { homedir } from "os";
import { basename, dirname, join, resolve, sep } from "path";
import { readFileSync, statSync } from "fs";

const APP_IDENTIFIER = "com.xze.yanzhitidesk";
const FALLBACK_CHANNEL = "dev";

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
 * 打包应用的 userData 目录 = `<appData>/<identifier>/<channel>`，与 electrobun
 * `Utils.paths.userData` 同一规则（读 bundle 内的 `../Resources/version.json`）。
 *
 * 这里不 import electrobun，而是自己按同规则解析 —— `electrobun/bun` 模块
 * 求值会产生副作用（拉起 dev server / 读 version.json），会让独立进程
 * （`yanzhiti` CLI）在只打算复用数据层时被污染。
 */
export function getUserDataDir(): string {
  let identifier = APP_IDENTIFIER;
  let channel = FALLBACK_CHANNEL;
  try {
    const raw = readFileSync(join("..", "Resources", "version.json"), "utf8");
    const parsed = JSON.parse(raw) as { identifier?: unknown; channel?: unknown };
    if (typeof parsed.identifier === "string" && parsed.identifier) identifier = parsed.identifier;
    if (typeof parsed.channel === "string" && parsed.channel) channel = parsed.channel;
  } catch {
    // 源码 / 未打包环境：无 version.json，用默认值（打包应用固定存在该文件）
  }
  return join(getAppDataDir(), identifier, channel);
}

/**
 * 打包应用的版本号：bundle 内 `Resources/version.json` 的 version。
 *
 * 源码 / 未打包环境没有该文件，返回 null（调用方回落到运行时 updateState）。
 * dev 通道的自动更新是关闭的，`updateState.currentVersion` 会停在占位值
 * "0.0.0"，所以「关于」/账号面板要展示真实版本时必须读这里。
 */
export function getBundleVersion(): string | null {
  try {
    const raw = readFileSync(join("..", "Resources", "version.json"), "utf8");
    const parsed = JSON.parse(raw) as { version?: unknown };
    return typeof parsed.version === "string" && parsed.version ? parsed.version : null;
  } catch {
    return null;
  }
}

/**
 * 当前版本（bundle）的构建/安装时间：version.json 的修改时间。
 *
 * electrobun 打包时写入该文件，更新安装时整体替换 Resources 目录，所以
 * mtime 既是构建日期、也是这个版本落到本机的时间（「关于」页的安装日期）。
 * 源码 / 未打包环境没有该文件，返回 null（UI 据此隐藏该行）。
 */
export function getBundleBuildDateMs(): number | null {
  try {
    return statSync(join("..", "Resources", "version.json")).mtimeMs;
  } catch {
    return null;
  }
}

/**
 * 解析应用数据目录下的路径。
 *
 * `YANZHITI_DATA_DIR` 直接短路 —— 独立进程（`yanzhiti` CLI）靠它把数据层指向
 * 打包应用的 userData，避免触碰 electrobun。
 */
export function getDataDir(...parts: string[]): string {
  const base = process.env.YANZHITI_DATA_DIR ?? getUserDataDir();
  return parts.length ? join(base, ...parts) : base;
}

/**
 * CLI ↔ 应用的控制 socket 路径。`yanzhiti` CLI 复用同一条规则定位（见
 * `src/cli/data-dir.ts`），`YANZHITI_CONTROL_SOCKET` 用于开发环境覆盖。
 */
export function controlSocketPath(): string {
  return process.env.YANZHITI_CONTROL_SOCKET ?? join(getDataDir(), "yanzhiti-desk05-control.sock");
}

/**
 * 控制 socket 的全部候选路径：主路径 → .alt → .alt2 … .alt8。
 * startControlServer 依次尝试绑定，谁先成功用谁；watchdog（独立进程）、
 * 更新收敛和 CLI 必须用同一序列探测，否则主进程绑在 .alt 时会被误判为崩溃。
 */
export const CONTROL_SOCKET_SUFFIXES = [
  "",
  ".alt",
  ".alt2",
  ".alt3",
  ".alt4",
  ".alt5",
  ".alt6",
  ".alt7",
  ".alt8",
];

/** 与 startControlServer 绑定顺序一致的全部候选路径。 */
export function controlSocketCandidates(): string[] {
  const base = controlSocketPath();
  return CONTROL_SOCKET_SUFFIXES.map((suffix) => base + suffix);
}

/**
 * Windows 上 Node.js 无法连接 Bun 的 AF_UNIX reparse point（stat/connect 均 EACCES），
 * 控制服务器因此在 Windows 额外开一条 127.0.0.1 TCP 回环通道，端口号写入此文件
 * 供外部进程（OpenMausBot 等 Node 运行时）发现。POSIX 上不走此通道。
 */
export function controlTcpPortPath(): string {
  return join(getDataDir(), "control-tcp-port");
}

/**
 * TCP 回环通道的鉴权 token 文件：TCP 端口本机任意进程可达（不像 Unix socket 有
 * 0600 文件权限兜底），所以每次启动生成随机 token 写入数据目录，请求必须携带
 * `x-yanzhiti-control-token` 头才放行。消费端读同一目录下的本文件即可。
 */
export function controlTcpTokenPath(): string {
  return join(getDataDir(), "control-tcp-token");
}

/**
 * Windows 文件系统大小写不敏感：参与「放行还是拦截」判定的路径比较前统一小写，
 * 其他平台原样返回。
 *
 * `C:\Data\stable` 与 `c:\data\stable` 在 NTFS 上是同一个目录 —— 凭据黑名单、
 * 数据目录拦截、工作区边界、更新载荷校验这些安全检查若直接做字符串前缀比较，
 * 大小写变体就能绕过去，正是"看起来拦住了其实没拦住"的那类漏洞。误判方向
 * 也检查过：归一化只会把「同目录的不同写法」归并，不会把真实不同的两个目录
 * 当成同一个（NTFS 上本来就不存在）。
 */
export function pathCaseFold(p: string): string {
  return process.platform === "win32" ? p.toLowerCase() : p;
}

/**
 * 这个路径是不是本应用的数据目录（或其标识目录）里的东西？
 *
 * 两处要用它做拦截：Agent 的凭据路径黑名单（设置表里存着全部云端 API Key）
 * 与沙箱的凭据清单。判断规则收在这里一处 —— 两个调用方各写一遍迟早会走偏，
 * 而"看起来拦住了其实没拦住"是这类检查最坏的失败方式。
 *
 * "像我们自己的目录"这层条件是必须的：`YANZHITI_DATA_DIR` 可以被指向任意目录
 * （测试隔离、`yanzhiti` CLI 都会这么干），不看标识就把它的父目录也算成凭据目录，
 * 会把整片临时目录变成禁区 —— 工作区里正常的文件读写会被误报成"访问凭据路径"。
 */
export function isYanzhitiDataPath(target: string): boolean {
  try {
    const resolved = pathCaseFold(resolve(target));
    const dataDir = pathCaseFold(resolve(getDataDir()));
    const identifier = basename(dirname(resolve(getDataDir())));
    const ours = identifier === APP_IDENTIFIER || identifier.startsWith("yanzhiti-desk");
    const hits = (root: string) => {
      const folded = pathCaseFold(resolve(root));
      return resolved === folded || resolved.startsWith(folded + sep);
    };
    // 数据目录本身无条件算（即使它是被 YANZHITI_DATA_DIR 指过去的临时目录 ——
    // 那里的设置表确实有密钥）；标识目录只在它确实像我们的标识时才一起算。
    return hits(dataDir) || (ours && hits(dirname(resolve(getDataDir()))));
  } catch {
    return false;
  }
}

/**
 * Work2Skill 录制文件存储目录。
 */
export function getRecordingsDir(): string {
  return getDataDir("recordings");
}

/**
 * 文件挂载目录：拖拽进灵动岛的文件复制到这里，Agent 通过 /mounts/ 前缀直接读取。
 *
 * 每个挂载项是一个子目录 `<mountId>/`，内含原文件 + `.meta.json` 元数据。
 * 该目录自动加入 Agent 的 authorizedFolders，无需额外授权即可读取。
 */
export function getMountsDir(): string {
  return getDataDir("mounts");
}
const ACCOUNT_ID_RE = /^[a-zA-Z0-9_-]{1,64}$/;
const GUEST_ACCOUNT_ID = "guest";
export const DEVICE_DB_FILENAME = "yanzhiti-desk-device.db";
const ACCOUNT_DB_FILENAME = "yanzhiti-desk.db";

export function validateAccountId(id: string): void {
  if (!ACCOUNT_ID_RE.test(id)) {
    throw new Error(`invalid account id: ${JSON.stringify(id)}`);
  }
  if (id.includes("..") || id.includes(sep)) {
    throw new Error(`account id contains path traversal: ${JSON.stringify(id)}`);
  }
}

export function hashAccountId(sub: string): string {
  const h = createHash("sha1").update(sub).digest("hex");
  return `acc_${h.slice(0, 16)}`;
}

export function getAccountsRoot(): string {
  return getDataDir("accounts");
}

export function getAccountDir(accountId: string): string {
  validateAccountId(accountId);
  return join(getAccountsRoot(), accountId);
}

export function getAccountDataDir(accountId: string): string {
  return join(getAccountDir(accountId), "data");
}

export function getAccountDbPath(accountId: string): string {
  return join(getAccountDir(accountId), ACCOUNT_DB_FILENAME);
}

export function getAccountImagesDir(accountId: string): string {
  return join(getAccountDataDir(accountId), "images");
}

export function getDeviceDbPath(): string {
  return getDataDir(DEVICE_DB_FILENAME);
}

export function getGuestAccountId(): string {
  return GUEST_ACCOUNT_ID;
}
