/**
 * 积分目标（设备级管理员令牌 × 登录账号）的门禁：单一数据源、fail-closed、
 * 明文不外泄。跑在 test-preload.ts 隔离出的临时数据目录里，deviceDb 指向
 * 临时 SQLite，不碰开发者真实数据库。
 */

import { describe, test, expect, afterEach } from "bun:test";
import { eq } from "drizzle-orm";

import { deviceDb } from "./db";
import { accounts, deviceCloudProviders } from "./db/device-schema";
import { encryptSecret } from "./secrets";
import { BACKUP_SCOPES } from "../shared/backup";
import {
  currentQuotaAccountId,
  listQuotaAdminTokensForDisplay,
  listQuotaTargets,
} from "./quota-targets";

const PROVIDER = "test-quota-provider";
const BASE_URL = "http://127.0.0.1:3000/v1";
const PLAIN_TOKEN = "admin-token-plain-1234567890";

afterEach(() => {
  deviceDb.delete(deviceCloudProviders).where(eq(deviceCloudProviders.id, PROVIDER)).run();
  deviceDb.delete(accounts).where(eq(accounts.accountId, currentQuotaAccountId())).run();
});

function seedProvider(adminToken = "", quotaApi = "newapi", baseUrl = BASE_URL): void {
  const values = {
    id: PROVIDER,
    name: "本地测试",
    baseUrl,
    quotaApi,
    adminToken: adminToken ? encryptSecret(adminToken) : "",
  };
  deviceDb
    .insert(deviceCloudProviders)
    .values(values)
    .onConflictDoUpdate({
      target: deviceCloudProviders.id,
      set: { name: values.name, baseUrl: values.baseUrl, quotaApi, adminToken: values.adminToken },
    })
    .run();
}

function seedAccount(accountId: string, displayName: string, externalId = ""): void {
  deviceDb
    .insert(accounts)
    .values({ accountId, displayName, externalId, status: "active" })
    .onConflictDoUpdate({
      target: accounts.accountId,
      set: { displayName, externalId },
    })
    .run();
}

describe("listQuotaTargets（fail-closed 规则）", () => {
  test("未配置令牌 / 通道不是 newapi / 地址为空 → 不产出目标", () => {
    seedProvider("");
    expect(listQuotaTargets()).toEqual([]);

    seedProvider("", "newapi", "");
    expect(listQuotaTargets()).toEqual([]);

    seedProvider(PLAIN_TOKEN, "");
    expect(listQuotaTargets()).toEqual([]);
  });

  test("配置齐了 → 唯一目标：令牌解密为明文，siteUsername 取登录名（external_id 优先）", () => {
    seedProvider(PLAIN_TOKEN);
    seedAccount(currentQuotaAccountId(), "alice", "alice-login");
    const targets = listQuotaTargets();
    expect(targets.length).toBe(1);
    expect(targets[0]!.adminToken).toBe(PLAIN_TOKEN);
    // display_name 可重复（QQ 登录可能都叫「QQ」），匹配键必须是唯一的登录名
    expect(targets[0]!.siteUsername).toBe("alice-login");
    expect(targets[0]!.accountId).toBe(currentQuotaAccountId());
    expect(targets[0]!.baseUrl).toBe(BASE_URL);
  });

  test("旧行缺 external_id（历史缺陷形态）→ siteUsername 回退 display_name", () => {
    seedProvider(PLAIN_TOKEN);
    seedAccount(currentQuotaAccountId(), "alice");
    const targets = listQuotaTargets();
    expect(targets.length).toBe(1);
    expect(targets[0]!.siteUsername).toBe("alice");
  });

  test("没有 accounts 行（guest 等未登记账号）→ siteUsername 回退 accountId，必然匹配不到站点用户", () => {
    seedProvider(PLAIN_TOKEN);
    const targets = listQuotaTargets();
    expect(targets.length).toBe(1);
    expect(targets[0]!.siteUsername).toBe(currentQuotaAccountId());
  });

  test("不是合法密文的脏数据 → 视为未配置，不产出目标也不产掩码", () => {
    seedProvider("");
    // 直接写一坨非 v1: 前缀的假密文（decryptSecret 对非密文是透传，必须有格式守卫）
    deviceDb
      .update(deviceCloudProviders)
      .set({ adminToken: "not-a-cipher" })
      .where(eq(deviceCloudProviders.id, PROVIDER))
      .run();
    expect(listQuotaTargets()).toEqual([]);
    expect(listQuotaAdminTokensForDisplay().has(PROVIDER)).toBe(false);
  });
});

describe("listQuotaAdminTokensForDisplay（明文不外泄）", () => {
  test("只给掩码与 hasToken，掩码不含明文", () => {
    seedProvider(PLAIN_TOKEN);
    const map = listQuotaAdminTokensForDisplay();
    const d = map.get(PROVIDER);
    expect(d?.hasToken).toBe(true);
    expect(d?.maskedToken).toContain("••••");
    expect(d?.maskedToken).not.toContain(PLAIN_TOKEN);
    expect(d?.maskedToken.endsWith(PLAIN_TOKEN.slice(-4))).toBe(true);
  });

  test("坏密文（v1: 前缀但 GCM 校验失败）→ hasToken true 但掩码为空（不拖垮列表读链）", () => {
    seedProvider("");
    // 40 字节垃圾：过 iv+tag 布局长度，但 auth tag 对不上 → decryptSecret 抛错
    const garbage = `v1:${Buffer.from(new Uint8Array(40).fill(7)).toString("base64")}`;
    deviceDb
      .update(deviceCloudProviders)
      .set({ adminToken: garbage })
      .where(eq(deviceCloudProviders.id, PROVIDER))
      .run();
    const d = listQuotaAdminTokensForDisplay().get(PROVIDER);
    expect(d?.hasToken).toBe(true);
    expect(d?.maskedToken).toBe("");
  });
});

describe("备份作用域", () => {
  test("account_quota_bindings 已随账号绑定机制移除，不得再登记", () => {
    for (const scope of BACKUP_SCOPES) {
      expect(scope.tables).not.toContain("account_quota_bindings");
    }
  });
});
