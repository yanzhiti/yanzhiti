/**
 * 知识库文件夹挂载 — 安全过滤 + 预扫描。
 *
 * 设计参考智谱清言（ChatGLM 桌面版）mount/scanner.js，适配本地 RAG 场景：
 * - 敏感文件（.env / 私钥 / 密码库 / credentials）绝不入索引 —— 等于把钥匙给 AI 看；
 * - 音视频屏蔽：本地 RAG 的摄取管道不支持，白占扫描时间与配额；
 * - 系统目录 / 主目录本身拒绝挂载：扫了 Windows 系统目录可能出权限错误甚至卡死；
 * - 限额扫描：防止不小心挂了个百万文件的巨型目录（node_modules 嵌套等）。
 */
import { readdirSync, realpathSync, statSync } from "fs";
import { homedir } from "os";
import path from "path";

// ---------------------------------------------------------------------------
// 敏感文件：文件名命中即拒绝入索引（大小写不敏感）
// ---------------------------------------------------------------------------

/** 私钥 / 证书 / 密码库 / 凭据文件的文件名模式（glob 语义，对 basename 匹配）。 */
const SENSITIVE_FILE_PATTERNS = [
  ".env",
  ".env.*",
  "*.pem",
  "*.key",
  "*.p12",
  "*.pfx",
  "id_rsa",
  "id_rsa.*",
  "id_ed25519",
  "id_ed25519.*",
  "id_ecdsa",
  "id_dsa",
  "*.kdbx", // KeePass 密码库
  "keychain*",
  "credentials*",
  "secrets*",
  "*.keystore",
  "*.jks",
];

/** 音视频扩展名：摄取管道不支持，挂载扫描时直接跳过。 */
const BLOCKED_MEDIA_RE =
  /\.(mp4|m4v|mov|avi|wmv|flv|webm|mkv|3gp|mpg|mpeg|mp3|m4a|aac|wav|flac|ogg|opus|wma|aiff|mid|midi)$/i;

/** 可摄取的文本 / 文档扩展名白名单（与 knowledge.ts 的 KB_FOLDER_FILE_RE 一致）。 */
const INGESTIBLE_FILE_RE =
  /\.(txt|md|markdown|json|csv|tsv|log|xml|yml|yaml|html?|htm|pdf|png|jpg|jpeg|webp|tiff|bmp|heic|heif)$/i;

/** 挂载扫描时忽略的目录名（与 knowledge.ts 的 KB_FOLDER_IGNORED_DIRS 对齐 + 补充）。 */
const IGNORE_DIR_NAMES = new Set([
  "node_modules",
  ".git",
  ".svn",
  ".hg",
  ".next",
  ".nuxt",
  ".turbo",
  "dist",
  "build",
  "out",
  "coverage",
  ".venv",
  "venv",
  "__pycache__",
  ".idea",
  ".vscode",
  ".cache",
  ".DS_Store",
]);

// ---------------------------------------------------------------------------
// 路径安全：拒绝挂载系统目录 / 主目录本身
// ---------------------------------------------------------------------------

/** Windows 系统目录前缀（不区分大小写）。 */
const WIN_SYSTEM_DIRS = [
  "c:\\windows",
  "c:\\program files",
  "c:\\program files (x86)",
  "c:\\programdata",
];

/** Unix 系统目录。 */
const UNIX_SYSTEM_DIRS = [
  "/etc",
  "/var",
  "/usr",
  "/bin",
  "/sbin",
  "/boot",
  "/sys",
  "/proc",
  "/dev",
];

/**
 * darwin 系统目录（realpath 形式）：macOS 下 /etc /var /usr /tmp 都是指向
 * /private/* 的符号链接，isSensitivePath 会先把输入归一化成真实路径，
 * 因此必须按真实前缀成套补全，否则 /private/etc 会逃过校验。
 */
