/**
 * 迁移"表已存在"死循环的自愈（对账补记账）。
 *
 * 现场（2026-11-11 客户机 app.log，db.device.migrate.failed ×14）：设备库里
 * `cloud_providers` 表已经在（由旧版本建出），但 drizzle 的迁移账本
 * `__drizzle_migrations` 没有对应记录（版本更替 / journal 与实际 schema 脱节）。
 * drizzle 的重放条件是"迁移的 when > 账本里最后一条的 created_at"，于是每次启动
 * 都重放 `CREATE TABLE`（迁移语句没有 IF NOT EXISTS）→ 失败 → ROLLBACK → 抛错
 * → 主进程启动即崩。用户唯一能做的就是反复重启——每次都崩在同一个地方。
 *
 * 修法（fail-safe 对账）：失败且根因是 "already exists" 时，从错误里取出对象名，
 * 在 pending 迁移里找到创建它的那一条；**核验该迁移要创建的全部对象确实都已存在**
 * 才补一条 journal 记账（hash / created_at 与 drizzle 的写法完全一致）并重试。
 * 核验不过（对象不存在 = 真实的迁移工作没做）绝不对账——静默跳过迁移比崩溃更糟。
 *
 * drizzle 的记账格式（见 node_modules/drizzle-orm/migrator.js 与 sqlite-core/dialect.js）：
 *   hash       = sha256(迁移 .sql 全文)
 *   created_at = meta/_journal.json 里该条目的 when
 *   INSERT INTO __drizzle_migrations ("hash", "created_at") VALUES (?, ?)
 */
import { readMigrationFiles } from "drizzle-orm/migrator";
import type { Database } from "bun:sqlite";
import { logEvent } from "../app-log";

