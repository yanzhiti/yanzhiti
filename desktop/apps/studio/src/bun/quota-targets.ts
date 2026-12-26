/**
 * 积分拉取目标（设备级管理员凭据 × 当前登录账号）。
 *
 * 数据分层（单一事实源，不能出现第二个积分数据源）：
 * - 设备库 `cloud_providers.quota_api` + `admin_token`：站点管理员的系统访问
 *   令牌（密文，需 user:read / log:read 权限），跨登录账号共享一把 —— 由
 *   0004 设备迁移把旧 `quota_token` 原样改名而来，密文与解密逻辑不变。
 * - 站点用户按「登录账号登录名（accounts.external_id）== 站点 username」精确
 *   匹配（忽略大小写），匹配不到就视为该账号未绑定（fail-closed：绝不显示
 *   任何人的余额）。
 *
 * adminToken 明文只在主进程出现；`listQuotaAdminTokensForDisplay()` 只给掩码，
 * 这份数据不经过 settings 的 getAllSettings 回传链，明文不会漏到 webview / CLI。
 *
 * 三个 quota RPC（quotaStatus / quotaProbe / quotaLogs）统一通过
 * `listQuotaTargets()` 取目标，禁止任何调用方绕过它直读设备库令牌列。
 */

import { eq } from "drizzle-orm";

import { deviceDb, getActiveAccountId } from "./db";
import { accounts, deviceCloudProviders } from "./db/device-schema";
import { getGuestAccountId } from "./paths";
import { decryptSecret, isEncryptedSecret } from "./secrets";
import { logEvent } from "./app-log";

export type QuotaTarget = {
  providerId: string;
  providerName: string;
  baseUrl: string;
  /** 站点管理员系统访问令牌明文，仅主进程内使用。 */
  adminToken: string;
  /** 当前账号 id：缓存键必须带上它，防账号切换串号。 */
  accountId: string;
  /** 登录账号在站点上的用户名（= 应用登录名，取 external_id），供按用户匹配余额与明细。 */
  siteUsername: string;
};

export type QuotaAdminDisplay = {
  providerId: string;
  hasToken: boolean;
  maskedToken: string;
};

/** 未登录时账号库是 guest 库，guest 也是一个独立账号，同样按用户名匹配。 */
export function currentQuotaAccountId(): string {
  return getActiveAccountId() ?? getGuestAccountId();
}

function maskToken(token: string): string {
  const s = token.trim();
  if (!s) return "";
  return `••••${s.length <= 4 ? s : s.slice(-4)}`;
}

/**
 * 登录账号的站点用户名：优先 `accounts.external_id`（Casdoor 登录名，站点侧
 * 唯一；将来手机号登录即手机号），旧行缺登录名时回退 display_name。
 * guest 等未登记进 accounts 的账号回退 accountId —— 它必然匹配不到站点用户，
 * 自然落入「未绑定」空态，不会误显示任何人的余额。
 */
function lookupSiteUsername(accountId: string): string {
  const row = deviceDb.select().from(accounts).where(eq(accounts.accountId, accountId)).get();
  // 匹配键优先 external_id（Casdoor 登录名，站点侧唯一；将来手机号登录即手机号）。
  // display_name 可重复，只在旧行缺登录名时兜底。
  return (row?.externalId || row?.displayName || accountId).trim();
}

/**
 * 当前可用的积分拉取目标：quota_api=newapi 且配置了管理员令牌的服务商 × 当前账号。
 * 地址为空 / 令牌为空 / 解密失败都不产出目标，也不回退任何旧配置。
 */
export function listQuotaTargets(): QuotaTarget[] {
  const accountId = currentQuotaAccountId();
  const siteUsername = lookupSiteUsername(accountId);
  const providers = deviceDb.select().from(deviceCloudProviders).all();
  const out: QuotaTarget[] = [];
  for (const row of providers) {
    if ((row.quotaApi ?? "") !== "newapi") continue;
    if (!row.baseUrl.trim()) continue;
    const cipher = (row.adminToken ?? "").trim();
    if (!cipher) continue;
    // 该列只允许存 v1: 密文（写入路径一律 encryptSecret）。裸明文 = 脏数据，
    // 绝不当令牌用（decryptSecret 对非密文是透传，不设守卫会把脏数据放行）。
    if (!isEncryptedSecret(cipher)) {
      logEvent({
        level: "error",
        source: "app",
        event: "quota.admin.decrypt-failed",
        message: "管理员令牌不是合法密文（脏数据），跳过该服务商",
        detail: { providerId: row.id, accountId },
      });
      continue;
    }
    let token: string;
    try {
      token = decryptSecret(cipher).trim();
    } catch (e) {
      logEvent({
        level: "error",
        source: "app",
        event: "quota.admin.decrypt-failed",
        message: `管理员令牌解密失败，跳过该服务商：${String(e)}`,
        detail: { providerId: row.id, accountId },
      });
      continue;
    }
    if (!token) continue;
    out.push({
      providerId: row.id,
      providerName: row.name,
      baseUrl: row.baseUrl,
      adminToken: token,
      accountId,
      siteUsername,
    });
  }
  return out;
}

/** 供服务商列表回显：只有掩码，明文令牌不离开主进程。 */
export function listQuotaAdminTokensForDisplay(): Map<string, QuotaAdminDisplay> {
  const result = new Map<string, QuotaAdminDisplay>();
  const accountId = currentQuotaAccountId();
  for (const row of deviceDb.select().from(deviceCloudProviders).all()) {
    if ((row.quotaApi ?? "") !== "newapi") continue;
    const cipher = (row.adminToken ?? "").trim();
    if (!cipher || !isEncryptedSecret(cipher)) continue;
    let masked = "";
    try {
      masked = maskToken(decryptSecret(cipher));
    } catch (e) {
      logEvent({
        level: "error",
        source: "app",
        event: "quota.admin.decrypt-failed",
        message: `管理员令牌解密失败，按未配置展示：${String(e)}`,
        detail: { providerId: row.id, accountId },
      });
    }
    result.set(row.id, { providerId: row.id, hasToken: true, maskedToken: masked });
  }
  return result;
}
