import { Database } from "bun:sqlite";
import { existsSync, mkdirSync, renameSync, writeFileSync, readFileSync, rmSync } from "fs";
import { dirname, join, sep } from "path";
import {
  getDataDir,
  getAccountDir,
  getAccountDataDir,
  getGuestAccountId,
  getAccountDbPath,
  getDeviceDbPath,
} from "./paths";
import { isInsideDir } from "./path-safety";
import { logEvent } from "./app-log";
import { DEVICE_DB_TABLES } from "../shared/backup";

const DEVICE_TABLES: readonly string[] = DEVICE_DB_TABLES;
const ACCOUNT_SUBDIRS = ["images", "uploads", "backups", "logs"];

const PATH_COLUMNS: ReadonlyArray<{ table: string; column: string }> = [
  { table: "documents", column: "path" },
  { table: "documents", column: "images_dir" },
  { table: "distill_runs", column: "data_path" },
  { table: "distill_runs", column: "output_path" },
  { table: "image_records", column: "image_path" },
  { table: "video_records", column: "video_path" },
  { table: "voice_records", column: "audio_path" },
  { table: "voice_records", column: "ref_audio_path" },
  { table: "knowledge_docs", column: "source_path" },
  { table: "knowledge_docs", column: "repo_path" },
  { table: "agent_artifacts", column: "path" },
  { table: "agent_artifacts", column: "abs_path" },
  { table: "agent_plans", column: "file_path" },
  { table: "skill_projects", column: "path" },
];

interface MigrationStatus {
  status: "pending" | "done";
  startedAt: number;
  completedAt?: number;
}

function pendingPath(): string {
  return join(getDataDir(), "accounts-migration.pending.json");
}

function donePath(): string {
  return join(getDataDir(), "accounts-migration.done.json");
}

function writePending(): void {
  writeFileSync(
    pendingPath(),
    JSON.stringify({ status: "pending", startedAt: Date.now() } satisfies MigrationStatus, null, 2),
  );
}

function writeDone(): void {
  writeFileSync(
    donePath(),
    JSON.stringify(
      { status: "done", startedAt: Date.now(), completedAt: Date.now() } satisfies MigrationStatus,
      null,
      2,
    ),
  );
  try {
    rmSync(pendingPath(), { force: true });
  } catch {
    // Windows EBUSY：pending 残留不阻断（done 标记已写，以 done 为准）
  }
}

function deviceMigrationsFolder(): string {
  return existsSync(join(import.meta.dir, "db", "device-migrations"))
    ? join(import.meta.dir, "db", "device-migrations")
    : join(import.meta.dir, "device-migrations");
}

function openDbWithRetry(path: string, options?: { create?: boolean }): Database {
  for (let i = 0; i < 5; i++) {
    try {
      return new Database(path, options);
    } catch (e) {
      if (i < 4 && e instanceof Error && /unable to open/i.test(e.message)) {
        Bun.sleepSync(200);
        continue;
      }
      throw e;
    }
  }
  throw new Error(`failed to open database: ${path}`);
}

function createDeviceTables(deviceDb: Database): void {
  const folder = deviceMigrationsFolder();
  const sqlPath = join(folder, "0001_device_init.sql");
  if (!existsSync(sqlPath)) return;
  const sql = readFileSync(sqlPath, "utf8");
  for (const stmt of sql
    .split("--> statement-breakpoint")
    .map((s) => s.trim())
    .filter(Boolean)) {
    deviceDb.exec(stmt);
  }
}

function copyDeviceRows(oldDb: Database, deviceDb: Database): void {
  for (const table of DEVICE_TABLES) {
    const cols = oldDb.query(`PRAGMA table_info(${table})`).all() as { name: string }[];
    if (cols.length === 0) continue;
    const colNames = cols.map((c) => c.name).join(", ");
    const placeholders = cols.map(() => "?").join(", ");
    const insertStmt = deviceDb.prepare(
      `INSERT INTO ${table} (${colNames}) VALUES (${placeholders})`,
    );
    const rows = oldDb.query(`SELECT ${colNames} FROM ${table}`).all() as Record<string, unknown>[];
    for (const row of rows) {
      insertStmt.run(...cols.map((c) => row[c.name] as never));
    }
  }
}

