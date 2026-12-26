import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import { Database } from "bun:sqlite";
import { join } from "path";
import {
  appendFileSync,
  copyFileSync,
  mkdirSync,
  existsSync,
  readdirSync,
  rmSync,
  statSync,
} from "fs";
import * as schema from "./schema";
import * as deviceSchema from "./device-schema";
import { repairSkippedMigrations } from "./repair-skipped-migrations";
import {
  getDataDir,
  getDeviceDbPath,
  getAccountDbPath,
  getGuestAccountId,
  validateAccountId,
} from "../paths";
import { logEvent } from "../app-log";
import { recoverWalCheckpointSync } from "../wal-recovery";
import { migrateWithReconcile } from "./migrate-reconcile";

const isDev = import.meta.env.NODE_ENV === "development";

// `yanzhiti` CLI（独立进程）通过 YANZHITI_DB_PATH / YANZHITI_DATA_DIR 指向打包应用的
// userData 数据库；未设置时行为与以前完全一致。路径解析见 `paths.getUserDataDir`，
// 这里不再 import electrobun，避免独立进程触发其模块级副作用。
let dbPath: string;
if (isDev && !process.env.YANZHITI_DB_PATH && !process.env.YANZHITI_DATA_DIR) {
  dbPath = "sqlite.db";
} else {
  // Ensure data directory exists
  const dataDir = getDataDir();
  if (!existsSync(dataDir)) mkdirSync(dataDir, { recursive: true });
  dbPath = process.env.YANZHITI_DB_PATH ?? join(dataDir, "yanzhiti-desk.db");
}

try {
  recoverWalCheckpointSync(dbPath);
} catch (e) {
  // WAL 恢复失败不能静默：数据库可能停留在不一致状态，事后排查全靠这条日志。
  logEvent({
    level: "warn",
    source: "app",
    event: "db.wal_recovery_failed",
    message: `WAL checkpoint 恢复失败，沿用现有 WAL 继续：${String(e)}`,
    detail: { dbPath, error: String(e) },
  });
}

/** 数据库打开失败日志：应用可能因此起不来，留下可诊断的现场（同 db-migrate-error.log 的思路）。 */
function logDbOpenFailure(phase: string, path: string, error: unknown): void {
  logEvent({
    level: "error",
    source: "app",
    event: "db.open.failed",
    message: `${phase}：${error instanceof Error ? error.message : String(error)}`,
    detail: { dbPath: path, error },
  });
  try {
    const dir = join(getDataDir(), "logs");
    if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
    appendFileSync(
      join(dir, "db-open-error.log"),
      `[${new Date().toISOString()}] 数据库打开失败（${phase}，数据库：${path}）\n${String(error)}\n\n`,
    );
  } catch {
    // ignore
  }
}

let sqlite: Database;
try {
  sqlite = new Database(dbPath, { create: true });
  // WAL + busy timeout：记忆桥接（yanzhiti memory mcp / yanzhiti memory add）会在应用之外
  // 直连这份库写回数据，WAL 允许多进程并发读写，busy timeout 吸收偶发锁竞争。
  sqlite.exec("PRAGMA journal_mode = WAL;");
} catch (e) {
  logDbOpenFailure("打开账号库 / 开启 WAL", dbPath, e);
  throw new Error(
    `数据库打开失败：${e instanceof Error ? e.message : String(e)}\n` +
      `数据库：${dbPath}\n详细日志见数据目录 logs/db-open-error.log`,
    { cause: e },
  );
}
sqlite.exec("PRAGMA busy_timeout = 5000;");
sqlite.exec("PRAGMA synchronous = NORMAL;");
export let db = drizzle({ client: sqlite, schema: schema });

/**
 * 原始 bun:sqlite 连接（活绑定）。
 *
 * `rebindAccountDb` 切换账号库时更新此引用，所有 119 处 `import { db }` 站点
 * 通过 ES module 活绑定读到新库。备份恢复需要"应用这一条"写连接：另开一条
 * 连接会变成两个写者，与运行中的应用抢锁。
 */
export let sqliteClient = sqlite;

