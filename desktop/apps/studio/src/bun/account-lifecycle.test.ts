import { describe, test, expect, afterEach, beforeEach } from "bun:test";
import { eq } from "drizzle-orm";
import {
  switchAccount,
  ensureAccount,
  logoutAccount,
  getActiveAccount,
  isSwitching,
  assertAccountNotSwitching,
  registerAccountBoundWork,
  beginAccountBoundWork,
  endAccountBoundWork,
  getInFlightCount,
  getInFlightWorkNames,
  getRegisteredWorkCount,
  didLastOpenFail,
  setAccountBroadcast,
  _resetForTest,
  _setDrainTimeoutForTest,
  type AccountEvent,
} from "./account-lifecycle";
import { db, sqliteClient, deviceDb, getActiveAccountId } from "./db/index";
import { accounts, appState } from "./db/device-schema";
import { getGuestAccountId, hashAccountId, getAccountDbPath } from "./paths";
import { existsSync, readFileSync } from "fs";
import { onAccountSettingsRebind } from "./db/settings";

const receivedEvents: AccountEvent[] = [];

function captureEvents(): void {
  receivedEvents.length = 0;
  setAccountBroadcast((e) => {
    receivedEvents.push(e);
  });
}

async function switchBackToGuest(): Promise<void> {
  await switchAccount(getGuestAccountId());
}