function deleteDeviceRowsFromGuest(guestDb: Database): void {
  for (const table of DEVICE_TABLES) {
    try {
      guestDb.exec(`DELETE FROM ${table}`);
    } catch {
      // 表不存在则跳过
    }
  }
}

/**
 * 路径前缀重写：扫描 guest 库中所有以 `<oldDataDir>/<sub>/` 开头的 TEXT 路径列，
 * 把前缀替换为 `<guestDataDir>/<sub>/`。只重写确实被 rename 移动过的子目录下的路径，
 * 指向 models/ / engines/ 等设备级目录的路径不受影响。
 *
 * 用 path-safety 校验重写后的路径仍在 guestDataDir 内，越界的跳过并计数。
 */
export function rewritePathPrefixes(
  guestDb: Database,
  oldDataDir: string,
  guestDataDir: string,
  subdirs: readonly string[],
): { rewritten: number; skipped: number } {
  let rewritten = 0;
  let skipped = 0;
  const prefixes = subdirs.map((sub) => ({
    old: join(oldDataDir, sub),
    fresh: join(guestDataDir, sub),
  }));

  for (const { table, column } of PATH_COLUMNS) {
    const cols = guestDb.query(`PRAGMA table_info(${table})`).all() as { name: string }[];
    if (cols.length === 0 || !cols.some((c) => c.name === column)) continue;

    const rows = guestDb
      .prepare(
        `SELECT rowid AS rid, ${column} AS val FROM ${table} WHERE ${column} IS NOT NULL AND ${column} != ''`,
      )
      .all() as { rid: number; val: string }[];

    const updateStmt = guestDb.prepare(`UPDATE ${table} SET ${column} = ? WHERE rowid = ?`);
    for (const row of rows) {
      for (const { old, fresh } of prefixes) {
        if (row.val === old || row.val.startsWith(old + sep) || row.val.startsWith(old + "/")) {
          const rel = row.val.slice(old.length);
          const newVal = fresh + rel;
          if (!isInsideDir(guestDataDir, newVal) && newVal !== guestDataDir) {
            skipped++;
            break;
          }
          updateStmt.run(newVal, row.rid);
          rewritten++;
          break;
        }
      }
    }
  }
  return { rewritten, skipped };
}

/**
 * 检测是否需要从旧单库布局迁移到多账号布局。
 * 条件：旧库 `<dataDir>/yanzhiti-desk.db` 存在 + done 标记不存在 + guest 账号库不存在。
 */
export function needsAccountsMigration(): boolean {
  const dataDir = getDataDir();
  const oldDb = join(dataDir, "yanzhiti-desk.db");
  if (!existsSync(oldDb)) return false;
  if (existsSync(donePath())) return false;
  const guestDb = getAccountDbPath(getGuestAccountId());
  return !existsSync(guestDb);
}

/**
 * 首次升级：把旧单库布局迁移到设备库 + guest 账号库两层布局。
 *
 * 流程：写 pending → VACUUM INTO 备份 → 建设备库拷设备级行 → 建 accounts/guest/ →
 * rename 旧库 + 账号级子目录到 guest → 写 done。
 *
 * 用 bun:sqlite 直接操作，不 import db/index.ts（避免触发 electrobun 副作用）。
 */