// 设备库连接（独立 const，不受 rebindAccountDb 影响）。
// 设备库存放跨账号共享的设备级数据：cloud_providers / mcp_servers / accounts /
// app_state / model_pricing / org_skills / org_skill_versions / org_rules。
const deviceDbPath = getDeviceDbPath();
if (!existsSync(join(deviceDbPath, ".."))) {
  mkdirSync(join(deviceDbPath, ".."), { recursive: true });
}
const deviceSqlite = (() => {
  try {
    const conn = new Database(deviceDbPath, { create: true });
    conn.exec("PRAGMA journal_mode = WAL;");
    return conn;
  } catch (e) {
    logDbOpenFailure("打开设备库 / 开启 WAL", deviceDbPath, e);
    throw new Error(
      `设备库打开失败：${e instanceof Error ? e.message : String(e)}\n` +
        `数据库：${deviceDbPath}\n详细日志见数据目录 logs/db-open-error.log`,
      { cause: e },
    );
  }
})();
deviceSqlite.exec("PRAGMA busy_timeout = 5000;");
deviceSqlite.exec("PRAGMA synchronous = NORMAL;");
export const deviceDb = drizzle({ client: deviceSqlite, schema: deviceSchema });
export const deviceSqliteClient = deviceSqlite;

/**
 * 运行时切换账号库引用（活绑定）。调用后所有 `import { db } from "db/index"` 的
 * 站点读到新库引用——这是 119 处 db 导入站点无需逐个改造的关键。设备库
 * `deviceDb` / `deviceSqliteClient` 不受此调用影响。
 */
export function rebindAccountDb(newDb: typeof db, newSqlite: typeof sqliteClient): void {
  db = newDb;
  sqliteClient = newSqlite;
}

/** 当前账号库文件路径（初始为 guest 或 YANZHITI_DB_PATH 覆盖）。 */
export function getActiveAccountDbPath(): string {
  return dbPath;
}

// 连接建立即迁移：gateway/rpc 等模块在 import 阶段就会读表，
// 若等 bun/index.ts 的顶层代码再 migrate，空库首次启动会先崩在 settings 表缺失上。
// 打包后所有模块合并进 app/bun/index.js，import.meta.dir 即 app/bun，路径带 db/ 前缀；
// 从源码直接运行（bun src/bun/xxx.ts）时 import.meta.dir 是 src/bun/db，前缀去掉。
const migrationsFolder = existsSync(join(import.meta.dir, "db", "migrations"))
  ? join(import.meta.dir, "db", "migrations")
  : join(import.meta.dir, "migrations");

/**
 * 迁移前备份数据库文件。
 *
 * 迁移失败时应用会起不来，而用户此时的唯一"修复手段"往往是删库（等于丢掉全部
 * 设置 / API Key / 会话）。这里保证任何一次迁移前都有一份可回滚的副本，
 * 并只保留最近 3 份，避免无限占盘。
 */
function backupBeforeMigrate(path: string, conn: Database): void {
  try {
    if (!existsSync(path) || statSync(path).size === 0) return;
    // 全新库（还没有任何表）没有可回滚的数据，不必产生备份噪音。
    const tables = conn
      .query("select count(*) as c from sqlite_master where type='table'")
      .get() as { c: number } | null;
    if (!tables || tables.c === 0) return;
    const dir = join(path, "..", "db-backups");
    if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
    const stamp = new Date().toISOString().replace(/[:.]/g, "-");
    const dest = join(dir, `${stamp}.db`);
    copyFileSync(path, dest);
    // 只保留最近 3 份
    const keep = 3;
    const files = readdirSync(dir)
      .filter((n) => n.endsWith(".db"))
      .sort();
    for (const stale of files.slice(0, Math.max(0, files.length - keep))) {
      rmSync(join(dir, stale), { force: true });
    }
  } catch {
    // 备份失败不阻断启动（只读盘 / 空间不足等）；迁移失败时会另外记录日志。
  }
}

