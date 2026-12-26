/**
 * Agent 删除回收站（对齐 CodeArts 码道的"目录级删除 + 可恢复"能力）。
 *
 * 设计：move-then-index —— 删除 = 把目标 rename 进数据目录下的 trash/
 * 条目目录（meta 与内容同目录，自描述、天然不会出现"索引与内容对不上"），
 * 恢复 = 按 meta 里记录的原路径搬回去。删除时点独立于回合快照（快照是
 * 轮次粒度，revert 会把快照之后新增的文件直接删掉，救不了中途删除）。
 *
 * 目录结构：
 *   <dataDir>/trash/entries/<id>/payload   被删内容（文件或整棵目录，保持原名）
 *   <dataDir>/trash/entries/<id>/meta.json 条目元数据
 *
 * 安全边界：
 * - 数据目录（含 trash 自身）一律拒绝入站 —— isYanzhitiDataPath 在工具层
 *   的凭据黑名单里已把 Agent 挡在外面，这里再做一道防御（纵深防御）。
 * - 恢复时原路径再校验一次（防 meta 被篡改后把恢复变成越界写）。
 * - 单条体积超过容量上限时拒绝删除而不是静默真删 —— 宁可让模型换个
 *   办法，也不给"看起来删成功了其实再也找不回来"留口子。
 */
import {
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  renameSync,
  rmSync,
  statSync,
  writeFileSync,
  readFileSync,
} from "fs";
import { basename, dirname, join, resolve } from "path";
import { randomBytes } from "crypto";

import { getDataDir, isYanzhitiDataPath } from "./paths";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";

export type TrashMeta = {
  id: string;
  /** 删除前的绝对路径（恢复目标）。 */
  originalPath: string;
  name: string;
  kind: "file" | "dir";
  /** 字节数；-1 = 未知（超扫描上限的巨型目录）。 */
  sizeBytes: number;
  deletedAt: number;
  conversationId?: number;
  /** 来源：agent:delete_file / agent:apply_patch / rpc:<名>。 */
  source: string;
};

export type TrashEntry = TrashMeta & { idDir: string; payloadPath: string };

export type TrashSettings = {
  enabled: boolean;
  retentionDays: number;
  maxGb: number;
};

export type TrashResult<T = void> = { ok: true; value: T } | { ok: false; error: string };

/** 计算目录大小时最多扫这么多条目，防止巨型目录把删除操作卡死。 */
const SIZE_SCAN_LIMIT = 50_000;
/** 容量超限清理时至少保留的最近条目数：刚删的东西不能转身就被清掉。 */
const RETAIN_MIN_ENTRIES = 5;
/** 保留策略的节流窗口：一小时最多执行一次（每次都扫全目录就没意思了）。 */
const RETENTION_INTERVAL_MS = 60 * 60 * 1000;
/** 条目 id 白名单：moveToTrash 生成 ${Date.now().toString(36)}-${randomBytes(4).toString("hex")}，
 *  只含 [0-9a-z] 和一个连字符。拒绝含路径分隔符 / .. 的 id，防 join(entriesDir(), id) 逃逸。 */
const TRASH_ID_RE = /^[0-9a-z]+-[0-9a-f]{8}$/i;

let lastRetentionAt = 0;

export function trashDir(): string {
  return getDataDir("trash");
}

function entriesDir(): string {
  return join(trashDir(), "entries");
}

export function trashSettings(): TrashSettings {
  const enabled = getSetting("AGENT_TRASH_ENABLED") !== "0";
  const days = Number.parseInt(getSetting("TRASH_RETENTION_DAYS") ?? "", 10);
  const gb = Number.parseInt(getSetting("TRASH_MAX_GB") ?? "", 10);
  return {
    enabled,
    retentionDays: Number.isFinite(days) && days >= 0 ? days : 30,
    // 0 = 不限容量；负数按 0 处理。
    maxGb: Number.isFinite(gb) && gb > 0 ? gb : 0,
  };
}

function sizeOfPath(target: string): number {
  const stat = statSync(target);
  if (!stat.isDirectory()) return stat.size;
  let total = 0;
  let scanned = 0;
  const visit = (dir: string) => {
    if (scanned > SIZE_SCAN_LIMIT) return;
    for (const name of readdirSync(dir)) {
      if (scanned > SIZE_SCAN_LIMIT) return;
      scanned++;
      const full = join(dir, name);
      try {
        const s = statSync(full);
        if (s.isDirectory()) visit(full);
        else total += s.size;
      } catch {
        // 权限 / 并发删除导致的 stat 失败：跳过，最终数字是下限。
      }
    }
  };
  visit(target);
  return scanned > SIZE_SCAN_LIMIT ? -1 : total;
}