const MIGRATIONS_TABLE = "__drizzle_migrations";
const ALREADY_EXISTS_PATTERN = /already exists/i;
/** SQLite 报错形如：table `cloud_providers` already exists / no such table: x */
const ALREADY_EXISTS_NAME = /table\s+[`"[]?([\w-]+)[`"\]]?\s+already exists/i;

/** 展开 cause 链，把每一层错误消息拼起来（DrizzleError 包着 SQLiteError 是常态）。 */
export function collectErrorMessages(error: unknown, depth = 0): string {
  if (error == null || depth > 4) return "";
  if (error instanceof Error) {
    return `${error.message}\n${collectErrorMessages((error as Error & { cause?: unknown }).cause, depth + 1)}`;
  }
  if (typeof error === "object" && "cause" in (error as Record<string, unknown>)) {
    return collectErrorMessages((error as { cause?: unknown }).cause, depth + 1);
  }
  return String(error);
}

/** 从 CREATE 语句里抠对象名（表 / 索引 / 视图 / 触发器，兼容各种引号风格）。 */
const CREATED_OBJECT_PATTERN =
  /CREATE\s+(?:UNIQUE\s+)?(?:TABLE|INDEX|VIEW|TRIGGER)\s+(?:IF\s+NOT\s+EXISTS\s+)?[`"[]?([\w-]+)[`"\]]?/gi;

function createdObjectNames(sql: string[]): string[] {
  const names = new Set<string>();
  for (const statement of sql) {
    for (const match of statement.matchAll(CREATED_OBJECT_PATTERN)) {
      if (match[1]) names.add(match[1].toLowerCase());
    }
  }
  return [...names];
}

/** 对象在库里是否已存在（任意类型——表/索引/视图/触发器按名字对账）。 */
function objectExists(raw: Database, name: string): boolean {
  const row = raw.query("SELECT 1 FROM sqlite_master WHERE lower(name) = ? LIMIT 1").get(name) as
    | unknown[]
    | null;
  return row != null;
}

/** 账本里最后一条的 created_at（账本不存在 / 为空时按 0 = 全部 pending 处理）。 */
function lastJournalCreatedAt(raw: Database): number {
  try {
    const row = raw
      .query(`SELECT created_at FROM ${MIGRATIONS_TABLE} ORDER BY created_at DESC LIMIT 1`)
      .get() as { created_at?: number | string } | null;
    const value = row?.created_at;
    return value == null ? 0 : Number(value);
  } catch {
    return 0;
  }
}

/**
 * 对账：把"对象已存在但账本没记账"的那条 pending 迁移补记账。
 *
 * @param objectName 错误信息里报 already exists 的对象名
 * @returns true = 已补记账，调用方应重试 migrate；false = 不满足核验条件，保持原错误
 */
export function reconcileExistingObject(
  raw: Database,
  migrationsFolder: string,
  objectName: string,
): boolean {
  const lowerName = objectName.toLowerCase();
  const migrations = readMigrationFiles({ migrationsFolder });
  const lastAt = lastJournalCreatedAt(raw);
  // 找 pending 里创建该对象的那条迁移（按顺序取第一条命中——失败事务已回滚，
  // 更早的 pending 若之前"跑成功过"也会因回滚而回到未建状态，重试时会重新执行）。
  const pending = migrations.filter((m) => m.folderMillis > lastAt);
  const target = pending.find((m) =>
    m.sql.some((statement) => {
      for (const match of statement.matchAll(CREATED_OBJECT_PATTERN)) {
        if (match[1]?.toLowerCase() === lowerName) return true;
      }
      return false;
    }),
  );
  if (!target) return false;

  // 核验：这条迁移要创建的**全部**对象都必须真的已经在库里。只要有一个不在，
  // 说明存在真实未执行的迁移工作（比如它建的第二张表是新的），补记账会把
  // 那部分 schema 静默跳过 —— 此时宁可保持失败（有 db-backups 兜底）。
  const names = createdObjectNames(target.sql);
  if (names.length === 0) return false;
  for (const name of names) {
    if (!objectExists(raw, name)) return false;
  }

  raw.run(`INSERT INTO ${MIGRATIONS_TABLE} ("hash", "created_at") VALUES (?, ?)`, [
    target.hash,
    target.folderMillis,
  ]);
  return true;
}

/** 对账 + 重试的最大轮数：pending 迁移可能连续多条都有 skew，轮数按条数封顶。 */
const MAX_RECONCILE_ATTEMPTS = 25;

/**
 * 带对账自愈的迁移入口。账号库 / 设备库两个迁移点共用。
 *
 * 正常路径零开销：第一次 migrate 成功就返回；只有失败且根因匹配 "already exists"
 * 才进入"定位 → 核验 → 补记账 → 重试"循环。重试仍失败 / 不满足核验条件时，
 * 走调用方原有的日志 + 抛错路径（启动崩溃有 db-backups 兜底）。
 */
export function migrateWithReconcile(input: {
  /** 执行一次 drizzle migrate 的闭包（账号库 / 设备库各自传）。 */
  migrate: () => void;
  /** 同一个库的原始 bun:sqlite 连接（对账查询与记账用）。 */
  raw: Database;
  migrationsFolder: string;
  /** 日志标识：哪套库（账号库 / 设备库）。 */
  label: string;
}): { reconciled: number } {
  let reconciled = 0;
  let lastError: unknown;
  try {
    input.migrate();
    return { reconciled: 0 };
  } catch (firstError) {
    lastError = firstError;
  }
  for (let attempt = 0; attempt < MAX_RECONCILE_ATTEMPTS; attempt += 1) {
    const messages = collectErrorMessages(lastError);
    if (!ALREADY_EXISTS_PATTERN.test(messages)) break;
    const match = ALREADY_EXISTS_NAME.exec(messages);
    if (!match?.[1]) break;
    const objectName = match[1];
    let ok = false;
    try {
      ok = reconcileExistingObject(input.raw, input.migrationsFolder, objectName);
    } catch (reconcileError) {
      // 对账本身出错（迁移文件夹缺失 / journal 损坏）：不掩盖原错误。
      logReconcileFailure(input.label, objectName, reconcileError);
      break;
    }
    if (!ok) break;
    reconciled += 1;
    try {
      input.migrate();
      logEvent({
        level: "warn",
        source: "app",
        event: "db.migrate.reconciled",
        message:
          `迁移账本与实际 schema 脱节（${input.label}）：对象 ${objectName} 已存在但账本未记账，` +
          `已补记账并完成迁移。建议观察后续启动是否复现（复现说明构建产物在重复生成同 schema）。`,
        detail: { objectName, reconciled },
      });
      return { reconciled };
    } catch (retryError) {
      // 重试失败：可能是下一条 pending 也有 skew，继续循环；也可能是真实失败。
      lastError = retryError;
    }
  }
  throw lastError;
}

function logReconcileFailure(label: string, objectName: string, error: unknown): void {
  logEvent({
    level: "error",
    source: "app",
    event: "db.migrate.reconcile_failed",
    message: `${label}迁移对账失败（对象 ${objectName}）：保持原有失败路径。`,
    detail: { objectName, error },
  });
}