/** 迁移失败日志：应用可能因此起不来，留下可诊断的现场。 */
function logMigrateFailure(error: unknown): void {
  // 双写：统一日志（`yanzhiti logs` 应用没运行时直接读文件，照样能看到）+
  // 这份专用纯文本 —— 迁移失败时应用可能整个起不来，错误信息里指的就是它。
  logEvent({
    level: "error",
    source: "app",
    event: "db.migrate.failed",
    message: error instanceof Error ? error.message : String(error),
    detail: { dbPath, error },
  });
  try {
    const dir = join(getDataDir(), "logs");
    if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
    appendFileSync(
      join(dir, "db-migrate-error.log"),
      `[${new Date().toISOString()}] 迁移失败（数据库：${dbPath}）\n${String(error)}\n\n`,
    );
  } catch {
    // ignore
  }
}

backupBeforeMigrate(dbPath, sqlite);
try {
  migrateWithReconcile({
    migrate: () => migrate(db, { migrationsFolder }),
    raw: sqlite,
    migrationsFolder,
    label: "账号库",
  });
} catch (e) {
  logMigrateFailure(e);
  throw new Error(
    `数据库迁移失败：${e instanceof Error ? e.message : String(e)}\n` +
      `数据库：${dbPath}\n` +
      `迁移前备份位于同目录的 db-backups/（可复制回 ${join(dbPath)} 后重试），` +
      `详细日志见数据目录 logs/db-migrate-error.log。`,
    { cause: e },
  );
}

// 0006/0007 的 when 值倒填会让部分存量库永久跳过这两条迁移（详见
// repair-skipped-migrations.ts 的说明）：migrate 成功后幂等复查缺口。
repairSkippedMigrations(sqlite);

// CommandCenter + Work2Skill 表（从 YANZHITI04 集成）
// 使用 CREATE TABLE IF NOT EXISTS 确保表存在（开发阶段不依赖 drizzle-kit generate）
const accountExtraTablesSql = `
  CREATE TABLE IF NOT EXISTS recordings (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    steps TEXT NOT NULL DEFAULT '[]',
    started_at INTEGER NOT NULL,
    ended_at INTEGER,
    source TEXT NOT NULL DEFAULT 'terminal',
    created_at INTEGER NOT NULL DEFAULT (strftime('%s','now') * 1000)
  );

  CREATE TABLE IF NOT EXISTS skill_drafts (
    id TEXT PRIMARY KEY,
    recording_id TEXT NOT NULL,
    content TEXT NOT NULL,
    model TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    review_note TEXT,
    created_at INTEGER NOT NULL DEFAULT (strftime('%s','now') * 1000),
    reviewed_at INTEGER
  );

  CREATE TABLE IF NOT EXISTS command_sessions (
    id TEXT PRIMARY KEY,
    room_id TEXT NOT NULL,
    role TEXT NOT NULL,
    name TEXT,
    permission_level TEXT NOT NULL DEFAULT 'view',
    created_at INTEGER NOT NULL DEFAULT (strftime('%s','now') * 1000),
    ended_at INTEGER
  );

  CREATE TABLE IF NOT EXISTS controllee_info (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    name TEXT NOT NULL,
    screen_width INTEGER NOT NULL DEFAULT 1920,
    screen_height INTEGER NOT NULL DEFAULT 1080,
    online INTEGER NOT NULL DEFAULT 1,
    control_authorized INTEGER NOT NULL DEFAULT 0
  );

  CREATE TABLE IF NOT EXISTS control_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    commander_id TEXT,
    controllee_id TEXT,
    action TEXT NOT NULL,
    detail TEXT,
    ts INTEGER NOT NULL DEFAULT (strftime('%s','now') * 1000)
  );
`;
sqlite.exec(accountExtraTablesSql);
// 设备库迁移（独立于账号库迁移序列，使用 device-migrations 目录）
const deviceMigrationsFolder = existsSync(join(import.meta.dir, "db", "device-migrations"))
  ? join(import.meta.dir, "db", "device-migrations")
  : join(import.meta.dir, "device-migrations");
