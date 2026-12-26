import { eq } from "drizzle-orm";
import { existsSync, mkdirSync } from "fs";
import { join } from "path";
import {
  getAccountDir,
  getAccountDbPath,
  getGuestAccountId,
  hashAccountId,
  validateAccountId,
} from "./paths";
import {
  sqliteClient,
  deviceDb,
  openAccountDb,
  closeAccountDb,
  getActiveAccountId,
} from "./db/index";
import { accounts, appState } from "./db/device-schema";
import { logEvent } from "./app-log";
import { invalidateSettingsCache } from "./db/settings";
import { invalidateAllQuotaCaches } from "./newapi-quota";

export interface AccountProfile {
  displayName?: string;
  avatarUrl?: string;
  name?: string;
}

export interface ActiveAccount {
  accountId: string;
  displayName: string;
  epoch: string;
}

export type AccountEventType =
  | "account:switching"
  | "account:changed"
  | "account:open.failed"
  | "account:switch.forced";

export interface AccountEvent {
  type: AccountEventType;
  accountId?: string;
  displayName?: string;
  epoch: string;
  detail?: Record<string, unknown>;
}

type AccountBroadcast = (event: AccountEvent) => void;

let SWITCH_DRAIN_TIMEOUT_MS = 10_000;
const ACTIVE_ACCOUNT_ID_KEY = "ACTIVE_ACCOUNT_ID";
const ACTIVE_ACCOUNT_EPOCH_KEY = "ACTIVE_ACCOUNT_EPOCH";
const ACTIVE_ACCOUNT_DISPLAY_NAME_KEY = "ACTIVE_ACCOUNT_DISPLAY_NAME";

let switching = false;
let currentEpoch = "";
let currentDisplayName = "guest";
let lastOpenFailed = false;

let nextWorkId = 1;
const accountBoundWorks = new Map<number, { name: string; disposer: () => Promise<void> }>();
let inFlightCount = 0;
const inFlightWorks = new Map<number, string>();

let broadcastFn: AccountBroadcast | null = null;

export function setAccountBroadcast(fn: AccountBroadcast | null): void {
  broadcastFn = fn;
}

function broadcast(event: AccountEvent): void {
  try {
    broadcastFn?.(event);
  } catch (e) {
    logEvent({
      level: "warn",
      source: "app",
      event: "account.broadcast.failed",
      message: `账号事件广播失败：${e instanceof Error ? e.message : String(e)}`,
    });
  }
}

export function isSwitching(): boolean {
  return switching;
}

export function assertAccountNotSwitching(): {
  ok: false;
  code: "ACCOUNT_SWITCHING";
  epoch: string;
} | null {
  if (switching) {
    return { ok: false, code: "ACCOUNT_SWITCHING", epoch: currentEpoch };
  }
  return null;
}

export function beginAccountBoundWork(name?: string): void {
  const id = nextWorkId++;
  inFlightCount++;
  if (name) inFlightWorks.set(id, name);
}

export function endAccountBoundWork(): void {
  inFlightCount = Math.max(0, inFlightCount - 1);
  if (inFlightWorks.size > 0) {
    const firstKey = inFlightWorks.keys().next().value;
    if (firstKey !== undefined) inFlightWorks.delete(firstKey);
  }
}

export function getInFlightCount(): number {
  return inFlightCount;
}

export function getInFlightWorkNames(): string[] {
  return Array.from(new Set(inFlightWorks.values()));
}

export function registerAccountBoundWork(name: string, disposer: () => Promise<void>): () => void {
  const id = nextWorkId++;
  accountBoundWorks.set(id, { name, disposer });
  return () => {
    accountBoundWorks.delete(id);
  };
}

export function getRegisteredWorkCount(): number {
  return accountBoundWorks.size;
}

export function didLastOpenFail(): boolean {
  return lastOpenFailed;
}

