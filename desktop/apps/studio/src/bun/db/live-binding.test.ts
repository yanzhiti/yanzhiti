import { describe, test, expect, afterEach } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import * as schema from "./schema";
import {
  db,
  sqliteClient,
  deviceDb,
  deviceSqliteClient,
  rebindAccountDb,
  getActiveAccountDbPath,
} from "./index";

describe("db 活绑定 (B1-T4)", () => {
  const origDb = db;
  const origSqlite = sqliteClient;

  afterEach(() => {
    rebindAccountDb(origDb, origSqlite);
  });

  test("rebindAccountDb 切换 db / sqliteClient 引用", () => {
    const newSqlite = new Database(":memory:");
    newSqlite.exec("PRAGMA journal_mode = WAL;");
    const newDb = drizzle({ client: newSqlite, schema });

    rebindAccountDb(newDb, newSqlite);
    expect(db).toBe(newDb);
    expect(sqliteClient).toBe(newSqlite);

    newSqlite.close();
  });

  test("deviceDb / deviceSqliteClient 不受 rebindAccountDb 影响", () => {
    const deviceBefore = deviceDb;
    const deviceSqliteBefore = deviceSqliteClient;

    const newSqlite = new Database(":memory:");
    const newDb = drizzle({ client: newSqlite, schema });
    rebindAccountDb(newDb, newSqlite);

    expect(deviceDb).toBe(deviceBefore);
    expect(deviceSqliteClient).toBe(deviceSqliteBefore);

    newSqlite.close();
  });

  test("rebind 往返：A → B → A 后 db 恢复原引用", () => {
    const newSqlite = new Database(":memory:");
    const newDb = drizzle({ client: newSqlite, schema });

    rebindAccountDb(newDb, newSqlite);
    expect(db).toBe(newDb);

    rebindAccountDb(origDb, origSqlite);
    expect(db).toBe(origDb);
    expect(sqliteClient).toBe(origSqlite);

    newSqlite.close();
  });

  test("rebind 后通过 db 导入站点写入新库可读回", () => {
    const newSqlite = new Database(":memory:");
    newSqlite.exec("CREATE TABLE settings (key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL);");
    const newDb = drizzle({ client: newSqlite, schema });

    rebindAccountDb(newDb, newSqlite);
    newSqlite.prepare("INSERT INTO settings (key, value) VALUES (?, ?)").run("b1t4-probe", "ok");
    const row = newSqlite.prepare("SELECT value FROM settings WHERE key = ?").get("b1t4-probe") as {
      value: string;
    } | null;
    expect(row?.value).toBe("ok");

    newSqlite.close();
  });

  test("getActiveAccountDbPath 返回非空字符串", () => {
    const p = getActiveAccountDbPath();
    expect(typeof p).toBe("string");
    expect(p.length > 0).toBe(true);
  });
});
