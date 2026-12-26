/**
 * 文件挂载核心逻辑。
 *
 * 用户拖拽文件进入灵动岛后，文件被复制到 `<userData>/mounts/<mountId>/` 目录，
 * Agent 通过 `read_file("/mounts/<mountId>/<filename>")` 直接读取，无需额外授权。
 *
 * 同名文件通过 mountId 命名空间隔离；相同内容通过 SHA-256 去重复用。
 */

import { createHash } from "crypto";
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  statSync,
  writeFileSync,
} from "fs";
import { basename, join, resolve, sep } from "path";
import { logEvent } from "./app-log";
import { getMountsDir } from "./paths";

/** 挂载项的元数据（写入 `.meta.json`）。 */
export type MountMeta = {
  mountId: string;
  originalName: string;
  originalPath: string;
  size: number;
  sha256: string;
  mountedAt: number;
};

/** 挂载项的运行时信息（供 UI / 快照使用）。 */
export type MountInfo = {
  mountId: string;
  name: string;
  size: number;
  type: string;
  originalPath: string;
  mountedAt: number;
  /** Agent 读取用的虚拟路径：/mounts/<mountId>/<filename> */
  virtualPath: string;
};

type MountListener = () => void;
const listeners = new Set<MountListener>();

function notifyListeners(): void {
  for (const fn of listeners) {
    try {
      fn();
    } catch {
      // ignore
    }
  }
}

