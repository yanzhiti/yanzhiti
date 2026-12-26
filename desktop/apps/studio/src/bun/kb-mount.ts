/**
 * 知识库文件夹挂载管理器。
 *
 * 把一个本地文件夹绑定给知识库：文件夹里的文件新增 / 修改 / 删除自动增量摄取，
 * 不需要每次手动重新导入。设计参考 ChatGLM 桌面版 MountManager，适配本地 RAG：
 *
 * - 数据模型：kb_mounts 表（kb × folder 二维，同一文件夹可挂多个库）；
 * - 监听：fs.watch recursive（Windows / macOS 原生支持）+ 500ms 去抖；
 * - 同步策略：对账式 —— Bun macOS FSEvents 的 filename 会张冠李戴、子目录事件
 *   会整体丢失，所以事件只做触发器，去抖后统一走 syncMount 全量对账，
 *   另有周期兜底对账（默认 30 秒，KB_RECONCILE_INTERVAL_MS 可覆盖）；
 * - 安全：挂载前过 isSensitivePath + scanFolder 预扫（敏感文件/音视频/限额）；
 * - 生命周期：启动时 startAllMountWatchers 恢复，退出时 stopAllMountWatchers。
 */
import { existsSync, statSync, watch, type FSWatcher } from "fs";
import path from "path";
import { and, eq, like } from "drizzle-orm";

import { db } from "./db";
import { kbMounts, knowledgeDocs, type KbMountRow } from "./db/schema";
import { addFileDocs, deleteDoc } from "./knowledge";
import { isSensitivePath, scanFolder, type ScanResult } from "./kb-mount-scanner";
import { logEvent } from "./app-log";
import { recordKbEvent } from "./kb-events";

// ---------------------------------------------------------------------------
// 视图类型
// ---------------------------------------------------------------------------

export type KbMountView = {
  id: number;
  kbId: number;
  folderPath: string;
  enabled: boolean;
  lastSyncAt: number | null;
  fileCount: number;
  createdAt: number | null;
  updatedAt: number | null;
};

function toView(row: KbMountRow): KbMountView {
  return {
    id: row.id,
    kbId: row.kbId,
    folderPath: row.folderPath,
    enabled: row.enabled === 1,
    lastSyncAt: row.lastSyncAt,
    fileCount: row.fileCount,
    createdAt: row.createdAt,
    updatedAt: row.updatedAt,
  };
}

// ---------------------------------------------------------------------------
// 挂载 CRUD
// ---------------------------------------------------------------------------

export type AddMountResult = {
  mount: KbMountView;
  scan: ScanResult;
  /** 实际入摄取队列的文档数（addFileDocs 去重后）。 */
  ingested: number;
};

/**
 * 挂载一个文件夹到知识库：
 * 1. 校验（KB 存在 / 目录存在 / 非敏感路径）；
 * 2. scanFolder 预扫（安全过滤 + 限额）；
 * 3. 入库 kb_mounts；
 * 4. 初始摄取（addFileDocs，自带去重）；
 * 5. 启动 watcher。
 */