describe("账号生命周期 9 步编排 (B1-T10)", () => {
  beforeEach(() => {
    _resetForTest();
    captureEvents();
  });

  afterEach(async () => {
    await switchBackToGuest();
    _resetForTest();
  });

  test("切换到新账号后 db 引用切换 + 闸门复位", async () => {
    const target = hashAccountId("b1-t10-target-a");
    const dbBefore = db;
    const result = await switchAccount(target);
    expect(result.ok).toBe(true);
    expect(db).not.toBe(dbBefore);
    expect(getActiveAccountId()).toBe(target);
    expect(isSwitching()).toBe(false);
  });

  test("广播 switching → changed 事件序列", async () => {
    const target = hashAccountId("b1-t10-target-b");
    await switchAccount(target);
    const types = receivedEvents.map((e) => e.type);
    expect(types).toContain("account:switching");
    expect(types).toContain("account:changed");
    const switchingIdx = types.indexOf("account:switching");
    const changedIdx = types.indexOf("account:changed");
    expect(switchingIdx).toBeLessThan(changedIdx);
    const changedEvent = receivedEvents.find((e) => e.type === "account:changed")!;
    expect(changedEvent.accountId).toBe(target);
    expect(changedEvent.epoch).toBeTruthy();
  });

  test("每次切换生成新 epoch", async () => {
    const target1 = hashAccountId("b1-t10-epoch-1");
    const target2 = hashAccountId("b1-t10-epoch-2");
    const r1 = await switchAccount(target1);
    const epoch1 = r1.epoch!;
    const r2 = await switchAccount(target2);
    const epoch2 = r2.epoch!;
    expect(epoch1).not.toBe(epoch2);
    expect(epoch1.length).toBeGreaterThan(0);
    expect(epoch2.length).toBeGreaterThan(0);
  });

  test("切换期间 isSwitching() 为 true（在 await 前）", async () => {
    const target = hashAccountId("b1-t10-switching-flag");
    const switchPromise = switchAccount(target);
    expect(isSwitching()).toBe(true);
    await switchPromise;
    expect(isSwitching()).toBe(false);
  });

  test("registerAccountBoundWork 的 disposer 在切换时被调用", async () => {
    const target = hashAccountId("b1-t10-disposer");
    let disposed = false;
    const unregister = registerAccountBoundWork("chat", async () => {
      disposed = true;
    });
    expect(getRegisteredWorkCount()).toBe(1);
    await switchAccount(target);
    expect(disposed).toBe(true);
    expect(getRegisteredWorkCount()).toBe(0);
    unregister();
  });

  test("多个 disposer 全部被调用", async () => {
    const target = hashAccountId("b1-t10-multi-disposer");
    const disposed: number[] = [];
    registerAccountBoundWork("chat", async () => {
      disposed.push(1);
    });
    registerAccountBoundWork("agent", async () => {
      disposed.push(2);
    });
    registerAccountBoundWork("voice", async () => {
      disposed.push(3);
    });
    await switchAccount(target);
    expect(disposed.sort()).toEqual([1, 2, 3]);
  });

  test("排空超时强制推进 + 广播 switch.forced", async () => {
    const target = hashAccountId("b1-t10-drain-timeout");
    _setDrainTimeoutForTest(150);
    beginAccountBoundWork("chat");
    expect(getInFlightCount()).toBe(1);
    const result = await switchAccount(target);
    expect(result.ok).toBe(true);
    expect(receivedEvents.some((e) => e.type === "account:switch.forced")).toBe(true);
    endAccountBoundWork();
  });

  test("排空正常完成不广播 switch.forced", async () => {
    const target = hashAccountId("b1-t10-drain-normal");
    _setDrainTimeoutForTest(5000);
    beginAccountBoundWork("chat");
    endAccountBoundWork();
    expect(getInFlightCount()).toBe(0);
    const result = await switchAccount(target);
    expect(result.ok).toBe(true);
    expect(receivedEvents.some((e) => e.type === "account:switch.forced")).toBe(false);
  });

  test("app_state.ACTIVE_ACCOUNT_ID 落盘", async () => {
    const target = hashAccountId("b1-t10-persist");
    await switchAccount(target);
    const row = deviceDb.select().from(appState).where(eq(appState.key, "ACTIVE_ACCOUNT_ID")).get();
    expect(row?.value).toBe(target);
    const epochRow = deviceDb
      .select()
      .from(appState)
      .where(eq(appState.key, "ACTIVE_ACCOUNT_EPOCH"))
      .get();
    expect(epochRow?.value).toBeTruthy();
  });

  test("ensureAccount 算 accountId + 建目录 + 写 accounts 行 + 切换", async () => {
    const sub = "casdoor-sub-b1-t10-ensure";
    const expectedAccountId = hashAccountId(sub);
    const result = await ensureAccount(sub, { displayName: "测试账号" });
    expect(result.ok).toBe(true);
    expect(result.accountId).toBe(expectedAccountId);
    expect(getActiveAccountId()).toBe(expectedAccountId);
    const accountRow = deviceDb
      .select()
      .from(accounts)
      .where(eq(accounts.accountId, expectedAccountId))
      .get();
    expect(accountRow).toBeTruthy();
    expect(accountRow!.displayName).toBe("测试账号");
    expect(existsSync(getAccountDbPath(expectedAccountId))).toBe(true);
  });

  test("ensureAccount 把登录名存进 external_id（站点积分匹配键）：新建写入、旧行空值补填、已填不覆盖", async () => {
    const sub = "casdoor-sub-b1-t10-external-id";
    const accountId = hashAccountId(sub);
    // 新建：external_id = 登录名（站点侧唯一）
    await ensureAccount(sub, { displayName: "QQ", name: "QQ" });
    let row = deviceDb.select().from(accounts).where(eq(accounts.accountId, accountId)).get();
    expect(row!.externalId).toBe("QQ");
    // 旧行缺 external_id（历史缺陷形态）→ 再次登录时补填
    await switchBackToGuest();
    deviceDb
      .update(accounts)
      .set({ externalId: "" })
      .where(eq(accounts.accountId, accountId))
      .run();
    await ensureAccount(sub, { displayName: "新昵称", name: "QQ" });
    row = deviceDb.select().from(accounts).where(eq(accounts.accountId, accountId)).get();
    expect(row!.externalId).toBe("QQ");
    expect(row!.displayName).toBe("新昵称");
  });

  test("ensureAccount 同 sub 再次调用更新 displayName", async () => {
    const sub = "casdoor-sub-b1-t10-upsert";
    await ensureAccount(sub, { displayName: "旧名" });
    await switchBackToGuest();
    const result = await ensureAccount(sub, { displayName: "新名" });
    expect(result.ok).toBe(true);
    const accountRow = deviceDb
      .select()
      .from(accounts)
      .where(eq(accounts.accountId, hashAccountId(sub)))
      .get();
    expect(accountRow!.displayName).toBe("新名");
  });

  test("logoutAccount 清 AUTH_* + 切回 guest", async () => {
    const target = hashAccountId("b1-t10-logout");
    await switchAccount(target);
    sqliteClient.exec(
      "INSERT OR REPLACE INTO settings (key, value) VALUES ('AUTH_ACCESS_TOKEN', 'secret')",
    );
    sqliteClient.exec(
      "INSERT OR REPLACE INTO settings (key, value) VALUES ('AUTH_REFRESH_TOKEN', 'refresh')",
    );
    const before = sqliteClient
      .query("SELECT count(*) AS c FROM settings WHERE key LIKE 'AUTH_%'")
      .get() as { c: number };
    expect(before.c).toBe(2);
    const result = await logoutAccount();
    expect(result.ok).toBe(true);
    expect(getActiveAccountId()).toBe(getGuestAccountId());
    const { Database } = await import("bun:sqlite");
    const targetConn = new Database(getAccountDbPath(target), { readonly: true });
    const after = targetConn
      .query("SELECT count(*) AS c FROM settings WHERE key LIKE 'AUTH_%'")
      .get() as { c: number };
    targetConn.close();
    expect(after.c).toBe(0);
  });

  test("getActiveAccount 返回当前账号信息", async () => {
    const sub = "sub-b1-t10-get-active";
    const target = hashAccountId(sub);
    await ensureAccount(sub, { displayName: "活跃账号" });
    const active = getActiveAccount();
    expect(active.accountId).toBe(target);
    expect(active.displayName).toBe("活跃账号");
    expect(active.epoch).toBeTruthy();
  });

  test("切换到 guest 用 guest 账号 id", async () => {
    const target = hashAccountId("b1-t10-then-guest");
    await switchAccount(target);
    await switchAccount(getGuestAccountId());
    expect(getActiveAccountId()).toBe(getGuestAccountId());
    const changedEvent = receivedEvents.filter((e) => e.type === "account:changed").pop()!;
    expect(changedEvent.accountId).toBe(getGuestAccountId());
  });

  test("无效 accountId 被拒", async () => {
    const result = await switchAccount("../escape");
    expect(result.ok).toBe(false);
    expect(result.error).toBeTruthy();
  });
});
describe("账号闸门 + 排空模块名 (B1-T11)", () => {
  beforeEach(() => {
    _resetForTest();
    captureEvents();
  });

  afterEach(async () => {
    await switchBackToGuest();
    _resetForTest();
  });

  test("assertAccountNotSwitching 非切换时返回 null", () => {
    expect(assertAccountNotSwitching()).toBeNull();
  });

  test("assertAccountNotSwitching 切换期间返回 ACCOUNT_SWITCHING", async () => {
    const target = hashAccountId("b1-t11-gate");
    const switchPromise = switchAccount(target);
    const gate = assertAccountNotSwitching();
    expect(gate).not.toBeNull();
    expect(gate!.code).toBe("ACCOUNT_SWITCHING");
    expect(gate!.epoch).toBeTruthy();
    await switchPromise;
    expect(assertAccountNotSwitching()).toBeNull();
  });

  test("排空超时日志列出未排空模块名", async () => {
    const target = hashAccountId("b1-t11-pending-names");
    _setDrainTimeoutForTest(100);
    beginAccountBoundWork("chat");
    beginAccountBoundWork("agent");
    await switchAccount(target);
    const forcedEvent = receivedEvents.find((e) => e.type === "account:switch.forced");
    expect(forcedEvent).toBeTruthy();
    const names = forcedEvent!.detail?.pendingNames as string[];
    expect(names).toContain("chat");
    expect(names).toContain("agent");
    endAccountBoundWork();
    endAccountBoundWork();
  });

  test("getInFlightWorkNames 返回在途模块名", () => {
    beginAccountBoundWork("chat");
    beginAccountBoundWork("voice");
    const names = getInFlightWorkNames();
    expect(names).toContain("chat");
    expect(names).toContain("voice");
    endAccountBoundWork();
    endAccountBoundWork();
  });

  test("didLastOpenFail 成功切换后为 false", async () => {
    const target = hashAccountId("b1-t11-open-ok");
    await switchAccount(target);
    expect(didLastOpenFail()).toBe(false);
  });

  test("registerAccountBoundWork 带 name 可注销", () => {
    const unregister = registerAccountBoundWork("kb", async () => {});
    expect(getRegisteredWorkCount()).toBe(1);
    unregister();
    expect(getRegisteredWorkCount()).toBe(0);
  });

  test("账号库切换会广播 account 设置重评：岛开关等运行时状态不会残留", async () => {
    let reevaluated = 0;
    const off = onAccountSettingsRebind(() => {
      reevaluated += 1;
    });
    try {
      const target = hashAccountId("b1-t10-rebind");
      const result = await switchAccount(target);
      expect(result.ok).toBe(true);
      // 换库路径必须触发重评，否则「设置显示关、岛窗口还开着」会复现。
      expect(reevaluated).toBeGreaterThanOrEqual(1);
    } finally {
      off();
    }
  });
});