export function onMountsChanged(fn: MountListener): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function generateMountId(): string {
  return `m_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
}

function sha256OfFile(filePath: string): string {
  const buf = readFileSync(filePath);
  return createHash("sha256").update(buf).digest("hex");
}

function inferFileType(fileName: string): string {
  const ext = fileName.includes(".") ? fileName.split(".").pop()!.toLowerCase() : "";
  const map: Record<string, string> = {
    pdf: "pdf",
    doc: "doc",
    docx: "docx",
    txt: "txt",
    md: "md",
    xlsx: "xlsx",
    xls: "xls",
    csv: "csv",
    png: "png",
    jpg: "jpg",
    jpeg: "jpeg",
    gif: "gif",
    webp: "webp",
    svg: "svg",
    json: "json",
    xml: "xml",
    yaml: "yaml",
    yml: "yaml",
    ts: "ts",
    tsx: "tsx",
    js: "js",
    jsx: "jsx",
    py: "py",
    go: "go",
    rs: "rs",
    java: "java",
    c: "c",
    cpp: "cpp",
    h: "h",
    zip: "zip",
    tar: "tar",
    gz: "gz",
    rar: "rar",
    mp3: "mp3",
    mp4: "mp4",
    wav: "wav",
    avi: "avi",
  };
  return map[ext] ?? ext ?? "file";
}

function readMeta(metaPath: string): MountMeta | null {
  try {
    const raw = readFileSync(metaPath, "utf8");
    return JSON.parse(raw) as MountMeta;
  } catch {
    return null;
  }
}

function metaToInfo(meta: MountMeta): MountInfo {
  return {
    mountId: meta.mountId,
    name: meta.originalName,
    size: meta.size,
    type: inferFileType(meta.originalName),
    originalPath: meta.originalPath,
    mountedAt: meta.mountedAt,
    virtualPath: `/mounts/${meta.mountId}/${meta.originalName}`,
  };
}

/**
 * 挂载一个文件：复制到 mounts 目录，写元数据。
 *
 * SHA-256 去重：如果已有挂载项的哈希相同，复用那个 mountId，不重复复制。
 * 返回挂载信息（可能是新建的，也可能是复用的）。
 */
export function mountFile(filePath: string): MountInfo {
  const absPath = resolve(filePath);
  if (!existsSync(absPath)) {
    throw new Error(`文件不存在: ${absPath}`);
  }

  const stat = statSync(absPath);
  if (!stat.isFile()) {
    throw new Error(`不是文件: ${absPath}`);
  }

  const sha256 = sha256OfFile(absPath);
  const mountsDir = getMountsDir();

  // 去重：扫描已有挂载项的 meta，匹配哈希
  try {
    if (existsSync(mountsDir)) {
      for (const entry of readdirSync(mountsDir)) {
        const metaPath = join(mountsDir, entry, ".meta.json");
        const meta = readMeta(metaPath);
        if (meta && meta.sha256 === sha256) {
          logEvent({
            level: "info",
            source: "app",
            event: "file_mount.dedup",
            message: `文件 ${basename(absPath)} 内容匹配已有挂载 ${meta.mountId}，复用`,
            detail: { mountId: meta.mountId, sha256: sha256.slice(0, 16) },
          });
          return metaToInfo(meta);
        }
      }
    }
  } catch {
    // 扫描失败不阻断挂载，继续走新建路径
  }

  const mountId = generateMountId();
  const mountDir = join(mountsDir, mountId);
  mkdirSync(mountDir, { recursive: true });

  const fileName = basename(absPath);
  const destPath = join(mountDir, fileName);
  copyFileSync(absPath, destPath);

  const meta: MountMeta = {
    mountId,
    originalName: fileName,
    originalPath: absPath,
    size: stat.size,
    sha256,
    mountedAt: Date.now(),
  };
  writeFileSync(join(mountDir, ".meta.json"), JSON.stringify(meta, null, 2));

  logEvent({
    level: "info",
    source: "app",
    event: "file_mount.mounted",
    message: `已挂载文件 ${fileName} → ${mountId}`,
    detail: { mountId, originalPath: absPath, size: stat.size },
  });

  notifyListeners();
  return metaToInfo(meta);
}

/** 卸载一个挂载项：删除其目录（文件 + 元数据）。 */
export function unmountFile(mountId: string): boolean {
  const mountDir = join(getMountsDir(), mountId);
  if (!existsSync(mountDir)) return false;

  try {
    rmSync(mountDir, { recursive: true, force: true });
    logEvent({
      level: "info",
      source: "app",
      event: "file_mount.unmounted",
      message: `已卸载挂载 ${mountId}`,
      detail: { mountId },
    });
    notifyListeners();
    return true;
  } catch (e) {
    logEvent({
      level: "error",
      source: "app",
      event: "file_mount.unmount_error",
      message: `卸载挂载 ${mountId} 失败: ${String(e)}`,
      detail: { mountId, error: String(e) },
    });
    return false;
  }
}

/** 清空所有挂载项。 */
export function clearMounts(): number {
  const mountsDir = getMountsDir();
  if (!existsSync(mountsDir)) return 0;

  let count = 0;
  try {
    for (const entry of readdirSync(mountsDir)) {
      const entryPath = join(mountsDir, entry);
      try {
        rmSync(entryPath, { recursive: true, force: true });
        count++;
      } catch {
        // 单项失败不阻断其余清理
      }
    }
    logEvent({
      level: "info",
      source: "app",
      event: "file_mount.cleared",
      message: `已清空 ${count} 个挂载项`,
      detail: { count },
    });
    notifyListeners();
  } catch (e) {
    logEvent({
      level: "error",
      source: "app",
      event: "file_mount.clear_error",
      message: `清空挂载失败: ${String(e)}`,
      detail: { error: String(e) },
    });
  }
  return count;
}

/** 列出所有挂载项。 */
export function listMounts(): MountInfo[] {
  const mountsDir = getMountsDir();
  if (!existsSync(mountsDir)) return [];

  const result: MountInfo[] = [];
  try {
    for (const entry of readdirSync(mountsDir)) {
      const metaPath = join(mountsDir, entry, ".meta.json");
      const meta = readMeta(metaPath);
      if (meta) result.push(metaToInfo(meta));
    }
  } catch {
    // ignore
  }
  return result.sort((a, b) => a.mountedAt - b.mountedAt);
}

/**
 * 把 `/mounts/<mountId>/<filename>` 虚拟路径解析为绝对路径。
 *
 * Agent 工具的 `resolvePath` 会调用这个函数，把 `/mounts/` 前缀的路径
 * 映射到实际的 `<userData>/mounts/<mountId>/<filename>`。
 */
export function resolveMountPath(virtualPath: string): string | null {
  const normalized = virtualPath.replace(/\\/g, "/");
  if (!normalized.startsWith("/mounts/")) return null;

  const rest = normalized.slice("/mounts/".length);
  const parts = rest.split("/");
  if (parts.length < 2) return null;

  const mountId = parts[0];
  const fileName = parts.slice(1).join("/");
  if (!mountId || !fileName) return null;

  const mountsDir = getMountsDir();
  const absPath = resolve(mountsDir, mountId, fileName);
  // 防路径逃逸：虚拟路径里的 `..` 段可能解析到 mounts 目录之外，这里强制
  // 最终绝对路径必须留在 mountsDir 内（Windows 大小写不敏感，统一小写比对）。
  const normAbs = absPath.replace(/\\/g, "/").toLowerCase();
  const normDir = mountsDir.replace(/\\/g, "/").toLowerCase().replace(/\/+$/, "");
  if (!normAbs.startsWith(normDir + "/")) return null;
  if (existsSync(absPath)) return absPath;
  return null;
}

/**
 * 从内存内容挂载文件（WebView2 拖放不暴露本地路径，只能传内容）。
 *
 * 与 `mountFile` 的区别：不需要源文件路径，直接把 Buffer 写入 mounts 目录。
 * SHA-256 从内容计算，去重逻辑相同。
 */
export function mountFileFromContent(fileName: string, content: Buffer): MountInfo {
  const sha256 = createHash("sha256").update(content).digest("hex");
  const mountsDir = getMountsDir();

  try {
    if (existsSync(mountsDir)) {
      for (const entry of readdirSync(mountsDir)) {
        const metaPath = join(mountsDir, entry, ".meta.json");
        const meta = readMeta(metaPath);
        if (meta && meta.sha256 === sha256) {
          logEvent({
            level: "info",
            source: "app",
            event: "file_mount.dedup",
            message: `文件 ${fileName} 内容匹配已有挂载 ${meta.mountId}，复用`,
            detail: { mountId: meta.mountId, sha256: sha256.slice(0, 16) },
          });
          return metaToInfo(meta);
        }
      }
    }
  } catch {
    // 扫描失败不阻断挂载
  }

  const mountId = generateMountId();
  const mountDir = join(mountsDir, mountId);
  mkdirSync(mountDir, { recursive: true });

  const destPath = join(mountDir, fileName);
  writeFileSync(destPath, content);

  const meta: MountMeta = {
    mountId,
    originalName: fileName,
    originalPath: "(drag-drop)",
    size: content.length,
    sha256,
    mountedAt: Date.now(),
  };
  writeFileSync(join(mountDir, ".meta.json"), JSON.stringify(meta, null, 2));

  logEvent({
    level: "info",
    source: "app",
    event: "file_mount.mounted",
    message: `已挂载文件 ${fileName} → ${mountId} (from content)`,
    detail: { mountId, size: content.length },
  });

  notifyListeners();
  return metaToInfo(meta);
}

/** mounts 目录的绝对路径（用于 authorizedFolders）。 */
export function mountsDirectory(): string {
  return getMountsDir();
}