export function addMount(kbId: number, folderPath: string): AddMountResult {
  const clean = path.resolve(folderPath);
  if (!existsSync(clean) || !statSync(clean).isDirectory()) {
    throw new Error("路径不存在或不是目录");
  }
  if (isSensitivePath(clean)) {
    throw new Error("出于安全考虑，不允许挂载系统目录、用户主目录或敏感目录（.ssh/.aws 等）");
  }

  // 同一 KB 挂同一文件夹 → 幂等返回已有挂载
  const existing = db
    .select()
    .from(kbMounts)
    .where(and(eq(kbMounts.kbId, kbId), eq(kbMounts.folderPath, clean)))
    .get();
  if (existing) {
    return { mount: toView(existing), scan: scanFolder(clean), ingested: 0 };
  }

  const scan = scanFolder(clean);
  if (scan.timedOut) {
    throw new Error("目录扫描超时（5 秒）：文件过多或层级过深，请挂载更具体的子目录");
  }
  if (scan.files.length === 0 && scan.blocked === 0 && scan.media === 0 && scan.skipped === 0) {
    throw new Error("目录为空或没有可摄取的文件");
  }

  const row = db
    .insert(kbMounts)
    .values({
      kbId,
      folderPath: clean,
      enabled: 1,
      fileCount: scan.files.length,
      lastSyncAt: Date.now(),
    })
    .returning()
    .get();

  // 初始摄取：addFileDocs 自带 size+mtime 去重（同一文件已在库中且未变化则跳过）
  const docs = scan.files.length > 0 ? addFileDocs(kbId, scan.files) : [];

  recordKbEvent({
    kbId,
    action: "mount_added",
    detail: { mountId: row.id, folderPath: clean, files: scan.files.length, blocked: scan.blocked },
  });
  logEvent({
    level: "info",
    source: "kb",
    event: "kb.mount.added",
    message: `挂载文件夹：${clean}（${scan.files.length} 个文件，${scan.blocked} 个敏感文件已拦截）`,
    detail: { kbId, mountId: row.id },
  });

  startWatcher(row);
  return { mount: toView(row), scan, ingested: docs.length };
}

/**
 * 移除挂载：停 watcher → 可选删除该挂载产生的文档 → 删表。
 *
 * deleteDocs=true 时删除 sourcePath 以 folderPath 为前缀的 file 类型文档
 * （用户手动加的同路径文件也会被删 —— 挂载语义即"这个文件夹的内容归挂载管"）。
 */
export function removeMount(
  id: number,
  opts: { deleteDocs?: boolean } = {},
): { removedDocs: number } {
  const row = db.select().from(kbMounts).where(eq(kbMounts.id, id)).get();
  if (!row) return { removedDocs: 0 };

  stopWatcher(id);

  let removedDocs = 0;
  if (opts.deleteDocs) {
    const prefix = row.folderPath + path.sep;
    const docs = db
      .select({ id: knowledgeDocs.id })
      .from(knowledgeDocs)
      .where(
        and(
          eq(knowledgeDocs.kbId, row.kbId),
          eq(knowledgeDocs.kind, "file"),
          like(knowledgeDocs.sourcePath, prefix + "%"),
        ),
      )
      .all();
    for (const doc of docs) {
      deleteDoc(doc.id);
      removedDocs++;
    }
  }

  db.delete(kbMounts).where(eq(kbMounts.id, id)).run();
  recordKbEvent({
    kbId: row.kbId,
    action: "mount_removed",
    detail: { mountId: id, folderPath: row.folderPath, removedDocs },
  });
  logEvent({
    level: "info",
    source: "kb",
    event: "kb.mount.removed",
    message: `移除挂载：${row.folderPath}${opts.deleteDocs ? `（删除 ${removedDocs} 个文档）` : ""}`,
    detail: { kbId: row.kbId, mountId: id },
  });
  return { removedDocs };
}

/** 列出知识库的所有挂载。 */
export function listMounts(kbId: number): KbMountView[] {
  return db.select().from(kbMounts).where(eq(kbMounts.kbId, kbId)).all().map(toView);
}

// ---------------------------------------------------------------------------
// 手动同步：全量对比（watcher 补充手段 / 用户手动触发）
// ---------------------------------------------------------------------------

export type SyncResult = { added: number; removed: number; updated: number };

/**
 * 全量对比同步：重新扫描文件夹，与 DB 中该挂载的文档对比。
 * - 新文件 → addFileDocs；
 * - 消失的文件 → deleteDoc；
 * - 变化的文件 → addFileDocs 自动就地重建（size+mtime 检测）。
 */