export function migrateToAccountsLayout(): void {
  if (!needsAccountsMigration()) return;
  const dataDir = getDataDir();
  const oldDbPath = join(dataDir, "yanzhiti-desk.db");
  const guestId = getGuestAccountId();
  const guestDir = getAccountDir(guestId);
  const guestDbPath = getAccountDbPath(guestId);
  const deviceDbPath = getDeviceDbPath();

  logEvent({
    level: "info",
    source: "app",
    event: "account.layout.migrate.start",
    message: "开始从旧单库布局迁移到多账号布局",
  });
  writePending();

  try {
    const backupDir = join(dataDir, "db-backups");
    if (!existsSync(backupDir)) mkdirSync(backupDir, { recursive: true });
    const backupPath = join(backupDir, `pre-accounts-${Date.now()}.db`);
    {
      const oldDb = openDbWithRetry(oldDbPath);
      oldDb.exec(`VACUUM INTO '${backupPath.replace(/'/g, "''")}'`);
      oldDb.close();
    }

    mkdirSync(join(deviceDbPath, ".."), { recursive: true });
    const deviceDb = openDbWithRetry(deviceDbPath, { create: true });
    deviceDb.exec("PRAGMA journal_mode = WAL;");
    deviceDb.exec("PRAGMA busy_timeout = 5000;");
    deviceDb.exec("PRAGMA synchronous = NORMAL;");
    createDeviceTables(deviceDb);

    mkdirSync(guestDir, { recursive: true });

    {
      const oldDb = openDbWithRetry(oldDbPath);
      copyDeviceRows(oldDb, deviceDb);
      oldDb.exec(`VACUUM INTO '${guestDbPath.replace(/'/g, "''")}'`);
      oldDb.close();
    }
    deviceDb.close();

    const guestDb = openDbWithRetry(guestDbPath);
    deleteDeviceRowsFromGuest(guestDb);

    try {
      rmSync(oldDbPath, { force: true });
      rmSync(oldDbPath + "-wal", { force: true });
      rmSync(oldDbPath + "-shm", { force: true });
    } catch {
      // Windows EBUSY：旧库残留不阻断（done 标记已写，下次启动跳过迁移）
    }

    const guestDataDir = getAccountDataDir(guestId);
    mkdirSync(guestDataDir, { recursive: true });
    for (const sub of ACCOUNT_SUBDIRS) {
      const oldSub = join(dataDir, sub);
      const newSub = join(guestDataDir, sub);
      if (existsSync(oldSub) && !existsSync(newSub)) {
        try {
          renameSync(oldSub, newSub);
        } catch {
          // Windows EBUSY：子目录 rename 失败不阻断（下次启动可重试）
        }
      }
    }

    const { rewritten, skipped } = rewritePathPrefixes(
      guestDb,
      dataDir,
      guestDataDir,
      ACCOUNT_SUBDIRS,
    );
    guestDb.close();
    logEvent({
      level: "info",
      source: "app",
      event: "account.layout.path.rewrite",
      message: `路径前缀重写完成：${rewritten} 条重写，${skipped} 条跳过`,
      detail: { rewritten, skipped },
    });

    writeDone();
    logEvent({
      level: "info",
      source: "app",
      event: "account.layout.migrate.done",
      message: "多账号布局迁移完成",
    });
  } catch (e) {
    try {
      if (existsSync(deviceDbPath)) rmSync(deviceDbPath, { force: true });
      if (existsSync(guestDir)) rmSync(guestDir, { recursive: true, force: true });
      try {
        rmSync(pendingPath(), { force: true });
      } catch {}
    } catch {
      // 回滚失败不掩盖原始错误
    }
    process.env.YANZHITI_LEGACY_LAYOUT = "1";

    logEvent({
      level: "error",
      source: "app",
      event: "account.layout.migrate.failed",
      message: e instanceof Error ? e.message : String(e),
      detail: { error: e },
    });
  }
}

function deviceRowBackfillDonePath(): string {
  return join(getDataDir(), "device-row-backfill.done.json");
}

function writeBackfillDone(donePath: string, detail: Record<string, unknown>): void {
  // 全新安装 / dev 首次启动时数据目录可能还不存在；回填标记是启动早期写的，
  // 不能假设 db/index.ts 已经把它建好，否则应用会在首启直接 ENOENT 崩溃。
  mkdirSync(dirname(donePath), { recursive: true });
  writeFileSync(
    donePath,
    JSON.stringify({ status: "done", completedAt: Date.now(), ...detail }, null, 2),
  );
}

/**
 * 建设备库表：与 createDeviceTables 同一 SQL 来源，但容忍表已存在 ——
 * 设备库可能早已被运行时建好（db/index.ts 顶层无条件打开设备库并跑迁移）。
 */
function ensureDeviceTables(deviceDb: Database): void {
  const folder = deviceMigrationsFolder();
  const sqlPath = join(folder, "0001_device_init.sql");
  if (!existsSync(sqlPath)) return;
  const sql = readFileSync(sqlPath, "utf8");
  for (const stmt of sql
    .split("--> statement-breakpoint")
    .map((s) => s.trim())
    .filter(Boolean)) {
    try {
      deviceDb.exec(stmt);
    } catch (e) {
      if (/already exists/i.test(e instanceof Error ? e.message : String(e))) continue;
      throw e;
    }
  }
}