try {
  migrateWithReconcile({
    migrate: () => migrate(deviceDb, { migrationsFolder: deviceMigrationsFolder }),
    raw: deviceSqlite,
    migrationsFolder: deviceMigrationsFolder,
    label: "设备库",
  });
} catch (e) {
  logEvent({
    level: "error",
    source: "app",
    event: "db.device.migrate.failed",
    message: e instanceof Error ? e.message : String(e),
    detail: { deviceDbPath, error: e },
  });
  throw new Error(
    `设备库迁移失败：${e instanceof Error ? e.message : String(e)}\n` +
      `数据库：${deviceDbPath}\n` +
      `迁移目录：${deviceMigrationsFolder}`,
    { cause: e },
  );
}

/**
 * 设备库兜底建表（与账号库的 accountExtraTablesSql 同一思路）。
 *
 * 存量库第一次切到设备库时走的是 migrateWithReconcile 的「对账」分支：库是旧代码
 * 手工建出来的，迁移文件只能被**记为已应用**而不能重放（0001 里都是不带 IF NOT EXISTS 的
 * CREATE TABLE）。于是当时库里没有的 `accounts` / `app_state` 就永远补不上 ——
 * 实测这台机器就是如此：`__drizzle_migrations` 有 6 条记录，表里却没有这两张，
 * 用量看板一打开就 `SQLiteError: no such table: app_state`（quotaLogs →
 * listQuotaTargets → getActiveAccountId 读 app_state），账号状态也全部退化成 guest。
 *
 * 不用新加一版迁移文件：那只能救「之后才升级的库」，已经卡住的库还是会跳过；
 * 这里用 IF NOT EXISTS 每次启动复查一次，全新库和已完整的库都是空操作。
 */
const deviceExtraTablesSql = `
  CREATE TABLE IF NOT EXISTS accounts (
    account_id text PRIMARY KEY NOT NULL,
    external_id text NOT NULL DEFAULT '',
    display_name text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'active',
    created_at integer,
    last_used_at integer
  );
  CREATE INDEX IF NOT EXISTS accounts_external_id_idx ON accounts(external_id);
  CREATE INDEX IF NOT EXISTS accounts_status_idx ON accounts(status);
  CREATE INDEX IF NOT EXISTS accounts_display_name_idx ON accounts(display_name);
  CREATE INDEX IF NOT EXISTS accounts_created_at_idx ON accounts(created_at);
  CREATE INDEX IF NOT EXISTS accounts_last_used_at_idx ON accounts(last_used_at);
  CREATE TABLE IF NOT EXISTS app_state (
    key text PRIMARY KEY NOT NULL,
    value text NOT NULL,
    updated_at integer
  );
  -- 组织成员体系（0005 迁移的兜底；对账分支下迁移可能被记为已应用而不重放）。
  CREATE TABLE IF NOT EXISTS orgs (
    org_id text PRIMARY KEY NOT NULL,
    name text NOT NULL DEFAULT '',
    source text NOT NULL DEFAULT 'local',
    created_by text NOT NULL DEFAULT '',
    created_at integer
  );
  CREATE INDEX IF NOT EXISTS orgs_source_idx ON orgs(source);
  CREATE TABLE IF NOT EXISTS org_members (
    member_id text PRIMARY KEY NOT NULL,
    org_id text NOT NULL,
    account_id text NOT NULL,
    external_member_id text NOT NULL DEFAULT '',
    role text NOT NULL DEFAULT 'member',
    department_id text NOT NULL DEFAULT '',
    project_ids text NOT NULL DEFAULT '[]',
    status text NOT NULL DEFAULT 'active',
    signal_token_hash text NOT NULL DEFAULT '',
    signal_token_issued_at integer,
    created_at integer
  );
  CREATE UNIQUE INDEX IF NOT EXISTS org_members_org_account_unique ON org_members(org_id, account_id);
  CREATE INDEX IF NOT EXISTS org_members_signal_token_hash_idx ON org_members(signal_token_hash);
  CREATE INDEX IF NOT EXISTS org_members_org_idx ON org_members(org_id);
  CREATE INDEX IF NOT EXISTS org_members_account_idx ON org_members(account_id);
  CREATE INDEX IF NOT EXISTS org_members_role_idx ON org_members(role);
  CREATE TABLE IF NOT EXISTS org_units (
    unit_id text PRIMARY KEY NOT NULL,
    org_id text NOT NULL,
    type text NOT NULL,
    parent_id text NOT NULL DEFAULT '',
    name text NOT NULL,
    created_at integer
  );
  CREATE INDEX IF NOT EXISTS org_units_org_type_idx ON org_units(org_id, type);
  CREATE INDEX IF NOT EXISTS org_units_parent_idx ON org_units(parent_id);
  CREATE TABLE IF NOT EXISTS org_tasks (
    task_id text PRIMARY KEY NOT NULL,
    org_id text NOT NULL,
    description text NOT NULL,
    subtasks text NOT NULL DEFAULT '[]',
    team_context text NOT NULL DEFAULT '{}',
    status text NOT NULL DEFAULT 'pending',
    created_by text NOT NULL,
    assignee_account_id text NOT NULL DEFAULT '',
    department_id text NOT NULL DEFAULT '',
    project_id text NOT NULL DEFAULT '',
    conversation_id integer,
    created_at integer,
    updated_at integer
  );
  CREATE INDEX IF NOT EXISTS org_tasks_org_idx ON org_tasks(org_id);
  CREATE INDEX IF NOT EXISTS org_tasks_status_idx ON org_tasks(status);
  CREATE INDEX IF NOT EXISTS org_tasks_assignee_idx ON org_tasks(assignee_account_id);
  CREATE INDEX IF NOT EXISTS org_tasks_conversation_idx ON org_tasks(conversation_id);
  CREATE TABLE IF NOT EXISTS agent_types (
    name text PRIMARY KEY NOT NULL,
    description text NOT NULL,
    system_prompt_template text NOT NULL,
    allowed_tools text NOT NULL DEFAULT '[]',
    forbidden_tools text NOT NULL DEFAULT '[]',
    read_only integer NOT NULL DEFAULT 0,
    created_by text NOT NULL DEFAULT 'agent',
    created_at integer
  );
  CREATE INDEX IF NOT EXISTS agent_types_created_by_idx ON agent_types(created_by);
`;
try {
  deviceSqlite.exec(deviceExtraTablesSql);
} catch (e) {
  logEvent({
    level: "error",
    source: "app",
    event: "db.device.ensure_tables.failed",
    message: e instanceof Error ? e.message : String(e),
    detail: { deviceDbPath, error: e },
  });
  throw new Error(
    `设备库补建缺失表失败：${e instanceof Error ? e.message : String(e)}\n` +
      `数据库：${deviceDbPath}`,
    { cause: e },
  );
}