function generateEpoch(): string {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function upsertAccountRow(accountId: string, profile: AccountProfile): void {
  const displayName = profile.displayName || profile.name || accountId;
  // external_id 存 Casdoor 登录名（站点侧唯一）：站点积分匹配键 = 登录名；
  // display_name 可重复（QQ 登录的用户可能都叫「QQ」），不可作匹配键。
  const externalId = (profile.name ?? "").trim();
  const existing = deviceDb.select().from(accounts).where(eq(accounts.accountId, accountId)).get();
  if (existing) {
    deviceDb
      .update(accounts)
      .set({
        displayName,
        // 旧行 external_id 为空（历史缺陷期的登录）时补填，已填不覆盖
        ...(externalId && !existing.externalId ? { externalId } : {}),
        lastUsedAt: Date.now(),
      })
      .where(eq(accounts.accountId, accountId))
      .run();
  } else {
    deviceDb
      .insert(accounts)
      .values({
        accountId,
        displayName,
        externalId,
        status: "active",
      })
      .run();
  }
}

function lookupDisplayName(accountId: string): string {
  const row = deviceDb.select().from(accounts).where(eq(accounts.accountId, accountId)).get();
  return row?.displayName || accountId;
}

function persistActiveAccount(accountId: string, displayName: string, epoch: string): void {
  const now = Date.now();
  const entries: ReadonlyArray<readonly [string, string]> = [
    [ACTIVE_ACCOUNT_ID_KEY, accountId],
    [ACTIVE_ACCOUNT_EPOCH_KEY, epoch],
    [ACTIVE_ACCOUNT_DISPLAY_NAME_KEY, displayName],
  ];
  for (const [key, value] of entries) {
    const existing = deviceDb.select().from(appState).where(eq(appState.key, key)).get();
    if (existing) {
      deviceDb.update(appState).set({ value, updatedAt: now }).where(eq(appState.key, key)).run();
    } else {
      deviceDb.insert(appState).values({ key, value }).run();
    }
  }
}

function readActiveAccountFromDevice(): {
  accountId: string;
  displayName: string;
  epoch: string;
} | null {
  const idRow = deviceDb
    .select()
    .from(appState)
    .where(eq(appState.key, ACTIVE_ACCOUNT_ID_KEY))
    .get();
  if (!idRow) return null;
  const nameRow = deviceDb
    .select()
    .from(appState)
    .where(eq(appState.key, ACTIVE_ACCOUNT_DISPLAY_NAME_KEY))
    .get();
  const epochRow = deviceDb
    .select()
    .from(appState)
    .where(eq(appState.key, ACTIVE_ACCOUNT_EPOCH_KEY))
    .get();
  return {
    accountId: idRow.value,
    displayName: nameRow?.value ?? idRow.value,
    epoch: epochRow?.value ?? "",
  };
}

async function drainInFlight(
  timeoutMs: number,
): Promise<{ drained: boolean; remaining: number; pendingNames: string[] }> {
  const deadline = Date.now() + timeoutMs;
  while (inFlightCount > 0 && Date.now() < deadline) {
    await Bun.sleep(50);
  }
  return {
    drained: inFlightCount === 0,
    remaining: inFlightCount,
    pendingNames: Array.from(new Set(inFlightWorks.values())),
  };
}

async function disposeAllBoundWorks(): Promise<void> {
  const entries = Array.from(accountBoundWorks.values());
  accountBoundWorks.clear();
  await Promise.allSettled(entries.map((e) => e.disposer()));
}

export async function ensureAccount(
  sub: string,
  profile: AccountProfile,
): Promise<{ ok: boolean; error?: string; accountId?: string }> {
  try {
    const accountId = hashAccountId(sub);
    validateAccountId(accountId);
    const accountDir = getAccountDir(accountId);
    if (!existsSync(accountDir)) mkdirSync(accountDir, { recursive: true });
    const dbPath = getAccountDbPath(accountId);
    if (!existsSync(join(dbPath, ".."))) mkdirSync(join(dbPath, ".."), { recursive: true });
    upsertAccountRow(accountId, profile);
    const switchResult = await switchAccount(accountId);
    if (!switchResult.ok) return { ok: false, error: switchResult.error };
    return { ok: true, accountId };
  } catch (e) {
    logEvent({
      level: "error",
      source: "app",
      event: "account.ensure.failed",
      message: e instanceof Error ? e.message : String(e),
    });
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

export async function switchAccount(
  targetAccountId: string,
  epoch?: string,
): Promise<{ ok: boolean; error?: string; epoch?: string }> {
  const thisEpoch = epoch || generateEpoch();

  try {
    validateAccountId(targetAccountId);
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e), epoch: thisEpoch };
  }

  switching = true;
  currentEpoch = thisEpoch;
  broadcast({ type: "account:switching", accountId: targetAccountId, epoch: thisEpoch });

  try {
    await disposeAllBoundWorks();

    const drainResult = await drainInFlight(SWITCH_DRAIN_TIMEOUT_MS);
    if (!drainResult.drained) {
      logEvent({
        level: "warn",
        source: "app",
        event: "account.switch.forced",
        message: `排空超时（${SWITCH_DRAIN_TIMEOUT_MS}ms），强制推进；剩余在途 ${drainResult.remaining}，未排空模块：${drainResult.pendingNames.join(", ") || "(未命名)"}`,
        detail: {
          epoch: thisEpoch,
          remaining: drainResult.remaining,
          pendingNames: drainResult.pendingNames,
        },
      });
      broadcast({
        type: "account:switch.forced",
        epoch: thisEpoch,
        detail: {
          remaining: drainResult.remaining,
          pendingNames: drainResult.pendingNames,
        },
      });
    }

    closeAccountDb();

    let openedAccountId: string;
    let openedDisplayName: string;
    try {
      openAccountDb(targetAccountId);
      // 账号库切换绕过 settings 模块（直接换底层 DB 连接），缓存里还是旧账号的值
      invalidateSettingsCache();
      // 积分快照 / 明细绑定账号：切换后整体作废，否则 A 账号的余额会回给 B。
      invalidateAllQuotaCaches();
      openedAccountId = targetAccountId;
      openedDisplayName = lookupDisplayName(targetAccountId);
    } catch (e) {
      lastOpenFailed = true;
      logEvent({
        level: "error",
        source: "app",
        event: "account.open.failed",
        message: e instanceof Error ? e.message : String(e),
        detail: { targetAccountId, epoch: thisEpoch },
      });
      broadcast({ type: "account:open.failed", accountId: targetAccountId, epoch: thisEpoch });
      const guestId = getGuestAccountId();
      try {
        openAccountDb(guestId);
        invalidateSettingsCache();
        invalidateAllQuotaCaches();
        openedAccountId = guestId;
        openedDisplayName = "guest";
      } catch (e2) {
        switching = false;
        return {
          ok: false,
          error: `新库打开失败且回落 guest 也失败：${e2 instanceof Error ? e2.message : String(e2)}`,
          epoch: thisEpoch,
        };
      }
      switching = false;
      currentEpoch = thisEpoch;
      currentDisplayName = openedDisplayName;
      persistActiveAccount(openedAccountId, openedDisplayName, thisEpoch);
      broadcast({
        type: "account:changed",
        accountId: openedAccountId,
        displayName: openedDisplayName,
        epoch: thisEpoch,
      });
      return {
        ok: false,
        error: `新库打开失败，已回落 guest：${e instanceof Error ? e.message : String(e)}`,
        epoch: thisEpoch,
      };
    }

    switching = false;
    currentEpoch = thisEpoch;
    currentDisplayName = openedDisplayName;
    lastOpenFailed = false;
    persistActiveAccount(openedAccountId, openedDisplayName, thisEpoch);
    // 切库成功此前完全不留痕：ISLAND_ENABLED 这类 account 作用域设置随库切换
    // 而变（岛被关了又自己回来），日志里却查不到原因。落一条 info 留痕。
    logEvent({
      level: "info",
      source: "app",
      event: "account.switch.done",
      message: `账号库已切换：${openedAccountId}（${openedDisplayName}）`,
      detail: { accountId: openedAccountId, epoch: thisEpoch },
    });
    broadcast({
      type: "account:changed",
      accountId: openedAccountId,
      displayName: openedDisplayName,
      epoch: thisEpoch,
    });

    return { ok: true, epoch: thisEpoch };
  } catch (e) {
    switching = false;
    logEvent({
      level: "error",
      source: "app",
      event: "account.switch.failed",
      message: e instanceof Error ? e.message : String(e),
      detail: { targetAccountId, epoch: thisEpoch },
    });
    return { ok: false, error: e instanceof Error ? e.message : String(e), epoch: thisEpoch };
  }
}

export async function logoutAccount(): Promise<{ ok: boolean; error?: string }> {
  try {
    sqliteClient.exec("DELETE FROM settings WHERE key LIKE 'AUTH_%'");
    // 直接 SQL 绕过 settings 模块缓存，必须手动失效，否则后续 getSetting 还读到已删的 token
    invalidateSettingsCache();
    invalidateAllQuotaCaches();
    const guestId = getGuestAccountId();
    const result = await switchAccount(guestId);
    return { ok: result.ok, error: result.error };
  } catch (e) {
    logEvent({
      level: "error",
      source: "app",
      event: "account.logout.failed",
      message: e instanceof Error ? e.message : String(e),
    });
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

export function getActiveAccount(): ActiveAccount {
  const accountId = getActiveAccountId() ?? getGuestAccountId();
  const persisted = readActiveAccountFromDevice();
  return {
    accountId,
    displayName: persisted?.accountId === accountId ? persisted.displayName : currentDisplayName,
    epoch: currentEpoch || persisted?.epoch || "",
  };
}

export function initAccountLifecycle(): void {
  const persisted = readActiveAccountFromDevice();
  if (persisted) {
    currentDisplayName = persisted.displayName;
    currentEpoch = persisted.epoch;
  }
}

export function _resetForTest(): void {
  switching = false;
  currentEpoch = "";
  currentDisplayName = "guest";
  lastOpenFailed = false;
  accountBoundWorks.clear();
  inFlightCount = 0;
  inFlightWorks.clear();
  nextWorkId = 1;
  broadcastFn = null;
  SWITCH_DRAIN_TIMEOUT_MS = 10_000;
}

export function _setDrainTimeoutForTest(ms: number): void {
  SWITCH_DRAIN_TIMEOUT_MS = ms;
}
