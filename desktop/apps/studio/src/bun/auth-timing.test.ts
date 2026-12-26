import { describe, test, expect, afterEach, beforeEach } from "bun:test";
import { Database } from "bun:sqlite";
import { existsSync } from "fs";
import { logout, setAuthConfigForTests } from "./auth";
import {
  switchAccount,
  ensureAccount,
  _resetForTest,
  setAccountBroadcast,
} from "./account-lifecycle";
import { getActiveAccountId, sqliteClient } from "./db/index";
import { getSetting, updateSettings } from "./db/settings";
import { getGuestAccountId, hashAccountId, getAccountDbPath, getAccountDir } from "./paths";

describe("登录时序改造 (B1-T13)", () => {
  beforeEach(() => {
    _resetForTest();
    setAccountBroadcast(null);
    setAuthConfigForTests({
      clearBrowserSession: async () => {},
    });
  });

  afterEach(async () => {
    setAuthConfigForTests(null);
    await switchAccount(getGuestAccountId());
    _resetForTest();
  });

  test("logout 后切回 guest", async () => {
    const target = hashAccountId("b1-t13-logout");
    await switchAccount(target);
    sqliteClient.exec(
      "INSERT OR REPLACE INTO settings (key, value) VALUES ('AUTH_ACCESS_TOKEN', 'test-token')",
    );
    expect(getActiveAccountId()).toBe(target);
    await logout();
    expect(getActiveAccountId()).toBe(getGuestAccountId());
  });

  test("logout 清除 AUTH_* token", async () => {
    const target = hashAccountId("b1-t13-clear");
    await switchAccount(target);
    sqliteClient.exec(
      "INSERT OR REPLACE INTO settings (key, value) VALUES ('AUTH_ACCESS_TOKEN', 'secret')",
    );
    sqliteClient.exec(
      "INSERT OR REPLACE INTO settings (key, value) VALUES ('AUTH_REFRESH_TOKEN', 'refresh')",
    );
    await logout();
    const targetConn = new Database(getAccountDbPath(target), { readonly: true });
    const count = targetConn
      .query("SELECT count(*) AS c FROM settings WHERE key LIKE 'AUTH_%'")
      .get() as { c: number };
    targetConn.close();
    expect(count.c).toBe(0);
  });

  test("logout 后账号目录保留", async () => {
    const target = hashAccountId("b1-t13-keep-dir");
    await switchAccount(target);
    sqliteClient.exec(
      "INSERT OR REPLACE INTO settings (key, value) VALUES ('AUTH_ACCESS_TOKEN', 'x')",
    );
    await logout();
    expect(existsSync(getAccountDir(target))).toBe(true);
    expect(existsSync(getAccountDbPath(target))).toBe(true);
  });

  test("未登录时 logout 不抛错", async () => {
    await expect(logout()).resolves.toBeUndefined();
  });

  test("ensureAccount 切到目标库后 updateSettings 写入目标账号库", async () => {
    const sub = "casdoor-sub-b1-t13-ensure";
    const accountId = hashAccountId(sub);
    await ensureAccount(sub, { displayName: "T13 账号" });
    updateSettings({ AUTH_REFRESH_TOKEN: "target-token" });
    expect(getActiveAccountId()).toBe(accountId);
    expect(getSetting("AUTH_REFRESH_TOKEN")).toBe("target-token");
  });

  test("ensureAccount 后 token 不写入 guest 库", async () => {
    const guestDbPath = getAccountDbPath(getGuestAccountId());
    const sub = "casdoor-sub-b1-t13-no-guest";
    await ensureAccount(sub, { displayName: "T13 不写 guest" });
    updateSettings({ AUTH_REFRESH_TOKEN: "should-not-be-in-guest" });
    const guestConn = new Database(guestDbPath, { readonly: true });
    const row = guestConn
      .query("SELECT value FROM settings WHERE key = 'AUTH_REFRESH_TOKEN'")
      .get() as { value: string } | null;
    guestConn.close();
    expect(row?.value).not.toBe("should-not-be-in-guest");
  });

  test("ensureAccount 后 token 不写入 guest 库", async () => {
    const guestDbPath = getAccountDbPath(getGuestAccountId());
    const sub = "casdoor-sub-b1-t13-no-guest";
    await ensureAccount(sub, { displayName: "T13 不写 guest" });
    updateSettings({ AUTH_ACCESS_TOKEN: "should-not-be-in-guest" });
    const guestConn = new Database(guestDbPath, { readonly: true });
    const row = guestConn
      .query("SELECT value FROM settings WHERE key = 'AUTH_ACCESS_TOKEN'")
      .get() as { value: string } | null;
    guestConn.close();
    expect(row?.value).not.toBe("should-not-be-in-guest");
  });
});
