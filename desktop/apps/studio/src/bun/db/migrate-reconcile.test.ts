/**
 * 迁移对账自愈的单测：用真实的 bun:sqlite + drizzle 迁移文件夹复现客户现场
 * （表已存在但账本没记账 → drizzle migrate 启动死循环），钉住三件事：
 * 1. "already exists + 对象全在" → 补记账重试成功，启动不再崩；
 * 2. 迁移要建的对象有任何一个不在 → 不对账，保持失败（不静默跳过 schema 工作）；
 * 3. 多条 pending 连续 skew → 循环对账逐条补齐。
 */
import { describe, expect, test } from "bun:test";
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";

import { collectErrorMessages, migrateWithReconcile } from "./migrate-reconcile";

/** 建一个真实的 drizzle 迁移文件夹（meta/_journal.json + 若干 .sql）。 */
function makeMigrationsFolder(
  dir: string,
  migrations: { when: number; tag: string; sql: string }[],
): string {
  const folder = join(dir, "migrations");
  mkdirSync(join(folder, "meta"), { recursive: true });
  writeFileSync(
    join(folder, "meta", "_journal.json"),
    JSON.stringify({
      version: "7",
      dialect: "sqlite",
      entries: migrations.map((m, idx) => ({
        idx,
        version: "6",
        when: m.when,
        tag: m.tag,
        breakpoints: true,
      })),
    }),
  );
  for (const m of migrations) {
    writeFileSync(join(folder, `${m.tag}.sql`), m.sql);
  }
  return folder;
}

const CLOUD_PROVIDERS_SQL =
  "CREATE TABLE `cloud_providers` (\n\t`id` text PRIMARY KEY NOT NULL,\n\t`name` text NOT NULL\n);";

function openDb(dir: string): Database {
  const raw = new Database(join(dir, "test.db"), { create: true });
  raw.exec("PRAGMA journal_mode = WAL;");
  return raw;
}

function runMigrate(raw: Database, folder: string): () => void {
  const db = drizzle({ client: raw as never });
  return () => migrate(db as never, { migrationsFolder: folder });
}

function journalRows(raw: Database): { hash: string; created_at: number }[] {
  return raw
    .query('SELECT hash, created_at FROM "__drizzle_migrations" ORDER BY created_at')
    .all() as { hash: string; created_at: number }[];
}

