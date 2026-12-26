import { describe, test, expect, beforeEach } from "bun:test";
import { Database } from "bun:sqlite";
import { existsSync, mkdirSync, readFileSync, readdirSync } from "fs";
import { join } from "path";
import { getDataDir } from "./paths";
import {
  needsAccountsMigration,
  migrateToAccountsLayout,
  isAccountsLayoutMigrated,
} from "./data-layout";
import { backfillDeviceRows } from "./data-layout";

const OLD_DB_TABLES = `
  CREATE TABLE cloud_providers (
    id text PRIMARY KEY NOT NULL, name text NOT NULL, vendor text NOT NULL DEFAULT '',
    base_url text NOT NULL DEFAULT '', api_key text NOT NULL DEFAULT '', models text NOT NULL DEFAULT '[]',
    enabled integer NOT NULL DEFAULT 0, video_api text NOT NULL DEFAULT '', last_used_at integer NOT NULL DEFAULT 0,
    key_fingerprint text NOT NULL DEFAULT '', expires_at integer NOT NULL DEFAULT 0,
    created_at integer, updated_at integer
  );
  CREATE TABLE mcp_servers (
    id integer PRIMARY KEY AUTOINCREMENT NOT NULL, name text NOT NULL, type text NOT NULL DEFAULT 'stdio',
    command text NOT NULL DEFAULT '', args text NOT NULL DEFAULT '[]', url text NOT NULL DEFAULT '',
    headers text NOT NULL DEFAULT '{}', env text NOT NULL DEFAULT '{}', enabled integer NOT NULL DEFAULT 1,
    created_at integer, updated_at integer
  );
  CREATE TABLE settings (key text PRIMARY KEY NOT NULL, value text NOT NULL);
  CREATE TABLE conversations (id integer PRIMARY KEY AUTOINCREMENT NOT NULL, title text NOT NULL DEFAULT '');
`;

const BASE_DATA_DIR = process.env.YANZHITI_DATA_DIR ?? "";
let testIdx = 0;

function uniqueDataDir(): string {
  const dir = join(BASE_DATA_DIR, `b1t7-${process.pid}-${testIdx++}`);
  process.env.YANZHITI_DATA_DIR = dir;
  mkdirSync(dir, { recursive: true });
  return dir;
}

function setupOldLayout(): void {
  const dataDir = getDataDir();
  const oldDb = new Database(join(dataDir, "yanzhiti-desk.db"), { create: true });
  oldDb.exec("PRAGMA journal_mode = DELETE;");
  oldDb.exec(OLD_DB_TABLES);
  oldDb
    .prepare("INSERT INTO cloud_providers (id, name) VALUES (?, ?)")
    .run("test-provider", "Test Provider");
  oldDb.prepare("INSERT INTO mcp_servers (name) VALUES (?)").run("test-mcp");
  oldDb.prepare("INSERT INTO settings (key, value) VALUES (?, ?)").run("UI_LANG", "zh");
  oldDb.prepare("INSERT INTO conversations (title) VALUES (?)").run("test-convo");
  oldDb.close();
}

