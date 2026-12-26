import { describe, test, expect, afterEach } from "bun:test";
import { db, deviceDb, openAccountDb, closeAccountDb, getActiveAccountId } from "./index";
import { getGuestAccountId, hashAccountId } from "../paths";

describe("账号库双开互斥 (B1-T5)", () => {
  afterEach(() => {
    closeAccountDb();
    openAccountDb(getGuestAccountId());
  });

  test("启动后 guest 账号库已打开", () => {
    if (!process.env.YANZHITI_DB_PATH) {
      expect(getActiveAccountId()).toBe(getGuestAccountId());
    }
  });

  test("openAccountDb 同一 accountId 幂等返回当前引用", () => {
    const guest = getGuestAccountId();
    const { db: d1 } = openAccountDb(guest);
    expect(d1).toBe(db);
    const { db: d2 } = openAccountDb(guest);
    expect(d2).toBe(db);
  });

  test("openAccountDb 不同 accountId 在未 close 时被拒", () => {
    const other = hashAccountId("b1-t5-other");
    expect(() => openAccountDb(other)).toThrow(/拒绝并行打开/);
  });

  test("closeAccountDb + openAccountDb 切换到新账号", () => {
    const other = hashAccountId("b1-t5-switch");
    closeAccountDb();
    expect(getActiveAccountId()).toBe(null);
    const { db: newDb } = openAccountDb(other);
    expect(getActiveAccountId()).toBe(other);
    expect(db).toBe(newDb);
  });

  test("closeAccountDb 后 wal_checkpoint 完成（不抛错）", () => {
    expect(() => closeAccountDb()).not.toThrow();
    expect(getActiveAccountId()).toBe(null);
  });

  test("设备库 deviceDb 不受账号库开关影响", () => {
    const deviceBefore = deviceDb;
    closeAccountDb();
    expect(deviceDb).toBe(deviceBefore);
    openAccountDb(getGuestAccountId());
    expect(deviceDb).toBe(deviceBefore);
  });

  test("close 后重新 open 同一账号可恢复", () => {
    const guest = getGuestAccountId();
    closeAccountDb();
    const { db: reopened } = openAccountDb(guest);
    expect(getActiveAccountId()).toBe(guest);
    expect(reopened).toBe(db);
  });
});