/**
 * 旧库设备级行 → 设备库，用 INSERT OR REPLACE：设备库里运行时自动种入的行
 * （如内置免密 KILO）让位给旧主库里的用户真实配置。
 */
function copyDeviceRowsReplace(mainDb: Database, deviceDb: Database): Record<string, number> {
  const copied: Record<string, number> = {};
  for (const table of DEVICE_TABLES) {
    const cols = mainDb.query(`PRAGMA table_info(${table})`).all() as { name: string }[];
    if (cols.length === 0) continue; // 旧库没有这张表（更老版本 / 0061 已跑过）
    const colNames = cols.map((c) => c.name).join(", ");
    const placeholders = cols.map(() => "?").join(", ");
    const insertStmt = deviceDb.prepare(
      `INSERT OR REPLACE INTO ${table} (${colNames}) VALUES (${placeholders})`,
    );
    const rows = mainDb.query(`SELECT ${colNames} FROM ${table}`).all() as Record<
      string,
      unknown
    >[];
    for (const row of rows) {
      insertStmt.run(...cols.map((c) => row[c.name] as never));
    }
    copied[table] = rows.length;
  }
  return copied;
}

/**
 * 一次性把旧主库里的设备级行（cloud_providers / mcp_servers）回填进设备库。
 *
 * 为什么存在：0061 拆分把这两张表从主库挪进设备库、运行时改读设备库，但
 * 「旧库 → 设备库」的一次性搬运此前没有任何启动调用点 —— 更新后设备库是
 * 全新空库，用户配置的云端模型 / MCP 服务器看似全部丢失；而主库的
 * 0061_accounts_layout 迁移（DROP TABLE cloud_providers / mcp_servers）随时会
 * 补跑，跑完旧数据就被物理删除。本函数在 `./db`（跑主库迁移 + 建设备库）
 * **之前**执行，把旧配置赶在 DROP 落下来之前搬进设备库。
 *
 * 与 migrateToAccountsLayout 的边界：那是完整的多账号布局迁移（主库改名成
 * guest 账号库 + accounts/ 目录），需要配套的「启动按账号开库」解析才安全，
 * 尚未接入，不要在这里顺手调它；本函数只守「设备级行必须先落位」这条数据
 * 安全红线，独立幂等、独立 done 标记。
 *
 * fail-closed：回填失败直接抛错（应用不启动）—— 宁可起不来，也不能让随后
 * 的 DROP 在数据未落位时删掉唯一副本。
 */
export function backfillDeviceRows(): void {
  const donePath = deviceRowBackfillDonePath();
  if (existsSync(donePath)) return;
  const dataDir = getDataDir();
  const mainDbPath = join(dataDir, "yanzhiti-desk.db");
  if (!existsSync(mainDbPath)) {
    // 全新安装（无旧主库）或主库已被完整布局迁移删除 → 无可回填，直接落标记。
    writeBackfillDone(donePath, { reason: "no-main-db", copied: {} });
    return;
  }

  logEvent({
    level: "info",
    source: "app",
    event: "device.row.backfill.start",
    message: "开始把旧主库的设备级行回填进设备库",
  });

  const mainDb = openDbWithRetry(mainDbPath);
  const deviceDbPath = getDeviceDbPath();
  if (!existsSync(join(deviceDbPath, ".."))) {
    mkdirSync(join(deviceDbPath, ".."), { recursive: true });
  }
  const deviceDb = openDbWithRetry(deviceDbPath, { create: true });
  try {
    deviceDb.exec("PRAGMA busy_timeout = 5000;");
    ensureDeviceTables(deviceDb);
    const copied = copyDeviceRowsReplace(mainDb, deviceDb);
    writeBackfillDone(donePath, { reason: "ok", copied });
    logEvent({
      level: "info",
      source: "app",
      event: "device.row.backfill.done",
      message: `设备级行回填完成：${JSON.stringify(copied)}`,
      detail: copied,
    });
  } finally {
    try {
      mainDb.close();
    } catch {
      /* ignore */
    }
    try {
      deviceDb.close();
    } catch {
      /* ignore */
    }
  }
}

/** 读取迁移完成标记（用于启动时判断布局版本）。 */
export function isAccountsLayoutMigrated(): boolean {
  return existsSync(donePath());
}