describe("数据布局迁移 (B1-T7)", () => {
  beforeEach(() => {
    uniqueDataDir();
  });

  test("needsAccountsMigration: 旧库存在 → true", () => {
    setupOldLayout();
    expect(needsAccountsMigration()).toBe(true);
  });

  test("needsAccountsMigration: 无旧库 → false", () => {
    expect(needsAccountsMigration()).toBe(false);
  });

  test("migrateToAccountsLayout: 完整迁移流程", () => {
    setupOldLayout();
    migrateToAccountsLayout();
    const dataDir = getDataDir();
    expect(existsSync(join(dataDir, "yanzhiti-desk-device.db"))).toBe(true);
    expect(existsSync(join(dataDir, "accounts", "guest", "yanzhiti-desk.db"))).toBe(true);
  }, 30000);

  test("设备级行在设备库", () => {
    setupOldLayout();
    migrateToAccountsLayout();
    const dataDir = getDataDir();
    const deviceDb = new Database(join(dataDir, "yanzhiti-desk-device.db"));
    const cp = deviceDb.query("SELECT * FROM cloud_providers").all();
    expect(cp.length).toBe(1);
    expect((cp[0] as { id: string }).id).toBe("test-provider");
    const mcp = deviceDb.query("SELECT * FROM mcp_servers").all();
    expect(mcp.length).toBe(1);
    expect((mcp[0] as { name: string }).name).toBe("test-mcp");
    deviceDb.close();
  }, 30000);

  test("账号级行在 guest 库，设备级行已删除", () => {
    setupOldLayout();
    migrateToAccountsLayout();
    const dataDir = getDataDir();
    const guestDb = new Database(join(dataDir, "accounts", "guest", "yanzhiti-desk.db"));
    const conv = guestDb.query("SELECT * FROM conversations").all();
    expect(conv.length).toBe(1);
    expect((conv[0] as { title: string }).title).toBe("test-convo");
    const cp = guestDb.query("SELECT * FROM cloud_providers").all();
    expect(cp.length).toBe(0);
    const mcp = guestDb.query("SELECT * FROM mcp_servers").all();
    expect(mcp.length).toBe(0);
    guestDb.close();
  }, 30000);

  test("pending/done 标记文件正确写入", () => {
    setupOldLayout();
    migrateToAccountsLayout();
    const dataDir = getDataDir();
    expect(existsSync(join(dataDir, "accounts-migration.done.json"))).toBe(true);

    expect(isAccountsLayoutMigrated()).toBe(true);
  }, 30000);

  test("备份文件在 db-backups/", () => {
    setupOldLayout();
    migrateToAccountsLayout();
    const dataDir = getDataDir();
    const backups = readdirSync(join(dataDir, "db-backups")).filter((f) =>
      f.startsWith("pre-accounts-"),
    );
    expect(backups.length).toBeGreaterThanOrEqual(1);
  }, 30000);

  test("已迁移后再次调用 no-op", () => {
    setupOldLayout();
    migrateToAccountsLayout();
    expect(needsAccountsMigration()).toBe(false);
    expect(() => migrateToAccountsLayout()).not.toThrow();
  }, 30000);
});