const DARWIN_SYSTEM_DIRS = ["/private/etc", "/private/usr", "/private/var", "/private/tmp"];

/**
 * darwin 下 OS 管理的 per-user 临时区（os.tmpdir() 返回 /var/folders/...，
 * realpath 后落在这里），显式豁免挂载；只豁免该子前缀，
 * /private/var 其余部分（db、log 等）仍然拦截。
 */
const DARWIN_TMPDIR_EXEMPT = "/private/var/folders";

/** 主目录下的敏感子目录（即使不是系统目录也不该扫）。 */
const HOME_SENSITIVE_DIRS = [".ssh", ".aws", ".gnupg", ".config"];

/**
 * 路径归一化：优先 realpathSync 解析符号链接（macOS 的 /var /etc /tmp 是
 * /private/* 的符号链接，不解析会误判敏感前缀）。
 *
 * 输入不存在时不能只用 path.resolve 回退：未解析的 /var/... 形式会重新命中
 * 基础清单的 /var 前缀（如给 os.tmpdir() 下不存在的子目录判定时会误拦）。
 * 因此向上找最深的已存在祖先做 realpath，再把不存在的尾部原样拼回；
 * 连祖先都不存在（一路到根）才退回纯 path.resolve。
 */
function normalizeRealPath(input: string): string {
  try {
    return realpathSync(input);
  } catch {
    const resolved = path.resolve(input);
    let dir = resolved;
    const tail: string[] = [];
    for (;;) {
      const parent = path.dirname(dir);
      if (parent === dir) return resolved; // 已到文件系统根，只能原样返回
      tail.unshift(path.basename(dir));
      dir = parent;
      try {
        return path.join(realpathSync(dir), ...tail);
      } catch {
        // 祖先也不存在，继续向上
      }
    }
  }
}

/**
 * 判断路径是否禁止挂载：
 * - 系统目录本身或其子目录；
 * - 用户主目录本身（太大了）；
 * - 主目录下的敏感子目录（.ssh / .aws / .gnupg / .config）。
 */
export function isSensitivePath(absPath: string): boolean {
  const resolved = normalizeRealPath(absPath).toLowerCase();
  const home = homedir().toLowerCase();

  // 主目录本身
  if (resolved === home) return true;

  // 主目录下的敏感子目录
  for (const sub of HOME_SENSITIVE_DIRS) {
    if (resolved === path.join(home, sub) || resolved.startsWith(path.join(home, sub) + path.sep)) {
      return true;
    }
  }

  if (process.platform === "win32") {
    for (const sys of WIN_SYSTEM_DIRS) {
      if (resolved === sys || resolved.startsWith(sys + "\\")) return true;
    }
  } else {
    // darwin：先放行 OS 管理的 per-user 临时区（只豁免该子前缀），
    // 再按「基础清单 + realpath 形式清单」拦截系统目录
    if (process.platform === "darwin") {
      if (resolved === DARWIN_TMPDIR_EXEMPT || resolved.startsWith(DARWIN_TMPDIR_EXEMPT + "/")) {
        return false;
      }
    }
    const sysDirs =
      process.platform === "darwin" ? [...UNIX_SYSTEM_DIRS, ...DARWIN_SYSTEM_DIRS] : UNIX_SYSTEM_DIRS;
    for (const sys of sysDirs) {
      if (resolved === sys || resolved.startsWith(sys + "/")) return true;
    }
  }
  return false;
}

// ---------------------------------------------------------------------------
// 文件名过滤
// ---------------------------------------------------------------------------

/** glob → RegExp（仅支持 * 和 . 字面量，够用且安全）。 */
function globToRe(pattern: string): RegExp {
  const escaped = pattern.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*");
  return new RegExp(`^${escaped}$`, "i");
}

const SENSITIVE_RES = SENSITIVE_FILE_PATTERNS.map(globToRe);