/**
 * 设备库兜底补列（deviceExtraTablesSql 的列级对应物）。
 *
 * 存量库走 migrateWithReconcile 的「对账」分支时，ALTER TABLE 迁移同样只能被
 * 记为已应用而不能重放——本机实测 `cloud_providers` 缺 0003 的 `quota_api` 与
 * 0004 的 `admin_token`，Agent 派发回合一读写这两列就
 * `dispatch_failed: table cloud_providers has no column named quota_api`，
 * 表现为发消息没有任何反应。新加迁移文件救不了已经卡住的库，所以这里用
 * PRAGMA table_info 每次启动复查一次，缺了就补，已完整的库是空操作。
 */
const deviceEnsureColumns: Array<{ table: string; column: string; ddl: string }> = [
  { table: "cloud_providers", column: "quota_api", ddl: "ALTER TABLE cloud_providers ADD COLUMN quota_api text NOT NULL DEFAULT ''" },
  { table: "cloud_providers", column: "admin_token", ddl: "ALTER TABLE cloud_providers ADD COLUMN admin_token text NOT NULL DEFAULT ''" },
  { table: "org_members", column: "signal_token_hash", ddl: "ALTER TABLE org_members ADD COLUMN signal_token_hash text NOT NULL DEFAULT ''" },
  { table: "org_members", column: "signal_token_issued_at", ddl: "ALTER TABLE org_members ADD COLUMN signal_token_issued_at integer" },
];
try {
  for (const { table, column, ddl } of deviceEnsureColumns) {
    const hasTable = deviceSqlite
      .query("SELECT count(*) AS c FROM sqlite_master WHERE type='table' AND name = ?")
      .get(table) as { c: number } | null;
    if (!hasTable || hasTable.c === 0) continue;
    const cols = deviceSqlite.query(`PRAGMA table_info(${table})`).all() as Array<{ name: string }>;
    if (cols.some((c) => c.name === column)) continue;
    deviceSqlite.exec(ddl);
    logEvent({
      level: "info",
      source: "app",
      event: "db.device.ensure_column",
      message: `设备库 ${table} 补上缺失列 ${column}（存量库对账迁移未重放）`,
    });
  }
} catch (e) {
  logEvent({
    level: "error",
    source: "app",
    event: "db.device.ensure_columns.failed",
    message: e instanceof Error ? e.message : String(e),
    detail: { deviceDbPath, error: e },
  });
  throw new Error(
    `设备库补建缺失列失败：${e instanceof Error ? e.message : String(e)}\n` +
      `数据库：${deviceDbPath}`,
    { cause: e },
  );
}
// === 账号库双开互斥（B1-T5）===// 顶层已打开初始账号库（guest 或 YANZHITI_DB_PATH 覆盖），此处记录其状态。
let accountDbOpen = true;
let currentAccountId: string | null = process.env.YANZHITI_DB_PATH ? null : getGuestAccountId();