function assertTrashable(target: string, workspaceRoot?: string): void {
  const abs = resolve(target);
  if (isYanzhitiDataPath(abs)) {
    throw new Error(`Refusing to trash a path inside the app data directory: ${abs}`);
  }
  if (workspaceRoot) {
    const root = resolve(workspaceRoot);
    if (abs === root) {
      throw new Error(
        `Refusing to trash the workspace root itself: ${abs}. Delete its contents instead.`,
      );
    }
  }
}

/**
 * 同盘 rename，跨设备（EXDEV）/ Windows 跨盘目录 rename 失败时回落
 * copy+remove。remove 带 maxRetries：Windows 上目标刚被别的进程碰过会瞬时 EPERM。
 */
function movePath(target: string, dest: string): void {
  try {
    renameSync(target, dest);
    return;
  } catch (error) {
    const code = (error as NodeJS.ErrnoException)?.code;
    if (code !== "EXDEV" && code !== "EPERM" && code !== "EINVAL") throw error;
  }
  cpSync(target, dest, { recursive: true, force: true });
  rmSync(target, { recursive: true, maxRetries: 3, retryDelay: 100 });
}

export function moveToTrash(
  target: string,
  opts: { conversationId?: number; source: string; workspaceRoot?: string },
): TrashResult<{ id: string; sizeBytes: number }> {
  const abs = resolve(target);
  // 安全边界先于存在性检查：数据目录内的路径连"不存在"的报错都不该按
  // 普通路径处理，避免用报错差异探测目录结构。
  try {
    assertTrashable(abs, opts.workspaceRoot);
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.message : String(error) };
  }
  if (!existsSync(abs)) return { ok: false, error: `Path does not exist: ${abs}` };

  const stat = statSync(abs);
  const sizeBytes = sizeOfPath(abs);
  const settings = trashSettings();
  // 未知大小（-1）时放行：拒绝删除的代价是模型改走 bash rm —— 那才是真不可恢复。
  if (settings.maxGb > 0 && sizeBytes > settings.maxGb * 1024 ** 3) {
    return {
      ok: false,
      error:
        `Path is too large for the trash (${(sizeBytes / 1024 ** 3).toFixed(1)} GB > ` +
        `${settings.maxGb} GB limit): ${abs}. Ask the user before removing it permanently.`,
    };
  }

  const id = `${Date.now().toString(36)}-${randomBytes(4).toString("hex")}`;
  const entryDir = join(entriesDir(), id);
  const payloadPath = join(entryDir, "payload");
  mkdirSync(entryDir, { recursive: true });

  const meta: TrashMeta = {
    id,
    originalPath: abs,
    name: basename(abs),
    kind: stat.isDirectory() ? "dir" : "file",
    sizeBytes,
    deletedAt: Date.now(),
    conversationId: opts.conversationId,
    source: opts.source,
  };

  try {
    movePath(abs, payloadPath);
    writeFileSync(join(entryDir, "meta.json"), JSON.stringify(meta, null, 2), "utf8");
  } catch (error) {
    // meta 没写成 = 条目无效：清掉半个条目，并尽力把内容搬回原位。
    const reason = error instanceof Error ? error.message : String(error);
    try {
      if (existsSync(payloadPath)) movePath(payloadPath, abs);
    } catch {
      // 搬不回去（原位被占等）：留在条目里当孤儿，retention 会收拾。
    }
    try {
      rmSync(entryDir, { recursive: true, maxRetries: 3, retryDelay: 100 });
    } catch {
      // 清理失败不影响错误上报。
    }
    logEvent({
      level: "error",
      source: "agent",
      event: "trash.delete.failed",
      message: `${opts.source}: ${abs}: ${reason}`.slice(0, 500),
    });
    return { ok: false, error: `Failed to move to trash: ${reason}` };
  }

  logEvent({
    level: "info",
    source: "agent",
    event: "trash.delete",
    message: `${opts.source}: ${abs} -> ${entryDir}`.slice(0, 500),
  });
  runTrashRetention();
  return { ok: true, value: { id, sizeBytes } };
}

function readEntry(id: string): TrashEntry | null {
  if (!TRASH_ID_RE.test(id)) return null;
  const entryDir = join(entriesDir(), id);
  const metaPath = join(entryDir, "meta.json");
  const payloadPath = join(entryDir, "payload");
  if (!existsSync(metaPath) || !existsSync(payloadPath)) return null;
  try {
    const meta = JSON.parse(readFileSync(metaPath, "utf8")) as TrashMeta;
    if (typeof meta?.id !== "string" || typeof meta?.originalPath !== "string") return null;
    return { ...meta, idDir: entryDir, payloadPath };
  } catch {
    return null;
  }
}