describe("设备级行回填 backfillDeviceRows（0061 DROP 前的数据安全）", () => {
  beforeEach(() => {
    uniqueDataDir();
  });

  function setupMainDb(withKilo: boolean): void {
    const dataDir = getDataDir();
    const oldDb = new Database(join(dataDir, "yanzhiti-desk.db"), { create: true });
    oldDb.exec("PRAGMA journal_mode = DELETE;");
    oldDb.exec(OLD_DB_TABLES);
    oldDb
      .prepare("INSERT INTO cloud_providers (id, name, api_key) VALUES (?, ?, ?)")
      .run("volc", "火山引擎", "sk-volc-real");
    oldDb.prepare("INSERT INTO mcp_servers (name) VALUES (?)").run("test-mcp");
    if (withKilo) {
      oldDb
        .prepare("INSERT INTO cloud_providers (id, name) VALUES (?, ?)")
        .run("kilo", "YANZHITI主库版");
    }
    oldDb.close();
  }

  /**
   * 模拟现实中最坏的状态：设备库早已被运行时建好（db/index.ts 顶层无条件打开），
   * 里面还有自动种入的 KILO 行 —— 此时旧主库里的用户配置还没搬过来。
   */
  function setupExistingDeviceDb(): void {
    const dataDir = getDataDir();
    mkdirSync(dataDir, { recursive: true });
    const deviceDb = new Database(join(dataDir, "yanzhiti-desk-device.db"), { create: true });
    const sql = readFileSync(
      join(import.meta.dir, "db", "device-migrations", "0001_device_init.sql"),
      "utf8",
    );
    for (const stmt of sql
      .split("--> statement-breakpoint")
      .map((s) => s.trim())
      .filter(Boolean)) {
      deviceDb.exec(stmt);
    }
    deviceDb
      .prepare("INSERT INTO cloud_providers (id, name, api_key) VALUES (?, ?, ?)")
      .run("kilo", "KILO(自动种入)", "enc-anonymous");
    deviceDb.close();
  }

  function openDeviceDb(): Database {
    return new Database(join(getDataDir(), "yanzhiti-desk-device.db"));
  }

  test("旧主库的设备级行回填进已存在的设备库", () => {
    setupMainDb(false);
    setupExistingDeviceDb();
    backfillDeviceRows();
    const deviceDb = openDeviceDb();
    const cp = deviceDb.query("SELECT id, api_key FROM cloud_providers ORDER BY id").all() as {
      id: string;
      api_key: string;
    }[];
    expect(cp.map((r) => r.id)).toEqual(["kilo", "volc"]);
    const volc = cp.find((r) => r.id === "volc");
    expect(volc?.api_key).toBe("sk-volc-real");
    const mcp = deviceDb.query("SELECT name FROM mcp_servers").all();
    expect(mcp.length).toBe(1);
    expect((mcp[0] as { name: string }).name).toBe("test-mcp");
    deviceDb.close();
    expect(existsSync(join(getDataDir(), "device-row-backfill.done.json"))).toBe(true);
  }, 30000);

  test("REPLACE 语义：设备库自动种入的同 id 行被旧主库真实配置覆盖", () => {
    setupMainDb(true);
    setupExistingDeviceDb();
    backfillDeviceRows();
    const deviceDb = openDeviceDb();
    const kilo = deviceDb
      .query("SELECT name, api_key FROM cloud_providers WHERE id = ?")
      .get("kilo") as { name: string; api_key: string | null };
    expect(kilo.name).toBe("YANZHITI主库版");
    deviceDb.close();
  }, 30000);

  test("幂等：落标记后再次调用 no-op（旧库新增行不再搬）", () => {
    setupMainDb(false);
    setupExistingDeviceDb();
    backfillDeviceRows();
    const mainDb = new Database(join(getDataDir(), "yanzhiti-desk.db"));
    mainDb
      .prepare("INSERT INTO cloud_providers (id, name) VALUES (?, ?)")
      .run("late", "回填后才加的");
    mainDb.close();
    backfillDeviceRows();
    const deviceDb = openDeviceDb();
    const ids = deviceDb.query("SELECT id FROM cloud_providers").all() as { id: string }[];
    expect(ids.map((r) => r.id).sort()).toEqual(["kilo", "volc"]);
    deviceDb.close();
  }, 30000);

  test("无旧主库（全新安装）：直接落标记，不创建设备库", () => {
    backfillDeviceRows();
    expect(existsSync(join(getDataDir(), "device-row-backfill.done.json"))).toBe(true);
    expect(existsSync(join(getDataDir(), "yanzhiti-desk-device.db"))).toBe(false);
  }, 30000);

  test("fail-closed：旧库与设备库 schema 漂移时抛错且不落标记", () => {
    const dataDir = getDataDir();
    const oldDb = new Database(join(dataDir, "yanzhiti-desk.db"), { create: true });
    oldDb.exec(
      OLD_DB_TABLES.replace(
        "created_at integer, updated_at integer\n  );",
        "created_at integer, updated_at integer, extra text NOT NULL DEFAULT ''\n  );",
      ).replace(
        "created_at integer, updated_at integer, extra text NOT NULL DEFAULT ''\n  );\n  CREATE TABLE mcp_servers",
        "created_at integer, updated_at integer, extra text NOT NULL DEFAULT ''\n  );\n  CREATE TABLE mcp_servers",
      ),
    );
    oldDb.prepare("INSERT INTO cloud_providers (id, name) VALUES (?, ?)").run("volc", "火山引擎");
    oldDb.close();
    setupExistingDeviceDb();
    expect(() => backfillDeviceRows()).toThrow();
    expect(existsSync(join(dataDir, "device-row-backfill.done.json"))).toBe(false);
  }, 30000);
});
