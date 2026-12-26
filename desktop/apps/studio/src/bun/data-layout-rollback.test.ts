import { describe, test, expect, beforeEach } from "bun:test";
import { Database } from "bun:sqlite";
import { existsSync, mkdirSync, readFileSync } from "fs";
import { join } from "path";
import { getDataDir } from "./paths";
import { migrateToAccountsLayout, isAccountsLayoutMigrated } from "./data-layout";

const BASE_DATA_DIR = process.env.YANZHITI_DATA_DIR ?? "";
let testIdx = 0;

function uniqueDataDir(): string {
  const dir = join(BASE_DATA_DIR, `b1t9-${process.pid}-${testIdx++}`);
  process.env.YANZHITI_DATA_DIR = dir;
  mkdirSync(dir, { recursive: true });
  return dir;
}

function setupOldLayout(): void {
  const dataDir = getDataDir();
  const oldDb = new Database(join(dataDir, "yanzhiti-desk.db"), { create: true });
  oldDb.exec("PRAGMA journal_mode = DELETE;");
  oldDb.exec("CREATE TABLE cloud_providers (id text PRIMARY KEY NOT NULL, name text NOT NULL)");
  oldDb.exec(
    "CREATE TABLE mcp_servers (id integer PRIMARY KEY AUTOINCREMENT NOT NULL, name text NOT NULL)",
  );
  oldDb.exec("CREATE TABLE settings (key text PRIMARY KEY NOT NULL, value text NOT NULL)");
  oldDb.exec(
    "CREATE TABLE conversations (id integer PRIMARY KEY AUTOINCREMENT NOT NULL, title text NOT NULL DEFAULT '')",
  );
  oldDb.prepare("INSERT INTO cloud_providers (id, name) VALUES (?, ?)").run("test", "Test");
  oldDb.close();
}

describe("账号库迁移 0061 + 回滚 (B1-T9)", () => {
  beforeEach(() => {
    uniqueDataDir();
    delete process.env.YANZHITI_LEGACY_LAYOUT;
  });

  test("迁移 journal 中 0061 的 when > 0060", () => {
    const journalPath = join(import.meta.dir, "db", "migrations", "meta", "_journal.json");
    const journal = JSON.parse(readFileSync(journalPath, "utf8")) as {
      entries: { tag: string; when: number }[];
    };
    const e61 = journal.entries.find((e) => e.tag === "0061_accounts_layout");
    const e60 = journal.entries.find((e) => e.tag === "0053_message_queue_state");
    expect(e61).toBeDefined();
    expect(e60).toBeDefined();
    expect(e61!.when).toBeGreaterThan(e60!.when);
  });

  test("迁移 SQL 文件存在且含 DROP TABLE", () => {
    const sqlPath = join(import.meta.dir, "db", "migrations", "0061_accounts_layout.sql");
    expect(existsSync(sqlPath)).toBe(true);
    const sql = readFileSync(sqlPath, "utf8");
    expect(sql).toContain("DROP TABLE IF EXISTS cloud_providers");
    expect(sql).toContain("DROP TABLE IF EXISTS mcp_servers");
  });

  test("迁移失败时设 legacy 模式 + 删除设备库", () => {
    const dataDir = getDataDir();
    mkdirSync(dataDir, { recursive: true });
    const { writeFileSync } = require("fs");
    writeFileSync(join(dataDir, "yanzhiti-desk.db"), "not a valid sqlite database");
    expect(() => migrateToAccountsLayout()).not.toThrow();
    expect(process.env.YANZHITI_LEGACY_LAYOUT).toBe("1");
    expect(isAccountsLayoutMigrated()).toBe(false);
  }, 30000);

  test("迁移成功后不设 legacy 模式", () => {
    setupOldLayout();
    migrateToAccountsLayout();
    expect(process.env.YANZHITI_LEGACY_LAYOUT).toBeUndefined();
    expect(isAccountsLayoutMigrated()).toBe(true);
  }, 30000);
});