describe("migrateWithReconcile", () => {
  const makeDir = () => mkdtempSync(join(tmpdir(), "migrate-reconcile-"));

  test("场景 A（复现客户现场）：表已存在但账本没记账 → 补记账后迁移完成，不再崩", () => {
    const dir = makeDir();
    const raw = openDb(dir);
    try {
      // 旧版本直接建出了表（raw exec，没有走 drizzle 账本）—— 客户现场形态
      raw.exec("CREATE TABLE cloud_providers (id text PRIMARY KEY, name text NOT NULL);");
      const folder = makeMigrationsFolder(dir, [
        { when: 1000, tag: "0000_init", sql: CLOUD_PROVIDERS_SQL },
        { when: 2000, tag: "0001_more", sql: "CREATE TABLE mcp_servers (id text PRIMARY KEY);" },
      ]);

      const { reconciled } = migrateWithReconcile({
        migrate: runMigrate(raw, folder),
        raw,
        migrationsFolder: folder,
        label: "测试库",
      });

      expect(reconciled).toBe(1);
      // 两条迁移都进了账本（0000 补记账 + 0001 正常执行后记账）
      expect(journalRows(raw)).toHaveLength(2);
      // schema 完整
      const tables = raw
        .query("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
        .all() as { name: string }[];
      const names = tables.map((t) => t.name);
      expect(names).toContain("cloud_providers");
      expect(names).toContain("mcp_servers");
    } finally {
      try {
        raw.close();
      } catch {
        // ignore
      }
      try {
        rmSync(dir, { recursive: true, force: true });
      } catch {
        // Windows 下 WAL 句柄释放有延迟，删除失败不影响断言
      }
    }
  });

  test("场景 B：迁移要建的对象有缺（只建出了一张表）→ 不对账，保持失败", () => {
    const dir = makeDir();
    const raw = openDb(dir);
    try {
      // 只建了迁移里两张表中的一张 —— 另一张是真实未执行的 schema 工作
      raw.exec("CREATE TABLE cloud_providers (id text PRIMARY KEY, name text NOT NULL);");
      const folder = makeMigrationsFolder(dir, [
        {
          when: 1000,
          tag: "0000_init",
          sql: `${CLOUD_PROVIDERS_SQL}\n--> statement-breakpoint\nCREATE TABLE model_pricing (id text PRIMARY KEY);`,
        },
      ]);

      // 抛出的顶层 message 是 DrizzleError 的外层文本（already exists 在 cause 里）；
      // 关键行为是"不对账、保持失败"，journal 不补记账。
      expect(() =>
        migrateWithReconcile({
          migrate: runMigrate(raw, folder),
          raw,
          migrationsFolder: folder,
          label: "测试库",
        }),
      ).toThrow(/Failed to run the query/);
      // 没有补记账（不静默跳过）
      expect(journalRows(raw)).toHaveLength(0);
    } finally {
      try {
        raw.close();
      } catch {
        // ignore
      }
      try {
        rmSync(dir, { recursive: true, force: true });
      } catch {
        // Windows 下 WAL 句柄释放有延迟，删除失败不影响断言
      }
    }
  });

  test("场景 C：多条 pending 连续 skew → 循环对账逐条补齐", () => {
    const dir = makeDir();
    const raw = openDb(dir);
    try {
      raw.exec("CREATE TABLE cloud_providers (id text PRIMARY KEY, name text NOT NULL);");
      raw.exec("CREATE TABLE mcp_servers (id text PRIMARY KEY);");
      const folder = makeMigrationsFolder(dir, [
        { when: 1000, tag: "0000_init", sql: CLOUD_PROVIDERS_SQL },
        { when: 2000, tag: "0001_more", sql: "CREATE TABLE mcp_servers (id text PRIMARY KEY);" },
      ]);

      const { reconciled } = migrateWithReconcile({
        migrate: runMigrate(raw, folder),
        raw,
        migrationsFolder: folder,
        label: "测试库",
      });

      expect(reconciled).toBe(2);
      expect(journalRows(raw)).toHaveLength(2);
    } finally {
      try {
        raw.close();
      } catch {
        // ignore
      }
      try {
        rmSync(dir, { recursive: true, force: true });
      } catch {
        // Windows 下 WAL 句柄释放有延迟，删除失败不影响断言
      }
    }
  });

  test("场景 D：全新库走正常迁移路径，不触发对账", () => {
    const dir = makeDir();
    const raw = openDb(dir);
    try {
      const folder = makeMigrationsFolder(dir, [
        { when: 1000, tag: "0000_init", sql: CLOUD_PROVIDERS_SQL },
      ]);

      const { reconciled } = migrateWithReconcile({
        migrate: runMigrate(raw, folder),
        raw,
        migrationsFolder: folder,
        label: "测试库",
      });

      expect(reconciled).toBe(0);
      expect(journalRows(raw)).toHaveLength(1);
    } finally {
      try {
        raw.close();
      } catch {
        // ignore
      }
      try {
        rmSync(dir, { recursive: true, force: true });
      } catch {
        // Windows 下 WAL 句柄释放有延迟，删除失败不影响断言
      }
    }
  });
});

describe("collectErrorMessages", () => {
  test("展开 cause 链（DrizzleError 包 SQLiteError 的形态）", () => {
    const cause = new Error("table `cloud_providers` already exists");
    const outer = new Error("Failed to run the query 'CREATE TABLE ...'", { cause });
    const text = collectErrorMessages(outer);
    expect(text).toContain("Failed to run the query");
    expect(text).toContain("already exists");
  });

  test("非 Error / 无 cause 的形态不炸", () => {
    expect(collectErrorMessages(undefined)).toBe("");
    expect(collectErrorMessages("plain string")).toBe("plain string");
    expect(collectErrorMessages(new Error("x"))).toContain("x");
  });
});