/** 当前活动账号 id（未登录/legacy 模式下为 null）。 */
export function getActiveAccountId(): string | null {
  return currentAccountId;
}

/**
 * 打开账号库。同一进程同一时刻只允许一个账号库打开：若已有不同账号库打开则抛错，
 * 调用方须先 `closeAccountDb()`。对同一 accountId 重复调用返回当前引用（幂等）。
 * 打开时执行迁移 + 额外表建表，并通过 `rebindAccountDb` 活绑定切换所有 119 处 db 导入站点。
 */
export function openAccountDb(accountId: string): { db: typeof db; sqlite: typeof sqliteClient } {
  validateAccountId(accountId);
  if (accountDbOpen) {
    if (accountId === currentAccountId) return { db, sqlite: sqliteClient };
    throw new Error(
      `账号库已打开（${currentAccountId ?? "legacy"}），拒绝并行打开 ${accountId}；先调用 closeAccountDb()`,
    );
  }
  const path = getAccountDbPath(accountId);
  if (!existsSync(join(path, ".."))) mkdirSync(join(path, ".."), { recursive: true });
  const newSqlite = new Database(path, { create: true });
  newSqlite.exec("PRAGMA journal_mode = WAL;");
  newSqlite.exec("PRAGMA busy_timeout = 5000;");
  newSqlite.exec("PRAGMA synchronous = NORMAL;");
  const newDb = drizzle({ client: newSqlite, schema });
  backupBeforeMigrate(path, newSqlite);
  try {
    migrate(newDb, { migrationsFolder });
  } catch (e) {
    logEvent({
      level: "error",
      source: "app",
      event: "db.account.migrate.failed",
      message: e instanceof Error ? e.message : String(e),
      detail: { accountId, path, error: e },
    });
    newSqlite.close();
    throw new Error(
      `账号库迁移失败：${e instanceof Error ? e.message : String(e)}\n数据库：${path}`,
      { cause: e },
    );
  }
  newSqlite.exec(accountExtraTablesSql);
  rebindAccountDb(newDb, newSqlite);
  dbPath = path;
  accountDbOpen = true;
  currentAccountId = accountId;
  return { db: newDb, sqlite: newSqlite };
}

/**
 * 关闭当前账号库：先 `PRAGMA wal_checkpoint(TRUNCATE)` 把 WAL 合并回主库，再 close。
 * 关闭后 `db` / `sqliteClient` 引用悬空（不应再访问），调用方应立即 `openAccountDb` 新库。
 */
export function closeAccountDb(): void {
  if (!accountDbOpen) return;
  try {
    sqliteClient.exec("PRAGMA wal_checkpoint(TRUNCATE);");
  } catch {
    // 连接可能已坏；继续 close
  }
  try {
    sqliteClient.close();
  } catch {
    // ignore
  }
  accountDbOpen = false;
  currentAccountId = null;
}