/** 文件名是否命中敏感模式（.env / 私钥 / 密码库 / 凭据）。 */
export function isSensitiveFile(basename: string): boolean {
  return SENSITIVE_RES.some((re) => re.test(basename));
}

/** 文件名是否为被屏蔽的音视频。 */
export function isBlockedMediaFile(basename: string): boolean {
  return BLOCKED_MEDIA_RE.test(basename);
}

/** 文件名是否可摄取（白名单扩展名 + 非敏感 + 非音视频）。 */
export function shouldIngestFile(basename: string): boolean {
  if (isSensitiveFile(basename)) return false;
  if (isBlockedMediaFile(basename)) return false;
  return INGESTIBLE_FILE_RE.test(basename);
}

// ---------------------------------------------------------------------------
// 限额预扫描
// ---------------------------------------------------------------------------

export const SCAN_MAX_DEPTH = 6;
export const SCAN_MAX_FILES = 10_000;
export const SCAN_MAX_MS = 5_000;
export const SCAN_MAX_FILE_SIZE = 200 * 1024 * 1024; // 200MB

export type ScanResult = {
  /** 可摄取的文件绝对路径列表。 */
  files: string[];
  /** 因扩展名不在白名单而跳过的文件数。 */
  skipped: number;
  /** 因敏感模式命中而拦截的文件数。 */
  blocked: number;
  /** 音视频跳过数。 */
  media: number;
  /** 超过 200MB 的文件数。 */
  oversized: number;
  /** 因达到 maxFiles 上限而截断。 */
  truncated: boolean;
  /** 因达到 maxScanMs 超时而中止。 */
  timedOut: boolean;
};

/**
 * 限额预扫描一个目录：递归收集可摄取文件，安全过滤 + 配额控制。
 *
 * 超时 / 截断时仍返回已收集的部分（truncated / timedOut 标记让调用方决定是否拒绝）。
 */
export function scanFolder(
  dirPath: string,
  opts: { maxDepth?: number; maxFiles?: number; maxScanMs?: number; maxFileSize?: number } = {},
): ScanResult {
  const maxDepth = opts.maxDepth ?? SCAN_MAX_DEPTH;
  const maxFiles = opts.maxFiles ?? SCAN_MAX_FILES;
  const maxScanMs = opts.maxScanMs ?? SCAN_MAX_MS;
  const maxFileSize = opts.maxFileSize ?? SCAN_MAX_FILE_SIZE;
  const deadline = Date.now() + maxScanMs;

  const result: ScanResult = {
    files: [],
    skipped: 0,
    blocked: 0,
    media: 0,
    oversized: 0,
    truncated: false,
    timedOut: false,
  };

  const walk = (dir: string, depth: number) => {
    if (result.timedOut) return;
    if (Date.now() > deadline) {
      result.timedOut = true;
      return;
    }
    if (depth > maxDepth) return;
    let entries;
    try {
      entries = readdirSync(dir, { withFileTypes: true });
    } catch {
      return; // 无权限 / 已删除
    }
    for (const entry of entries) {
      if (result.timedOut) return;
      // dotfile / 忽略目录
      if (entry.name.startsWith(".") || IGNORE_DIR_NAMES.has(entry.name)) continue;
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(full, depth + 1);
      } else if (entry.isFile()) {
        if (result.files.length >= maxFiles) {
          result.truncated = true;
          continue;
        }
        if (isSensitiveFile(entry.name)) {
          result.blocked++;
          continue;
        }
        if (isBlockedMediaFile(entry.name)) {
          result.media++;
          continue;
        }
        if (!INGESTIBLE_FILE_RE.test(entry.name)) {
          result.skipped++;
          continue;
        }
        try {
          const st = statSync(full);
          if (st.size > maxFileSize) {
            result.oversized++;
            continue;
          }
        } catch {
          continue; // 文件在扫描瞬间被删
        }
        result.files.push(full);
      }
    }
  };

  walk(dirPath, 0);
  return result;
}