export function syncMount(id: number): SyncResult {
  const row = db.select().from(kbMounts).where(eq(kbMounts.id, id)).get();
  if (!row) throw new Error("挂载不存在");
  if (!existsSync(row.folderPath)) {
    throw new Error("挂载的文件夹已不存在（可能被移动或删除）");
  }

  const scan = scanFolder(row.folderPath);
  const currentFiles = new Set(scan.files);

  // DB 中该挂载的文档：sourcePath 以 folderPath 为前缀的 file 类型
  const prefix = row.folderPath + path.sep;
  const existingDocs = db
    .select({ id: knowledgeDocs.id, sourcePath: knowledgeDocs.sourcePath })
    .from(knowledgeDocs)
    .where(
      and(
        eq(knowledgeDocs.kbId, row.kbId),
        eq(knowledgeDocs.kind, "file"),
        like(knowledgeDocs.sourcePath, prefix + "%"),
      ),
    )
    .all();

  let added = 0;
  let removed = 0;
  let updated = 0;

  // 消失的文件 → 删除文档
  for (const doc of existingDocs) {
    if (doc.sourcePath && !currentFiles.has(doc.sourcePath)) {
      deleteDoc(doc.id);
      removed++;
    }
  }

  // 新文件 + 变化的文件 → addFileDocs（自带去重：未变跳过、已变就地重建）
  const before = existingDocs.length;
  const docs = scan.files.length > 0 ? addFileDocs(row.kbId, scan.files) : [];
  // addFileDocs 返回的是新增 + 重建的文档（跳过的不返回）
  added = Math.max(0, scan.files.length - before + removed);
  updated = docs.length; // 新增 + 重建

  db.update(kbMounts)
    .set({ lastSyncAt: Date.now(), fileCount: scan.files.length })
    .where(eq(kbMounts.id, id))
    .run();

  logEvent({
    level: "info",
    source: "kb",
    event: "kb.mount.synced",
    message: `同步挂载：${row.folderPath}（新增 ${added}，删除 ${removed}，更新 ${updated}）`,
    detail: { kbId: row.kbId, mountId: id },
  });

  return { added, removed, updated };
}

// ---------------------------------------------------------------------------
// 文件监听（fs.watch recursive + 去抖 + 对账式同步）
// ---------------------------------------------------------------------------

// Bun macOS FSEvents 实现有缺陷：回调 filename 会张冠李戴（unlink "gone.md" 报成
// "keep.md"）、子目录事件整体丢失（2026-12 实测，Node 对照无此问题）。因此事件
// 只做触发器，不做任何事实依据 —— 去抖后统一走全量对账，另有周期兜底对账
// （规范见 docs/kb-mount-watch-reconcile-spec.md）。

const watchers = new Map<number, FSWatcher>();
const debounceTimers = new Map<number, ReturnType<typeof setTimeout>>();
const reconcileTimers = new Map<number, ReturnType<typeof setInterval>>();
const WATCH_DEBOUNCE_MS = 500;

/** 周期兜底对账间隔：env 可覆盖（测试/诊断用），默认 30 秒。 */
function reconcileIntervalMs(): number {
  const raw = Number(process.env.KB_RECONCILE_INTERVAL_MS);
  return Number.isFinite(raw) && raw > 0 ? raw : 30_000;
}

/**
 * 启动一个挂载的 watcher。
 *
 * fs.watch recursive：Windows / macOS 原生支持，Bun 在 Linux 上也支持。
 * 失败时（平台不支持 / 目录无权限）记日志不抛 —— 挂载仍可用手动同步。
 */
function startWatcher(row: KbMountRow): void {
  if (watchers.has(row.id)) return;
  try {
    const watcher = watch(row.folderPath, { recursive: true }, () => {
      // 事件文件名不可信（含 null），只做触发器（WATCH-RECONCILE-1）
      scheduleSync(row.id);
    });
    watcher.on("error", (error) => {
      logEvent({
        level: "warn",
        source: "kb",
        event: "kb.mount.watch_error",
        message: `挂载监听出错：${error instanceof Error ? error.message : String(error)}`,
        detail: { mountId: row.id, path: row.folderPath },
      });
      stopWatcher(row.id);
    });
    watchers.set(row.id, watcher);

    // 周期兜底对账（WATCH-RECONCILE-3）：事件完全丢失的变更最终被收回来
    const timer = setInterval(() => {
      try {
        reconcileMount(row.id);
      } catch {}
    }, reconcileIntervalMs());
    if (typeof timer.unref === "function") timer.unref(); // 不阻止进程退出
    reconcileTimers.set(row.id, timer);
  } catch (error) {
    logEvent({
      level: "warn",
      source: "kb",
      event: "kb.mount.watch_start_failed",
      message: `挂载监听启动失败（可用手动同步）：${error instanceof Error ? error.message : String(error)}`,
      detail: { mountId: row.id, path: row.folderPath },
    });
  }
}