export function listTrashItems(): { items: TrashEntry[]; totalBytes: number; orphanBytes: number } {
  const items: TrashEntry[] = [];
  let orphanBytes = 0;
  if (!existsSync(entriesDir())) return { items, totalBytes: 0, orphanBytes: 0 };
  for (const id of readdirSync(entriesDir())) {
    const entry = readEntry(id);
    if (entry) {
      items.push(entry);
      continue;
    }
    // 无 meta 的半个条目（写入中途崩溃留下的）：不计入列表，但算占用。
    const orphanDir = join(entriesDir(), id);
    try {
      orphanBytes += sizeOfPath(orphanDir);
    } catch {
      // 统计失败忽略。
    }
  }
  items.sort((a, b) => b.deletedAt - a.deletedAt);
  const totalBytes =
    items.reduce((sum, item) => sum + (item.sizeBytes > 0 ? item.sizeBytes : 0), 0) + orphanBytes;
  return { items, totalBytes, orphanBytes };
}

export function restoreTrashItem(id: string): TrashResult<string> {
  const entry = readEntry(id);
  if (!entry) return { ok: false, error: `Trash entry not found or unreadable: ${id}` };
  const original = resolve(entry.originalPath);
  // meta 被改过的防御：数据目录内的"原路径"不允许作为恢复目标。
  if (isYanzhitiDataPath(original)) {
    return { ok: false, error: `Refusing to restore into the app data directory: ${original}` };
  }
  let dest = original;
  if (existsSync(dest)) {
    dest = `${original}.restored-${Date.now().toString(36)}`;
  }
  try {
    mkdirSync(dirname(dest), { recursive: true });
    movePath(entry.payloadPath, dest);
    rmSync(entry.idDir, { recursive: true, maxRetries: 3, retryDelay: 100 });
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    logEvent({
      level: "error",
      source: "agent",
      event: "trash.restore.failed",
      message: `${id}: ${reason}`.slice(0, 500),
    });
    return { ok: false, error: `Failed to restore: ${reason}` };
  }
  logEvent({
    level: "info",
    source: "agent",
    event: "trash.restore",
    message: `${id} -> ${dest}`.slice(0, 500),
  });
  return { ok: true, value: dest };
}

export function purgeTrashItem(id: string): TrashResult<void> {
  if (!TRASH_ID_RE.test(id)) return { ok: false, error: `Invalid trash entry id: ${id}` };
  const entryDir = join(entriesDir(), id);
  if (!existsSync(entryDir)) return { ok: false, error: `Trash entry not found: ${id}` };
  try {
    rmSync(entryDir, { recursive: true, maxRetries: 3, retryDelay: 100 });
  } catch (error) {
    return {
      ok: false,
      error: `Failed to purge: ${error instanceof Error ? error.message : String(error)}`,
    };
  }
  logEvent({ level: "info", source: "agent", event: "trash.purge", message: id });
  return { ok: true, value: undefined };
}

export function emptyTrash(): TrashResult<number> {
  if (!existsSync(entriesDir())) return { ok: true, value: 0 };
  let removed = 0;
  let firstError: string | null = null;
  for (const id of readdirSync(entriesDir())) {
    const result = purgeTrashItem(id);
    if (result.ok) removed++;
    else if (!firstError) firstError = result.error;
  }
  if (firstError) return { ok: false, error: firstError };
  return { ok: true, value: removed };
}

/**
 * 保留策略：过期天数 + 容量上限（超限从最老删起，保底最近 RETAIN_MIN_ENTRIES 条）。
 * 每次删除成功后调用，内部节流一小时一次；全部同步，量级被条目数限制。
 */
export function runTrashRetention(force = false): { removed: number; reason?: string } {
  const now = Date.now();
  if (!force && now - lastRetentionAt < RETENTION_INTERVAL_MS) {
    return { removed: 0, reason: "throttled" };
  }
  lastRetentionAt = now;
  const settings = trashSettings();
  const { items } = listTrashItems();
  const victims = new Set<string>();
  if (settings.retentionDays > 0) {
    const cutoff = now - settings.retentionDays * 24 * 60 * 60 * 1000;
    for (const item of items) if (item.deletedAt < cutoff) victims.add(item.id);
  }
  if (settings.maxGb > 0) {
    const limit = settings.maxGb * 1024 ** 3;
    let total = items.reduce((sum, item) => sum + (item.sizeBytes > 0 ? item.sizeBytes : 0), 0);
    if (total > limit) {
      // items 已按新→旧排序：从尾部（最老）开始牺牲，但保住最近几条。
      for (let i = items.length - 1; i >= RETAIN_MIN_ENTRIES && total > limit; i--) {
        const item = items[i]!;
        if (item.sizeBytes <= 0) continue;
        victims.add(item.id);
        total -= item.sizeBytes;
      }
    }
  }
  let removed = 0;
  for (const id of victims) {
    if (purgeTrashItem(id).ok) removed++;
  }
  if (removed > 0) {
    logEvent({
      level: "info",
      source: "agent",
      event: "trash.retention",
      message: `removed ${removed} entries (days=${settings.retentionDays} maxGb=${settings.maxGb})`,
    });
  }
  return { removed };
}