/**
 * 门禁：账号事件的生产接线不能丢。
 *
 * 2026-11-18 现场：前端 lib/rpc.ts 早已写好 accountChanged 的 handler（清缓存 + reload），
 * 但生产代码从未调用 setAccountBroadcast → RPC 推送，handler 永远收不到事件。启动期会话
 * 对账切库后前端仍拿旧库的会话 id 发消息，后端早退 + 运行态终态被宽限吞掉 = 界面永久卡在
 * "Agent 正在工作中"且停止无效。这类"handler 在、接线没接"的缺陷单靠单测注入 broadcastFn
 * 是测不出来的（测试自己会接线），只能在源码层钉死生产路径确实注册了广播。
 */
describe("账号事件广播接线门禁", () => {
  test("生产 RPC 入口必须注册 setAccountBroadcast，且覆盖 switching / changed", () => {
    const rpcIndex = readFileSync("src/bun/rpc/index.ts", "utf-8");
    expect(rpcIndex).toContain("setAccountBroadcast(");
    // 注释里的引用不算：必须出现真实调用（赋值箭头函数，形如 setAccountBroadcast((event) => {
    expect(rpcIndex).toMatch(/setAccountBroadcast\(\s*\(/);
    expect(rpcIndex).toContain('event.type === "account:switching"');
    expect(rpcIndex).toContain('event.type === "account:changed"');
    expect(rpcIndex).toContain("send.accountSwitching(");
    expect(rpcIndex).toContain("send.accountChanged(");
  });
});