function stopWatcher(id: number): void {
  const watcher = watchers.get(id);
  if (watcher) {
    try {
      watcher.close();
    } catch {}
    watchers.delete(id);
  }
  const timer = debounceTimers.get(id);
  if (timer) {
    clearTimeout(timer);
    debounceTimers.delete(id);
  }
  const reconcileTimer = reconcileTimers.get(id);
  if (reconcileTimer) {
    clearInterval(reconcileTimer);
    reconcileTimers.delete(id);
  }
}

/** 去抖：500ms 内的连续事件只触发一次对账。 */
function scheduleSync(mountId: number): void {
  const existing = debounceTimers.get(mountId);
  if (existing) clearTimeout(existing);
  debounceTimers.set(
    mountId,
    setTimeout(() => {
      debounceTimers.delete(mountId);
      reconcileMount(mountId);
    }, WATCH_DEBOUNCE_MS),
  );
}

/**
 * 对账式同步（WATCH-RECONCILE-2）：重扫目录与 DB 对比，挂载内容向磁盘实况收敛。
 * 任何前置条件不满足（挂载不存在/停用/目录消失）都静默返回或记日志，绝不抛 ——
 * 该函数被 watcher 去抖与周期定时器调用，抛错会打断调用方。
 */
export function reconcileMount(mountId: number): void {
  const row = db.select().from(kbMounts).where(eq(kbMounts.id, mountId)).get();
  if (!row || row.enabled !== 1) return;
  if (!existsSync(row.folderPath)) {
    logEvent({
      level: "warn",
      source: "kb",
      event: "kb.mount.folder_missing",
      message: `挂载的文件夹已不存在，对账跳过：${row.folderPath}`,
      detail: { mountId, kbId: row.kbId },
    });
    return;
  }
  try {
    syncMount(mountId);
  } catch (error) {
    logEvent({
      level: "warn",
      source: "kb",
      event: "kb.mount.reconcile_failed",
      message: `对账同步失败：${error instanceof Error ? error.message : String(error)}`,
      detail: { mountId },
    });
  }
}

// ---------------------------------------------------------------------------
// 生命周期：启动恢复 + 退出清理
// ---------------------------------------------------------------------------

/** 应用启动时恢复所有 enabled 挂载的 watcher。 */
export function startAllMountWatchers(): void {
  const mounts = db.select().from(kbMounts).where(eq(kbMounts.enabled, 1)).all();
  for (const row of mounts) {
    if (existsSync(row.folderPath)) {
      startWatcher(row);
    } else {
      logEvent({
        level: "warn",
        source: "kb",
        event: "kb.mount.folder_missing",
        message: `挂载的文件夹已不存在，监听未恢复：${row.folderPath}`,
        detail: { mountId: row.id, kbId: row.kbId },
      });
    }
  }
  if (mounts.length > 0) {
    logEvent({
      level: "info",
      source: "kb",
      event: "kb.mount.watchers_restored",
      message: `已恢复 ${watchers.size}/${mounts.length} 个挂载监听`,
    });
  }
}

/** 应用退出时清理所有 watcher。 */
export function stopAllMountWatchers(): void {
  for (const id of Array.from(watchers.keys())) {
    stopWatcher(id);
  }
}

/** 挂载监听状态（诊断用）。 */
export function mountWatcherStats(): { watching: number } {
  return { watching: watchers.size };
}
