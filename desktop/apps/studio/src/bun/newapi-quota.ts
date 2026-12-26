/**
 * New API 积分统计：用**系统访问令牌**调管理接口，拉真实扣费数据。
 *
 * 为什么不本地折算：New API 的倍率（模型倍率 / 补全倍率 / 分组倍率）在站点后台
 * 随时可调，本地抄一份必然漂移；站点自己扣的数才是权威口径。代价是需要站点
 * 管理员的系统访问令牌（需勾 user:read / log:read / billing:read 权限——最后一项
 * 读订阅套餐；`sk-` 开头的 API Key 调不了 /api 管理接口，两者不是一回事）。
 *
 * 数据来源（new-api / one-api 系的标准接口）：
 * - `GET /api/user/self`            → 令牌归属者（管理员）id + 自查余额
 * - `GET /api/user/search?keyword=` → 管理员按用户名搜用户；应用拿登录账号的
 *   登录名（accounts.external_id，站点侧唯一）精确匹配站点 username，余额与明细
 *   都取匹配用户的（每个登录账号各自看到自己的分，匹配不到 = 未绑定，绝不显示
 *   别人的余额）
 * - `GET /api/log/self?type=0`      → 消费日志明细（分页），取第一页做「最近扣费」
 * - `GET /api/log/?username=`       → 管理员按用户名过滤的明细（匹配模式用这个）
 *                                     并就地聚合出今日 / 本月消耗（站点接口
 *                                     /api/data/self 的聚合形状在各个分叉版本里
 *                                     不一致，日志是唯一稳定形状）。
 * - `GET /api/subscription/admin/plans`                 → 站点原生订阅套餐目录
 *   （billing:read）：套餐名 / 总点数 / 时长，Trae 式权益卡的数据源。
 * - `GET /api/subscription/admin/users/:id/subscriptions`（billing:read）→ 匹配
 *   用户的订阅实例（amount_total / amount_used / 到期 / 重置周期）。站点扣费
 *   默认 subscription_first：订阅额度先行、钱包兜底，所以权益进度必须读订阅
 *   本身，只看钱包余额对订阅用户是错的。订阅拉取失败不影响余额展示（fail-open）。
 *
 * 解析函数（parseUserSelf / parseLogItems / sumQuotaInWindow / parseSubscriptionPlans /
 * parseUserSubscriptions / resolveActiveSubscription）与网络无关，
 * 单测直接喂 JSON 快照，不打桩 fetch。
 *
 * 鉴权：管理令牌放 `Authorization` 头，**不带 Bearer 前缀**——new-api 的中间件
 * 会剥掉可选的 "Bearer "，裸令牌在所有分叉版本上都能过。
 */

import { logEvent } from "./app-log";
import type {
  QuotaLogEntry,
  QuotaLogsProviderResult,
  QuotaPlanBrief,
  QuotaProviderStatus,
  QuotaSubscriptionInfo,
} from "../shared/cloud-providers";
import { derivePurchaseUrl } from "../shared/cloud-providers";

/** 管理接口前缀：去掉 base 末尾的 /v1 版本段（对话地址常填到 /v1，管理接口在站点根）。 */
export function quotaApiBase(baseUrl: string): string {
  return baseUrl
    .trim()
    .replace(/\/+$/, "")
    .replace(/\/v\d+$/i, "");
}

/**
 * 解析 /api/user/self。成功形状：`{success:true, data:{quota, used_quota, ...}}`。
 * 令牌无效 / 未登录时站点回 `{success:false, message:"无权进行此操作…"}`——把它
 * 读出来给用户看，而不是笼统一句 "请求失败"。
 */
export function parseUserSelf(payload: unknown):
  | {
      ok: true;
      quota: number;
      usedQuota: number;
      /** 令牌归属者的用户 id（新版站点响应里带，供 New-Api-User 头）。 */
      adminId?: number;
      adminUsername?: string;
    }
  | { ok: false; reason: string } {
  const body = payload as
    | {
        success?: boolean;
        message?: string;
        data?: { quota?: unknown; used_quota?: unknown; id?: unknown; username?: unknown };
      }
    | undefined;
  if (!body || typeof body !== "object") return { ok: false, reason: "响应不是 JSON 对象" };
  if (body.success === false) {
    return { ok: false, reason: body.message || "站点拒绝了这次请求（令牌可能无效）" };
  }
  const data = body.data;
  if (!data || typeof data !== "object") return { ok: false, reason: "响应里没有 user 数据" };
  const quota = typeof data.quota === "number" ? data.quota : Number(data.quota);
  const usedQuota = typeof data.used_quota === "number" ? data.used_quota : Number(data.used_quota);
  if (!Number.isFinite(quota) || !Number.isFinite(usedQuota)) {
    return { ok: false, reason: "quota / used_quota 字段缺失或不是数字" };
  }
  const rawId = typeof data.id === "number" ? data.id : Number(data.id);
  const adminId = Number.isInteger(rawId) && rawId > 0 ? rawId : undefined;
  const adminUsername =
    typeof data.username === "string" && data.username.trim() ? data.username.trim() : undefined;
  return { ok: true, quota, usedQuota: usedQuota || 0, adminId, adminUsername };
}

/**
 * 解析 /api/user/search?keyword=（管理员接口）。规则：站点 username 与登录账号
 * 用户名精确相等（忽略大小写）才算匹配 —— 0 个 = 该账号未绑定；多于 1 个 =
 * 配置歧义。两者都 fail-closed 拒绝显示，绝不挑第一个。
 */
export function parseUserSearch(
  payload: unknown,
  siteUsername: string,
):
  | {
      ok: true;
      /** 站点用户 id（管理接口按 id 查订阅，必须有）。 */
      id: number;
      username: string;
      quota: number;
      usedQuota: number;
    }
  | { ok: false; reason: string } {
  const body = payload as { success?: boolean; message?: string; data?: unknown } | undefined;
  if (!body || typeof body !== "object") {
    return { ok: false, reason: "用户搜索响应不是 JSON 对象" };
  }
  if (body.success === false) {
    return {
      ok: false,
      reason: body.message || "站点拒绝了用户搜索（管理员令牌可能缺少 user:read 权限）",
    };
  }
  let items: unknown = body.data;
  if (
    body.data &&
    typeof body.data === "object" &&
    Array.isArray((body.data as { items?: unknown }).items)
  ) {
    items = (body.data as { items: unknown[] }).items;
  }
  if (!Array.isArray(items)) return { ok: false, reason: "用户搜索响应里没有用户列表" };
  const want = siteUsername.trim().toLowerCase();
  const hits: Array<{ id: number; username: string; quota: number; usedQuota: number }> = [];
  for (const raw of items as unknown[]) {
    if (!raw || typeof raw !== "object") continue;
    const o = raw as Record<string, unknown>;
    const username = typeof o.username === "string" ? o.username.trim() : "";
    if (!username || username.toLowerCase() !== want) continue;
    const quota = typeof o.quota === "number" ? o.quota : Number(o.quota);
    const usedQuota = typeof o.used_quota === "number" ? o.used_quota : Number(o.used_quota);
    if (!Number.isFinite(quota) || !Number.isFinite(usedQuota)) continue;
    const rawId = typeof o.id === "number" ? o.id : Number(o.id);
    const id = Number.isInteger(rawId) && rawId > 0 ? rawId : 0;
    hits.push({ id, username, quota, usedQuota: usedQuota || 0 });
  }
  if (hits.length === 0) {
    return {
      ok: false,
      reason: `站点上没有与登录账号「${siteUsername.trim()}」同名的用户——请在站点后台创建同名用户（站点用户名 = 应用登录名，购买套餐后积分入到此用户）`,
    };
  }
  if (hits.length > 1) {
    return {
      ok: false,
      reason: `站点上有 ${hits.length} 个同名用户「${siteUsername.trim()}」，无法确定归属（请在站点后台改名去重）`,
    };
  }
  const hit = hits[0]!;
  return {
    ok: true,
    id: hit.id,
    username: hit.username,
    quota: hit.quota,
    usedQuota: hit.usedQuota,
  };
}

/** 日志条目形状兼容：新版包在 `data.items` 里，旧版直接是 `data` 数组。 */
export function parseLogItems(payload: unknown): QuotaLogEntry[] {
  const body = payload as { data?: unknown } | undefined;
  let items: unknown;
  if (Array.isArray(body?.data)) {
    items = body.data;
  } else if (
    body?.data &&
    typeof body.data === "object" &&
    Array.isArray((body.data as { items?: unknown }).items)
  ) {
    items = (body.data as { items: unknown[] }).items;
  } else if (Array.isArray(payload)) {
    items = payload;
  } else {
    return [];
  }

  const entries: QuotaLogEntry[] = [];
  for (const raw of items as unknown[]) {
    if (!raw || typeof raw !== "object") continue;
    const o = raw as Record<string, unknown>;
    // type 字段：2 = 消费（充值 / 签到也在这张表里，必须滤掉）。
    const type = typeof o.type === "number" ? o.type : 2;
    if (type !== 2) continue;
    const quota = typeof o.quota === "number" ? o.quota : Number(o.quota);
    const createdAtRaw = typeof o.created_at === "number" ? o.created_at : Number(o.created_at);
    if (!Number.isFinite(quota) || !Number.isFinite(createdAtRaw)) continue;
    // created_at 是秒级时间戳（日志表惯例）；防御性的毫秒值直接透传。
    const createdAt = createdAtRaw > 1e12 ? createdAtRaw : createdAtRaw * 1000;
    entries.push({
      createdAt,
      modelName: typeof o.model_name === "string" ? o.model_name : "",
      quota,
      promptTokens: typeof o.prompt_tokens === "number" ? o.prompt_tokens : 0,
      completionTokens: typeof o.completion_tokens === "number" ? o.completion_tokens : 0,
    });
  }
  // 新的在前（站点按时间倒序返回，保险起见本地再排一次）。
  return entries.sort((a, b) => b.createdAt - a.createdAt);
}

/**
 * 从日志响应里发现令牌归属者的用户 ID。新版 New API（v0.9+ 按权限粒度的访问
 * 令牌）调 `/api/user/self` 必须带 `New-Api-User` 头；日志接口不要这个头，且
 * 每条记录都带 `user_id` 字段——正好用来做免配置的自动发现。
 */
export function extractUserIds(payload: unknown): number[] {
  const body = payload as { data?: unknown } | undefined;
  let items: unknown;
  if (Array.isArray(body?.data)) {
    items = body.data;
  } else if (
    body?.data &&
    typeof body.data === "object" &&
    Array.isArray((body.data as { items?: unknown }).items)
  ) {
    items = (body.data as { items: unknown[] }).items;
  } else if (Array.isArray(payload)) {
    items = payload;
  } else {
    return [];
  }
  const ids = new Set<number>();
  for (const raw of items as unknown[]) {
    if (!raw || typeof raw !== "object") continue;
    const id = (raw as Record<string, unknown>).user_id;
    const n = typeof id === "number" ? id : Number(id);
    if (Number.isInteger(n) && n > 0) ids.add(n);
  }
  return [...ids];
}

// ---------------------------------------------------------------------------
// 站点原生订阅套餐（New API SubscriptionPlan）：Trae 式权益的唯一权威口径。
// 形状（ApiSuccess 包裹）：套餐目录 data=[{plan:{...}}]，用户订阅 data=[{subscription:{...}}]。
// ---------------------------------------------------------------------------

/** 套餐目录里权益卡需要的字段。 */
export type SubscriptionPlanBrief = {
  id: number;
  title: string;
  subtitle: string;
  /** 价格（数字，币种见 currency；UI 层格式化）。 */
  priceAmount: number;
  currency: string;
  /** year/month/day/hour/custom。 */
  durationUnit: string;
  durationValue: number;
  /** 套餐总点数（0 = 不限量）。 */
  totalAmount: number;
  /** 额度重置周期（never/daily/weekly/monthly/custom）。 */
  resetPeriod: string;
};

/**
 * 解析 GET /api/subscription/admin/plans（billing:read）。
 * `data` 是 `[{plan:{...}}]` 数组；形状不对 / 字段缺失 / 已下架（enabled=false）
 * 的条目跳过，不整体失败。购买弹窗与权益进度共用这份目录。
 */
export function parseSubscriptionPlans(payload: unknown): SubscriptionPlanBrief[] {
  const body = payload as { data?: unknown } | undefined;
  const list = Array.isArray(body?.data) ? body.data : [];
  const plans: SubscriptionPlanBrief[] = [];
  for (const raw of list) {
    const plan = (raw as { plan?: unknown } | undefined)?.plan;
    if (!plan || typeof plan !== "object") continue;
    const o = plan as Record<string, unknown>;
    const id = typeof o.id === "number" ? o.id : Number(o.id);
    const title = typeof o.title === "string" ? o.title.trim() : "";
    if (!Number.isInteger(id) || id <= 0 || !title) continue;
    if (o.enabled === false) continue;
    const num = (v: unknown): number => {
      const n = typeof v === "number" ? v : Number(v);
      return Number.isFinite(n) ? n : 0;
    };
    const totalAmount = num(o.total_amount);
    plans.push({
      id,
      title,
      subtitle: typeof o.subtitle === "string" ? o.subtitle.trim() : "",
      priceAmount: num(o.price_amount),
      currency: typeof o.currency === "string" && o.currency.trim() ? o.currency.trim() : "USD",
      durationUnit: typeof o.duration_unit === "string" ? o.duration_unit : "month",
      durationValue: Math.max(1, Math.round(num(o.duration_value)) || 1),
      totalAmount: totalAmount > 0 ? totalAmount : 0,
      resetPeriod: typeof o.quota_reset_period === "string" ? o.quota_reset_period : "never",
    });
  }
  return plans;
}

/** 用户订阅实例里权益卡需要的字段（时间统一毫秒）。 */
export type UserSubscriptionBrief = {
  subscriptionId: number;
  planId: number;
  total: number;
  used: number;
  status: string;
  /** 到期（毫秒）；0 = 无期限。 */
  expiresAt: number;
  /** 下次额度重置（毫秒）；0 = 不重置。 */
  nextResetAt: number;
};

/**
 * 解析 GET /api/subscription/admin/users/:id/subscriptions（billing:read）。
 * `data` 是 `[{subscription:{...}}]` 数组；形状不对的条目跳过。
 */
export function parseUserSubscriptions(payload: unknown): UserSubscriptionBrief[] {
  const body = payload as { data?: unknown } | undefined;
  const list = Array.isArray(body?.data) ? body.data : [];
  const subs: UserSubscriptionBrief[] = [];
  for (const raw of list) {
    const sub = (raw as { subscription?: unknown } | undefined)?.subscription;
    if (!sub || typeof sub !== "object") continue;
    const o = sub as Record<string, unknown>;
    const num = (v: unknown): number => {
      const n = typeof v === "number" ? v : Number(v);
      return Number.isFinite(n) ? n : 0;
    };
    const subscriptionId = num(o.id);
    const planId = num(o.plan_id);
    if (subscriptionId <= 0 || planId <= 0) continue;
    const endSec = num(o.end_time);
    const resetSec = num(o.next_reset_time);
    subs.push({
      subscriptionId,
      planId,
      total: Math.max(0, num(o.amount_total)),
      used: Math.max(0, num(o.amount_used)),
      status: typeof o.status === "string" ? o.status : "",
      // 站点是秒级时间戳；防御性的毫秒值直接透传。
      expiresAt: endSec > 0 ? (endSec > 1e12 ? endSec : endSec * 1000) : 0,
      nextResetAt: resetSec > 0 ? (resetSec > 1e12 ? resetSec : resetSec * 1000) : 0,
    });
  }
  return subs;
}

/**
 * 从套餐目录 + 订阅实例解析出当前活跃订阅的权益快照。
 * 活跃 = status=active 且未到期。多个活跃订阅聚合记账（total/used 求和，
 * 到期取最早非零值），套餐名取剩余额度最大的那一份。
 * 没有活跃订阅返回 null（调用方按「未购买」展示钱包余额）。
 */
export function resolveActiveSubscription(
  plans: SubscriptionPlanBrief[],
  subs: UserSubscriptionBrief[],
  nowMs: number,
): QuotaSubscriptionInfo | null {
  const planById = new Map(plans.map((p) => [p.id, p]));
  const active = subs.filter(
    (s) => s.status === "active" && (s.expiresAt === 0 || s.expiresAt > nowMs),
  );
  if (active.length === 0) return null;

  let total = 0;
  let used = 0;
  let expiresAt = 0;
  let nextResetAt = 0;
  let primary: UserSubscriptionBrief | null = null;
  for (const s of active) {
    total += s.total;
    used += s.used;
    if (s.expiresAt > 0 && (expiresAt === 0 || s.expiresAt < expiresAt)) expiresAt = s.expiresAt;
    if (s.nextResetAt > 0 && (nextResetAt === 0 || s.nextResetAt < nextResetAt))
      nextResetAt = s.nextResetAt;
    if (!primary || s.total - s.used > primary.total - primary.used) primary = s;
  }
  const title = primary
    ? (planById.get(primary.planId)?.title ?? `套餐 #${primary.planId}`)
    : "订阅套餐";
  return {
    planTitle: title,
    totalPoints: total,
    usedPoints: used,
    remainingPoints: Math.max(0, total - used),
    expiresAt,
    nextResetAt,
  };
}

/** 区间内消耗合计：start 含、end 不含（本地时区日起点由调用方算好传入）。 */
export function sumQuotaInWindow(entries: QuotaLogEntry[], startMs: number, endMs: number): number {
  return entries
    .filter((e) => e.createdAt >= startMs && e.createdAt < endMs)
    .reduce((sum, e) => sum + e.quota, 0);
}

/** 本地时区当天 0 点。 */
export function startOfToday(now = Date.now()): number {
  const d = new Date(now);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
}

/** 本地时区本月 1 号 0 点。 */
export function startOfThisMonth(now = Date.now()): number {
  const d = new Date(now);
  d.setDate(1);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
}

export type FetchNewApiQuotaInput = {
  baseUrl: string;
  token: string;
  /**
   * 登录账号在站点上的用户名（display_name）。提供时走「管理员令牌按用户名
   * 精确匹配站点用户」模式：余额与明细都取匹配用户的；不提供则只查令牌
   * 归属者自己（自查模式）。
   */
  siteUsername?: string;
  /** 今日 / 本月聚合要往前翻多少天日志（默认 45 天，覆盖整个上月窗口）。 */
  lookbackDays?: number;
  timeoutMs?: number;
};

export type FetchNewApiQuotaResult =
  | {
      ok: true;
      balanceQuota: number;
      usedQuota: number;
      todayQuota: number;
      monthQuota: number;
      recent: QuotaLogEntry[];
      /** 当前活跃订阅套餐（Trae 式权益口径）；无订阅 / 订阅拉取失败时缺省。 */
      subscription?: QuotaSubscriptionInfo;
      /** 站点套餐目录（购买弹窗数据源）；订阅接口不可用时为空数组。 */
      plans: QuotaPlanBrief[];
      /** 升级/购买入口（站点地址派生的 /wallet 页）。 */
      purchaseUrl: string;
    }
  | { ok: false; error: string };

async function getJson(
  url: string,
  token: string,
  timeoutMs: number,
  userId?: number,
): Promise<unknown> {
  const headers: Record<string, string> = { Authorization: token.trim() };
  // 新版 New API（v0.9+ 的按权限粒度访问令牌）要求管理调用带上用户 ID 头，
  // 与令牌归属者一致才放行；旧版不认这个头，多带无害。
  if (userId !== undefined) headers["New-Api-User"] = String(userId);
  const res = await fetch(url, { headers, signal: AbortSignal.timeout(timeoutMs) });
  if (res.status === 401 || res.status === 403) {
    // 403 常见原因是访问令牌缺权限：新版会回 JSON，缺失权限名在 message_params.scope
    // （如 profile:read）——透传给用户，让他知道去站点后台勾哪个权限。
    let detail = "";
    try {
      const body = (JSON.parse((await res.text()).replace(/^\uFEFF/, "").trim()) ?? {}) as {
        code?: string;
        message?: string;
        message_params?: { scope?: string };
      };
      if (body.code === "ACCESS_TOKEN_SCOPE_DENIED" && body.message_params?.scope) {
        detail = `（访问令牌缺少 "${body.message_params.scope}" 权限——去站点后台「安全与访问」编辑这个令牌，补上对应的「查看」权限）`;
      } else if (body.message) {
        detail = `（${body.message}）`;
      }
    } catch {
      /* 响应体不是 JSON 就用通用文案 */
    }
    throw new Error(`令牌无效或没有权限（HTTP ${res.status}）${detail}`);
  }
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const text = (await res.text()).replace(/^\uFEFF/, "").trim();
  try {
    return JSON.parse(text);
  } catch {
    const type = (res.headers.get("content-type") ?? "").split(";")[0]!.trim();
    throw new Error(
      /html/i.test(type) || text.startsWith("<")
        ? "返回的是网页而不是接口（地址可能不对）"
        : `响应不是 JSON：${text.slice(0, 120)}`,
    );
  }
}

/** 秒级时间戳参数（管理接口全部吃秒）。 */
function sec(ms: number): number {
  return Math.floor(ms / 1000);
}

/**
 * 拉一个 New API 服务商的积分快照。日志按页翻到 lookbackDays 前，拿全今日 +
 * 本月的消耗；页数超限（1 页 100 条 × 最多 45 页）就按已拉到的算并在 error 里
 * 说明「明细过大，聚合不完整」。
 */
export async function fetchNewApiQuota(
  input: FetchNewApiQuotaInput,
): Promise<FetchNewApiQuotaResult> {
  const base = quotaApiBase(input.baseUrl);
  const token = input.token.trim();
  const timeoutMs = input.timeoutMs ?? 10_000;
  if (!base) return { ok: false, error: "缺少服务地址" };
  if (!token) return { ok: false, error: "缺少系统访问令牌" };

  try {
    const lookbackDays = input.lookbackDays ?? 45;
    const since = startOfThisMonth() - (lookbackDays > 31 ? (lookbackDays - 31) * 86_400_000 : 0);
    const dayStart = startOfToday();
    const monthStart = startOfThisMonth();

    // 1) 令牌归属者：裸调 /api/user/self（实测缺省头各分叉都放行），拿到
    //    管理员自己的 id —— 后续管理接口的 New-Api-User 头就用它。
    //    令牌无效在这里（401/403）会暴露。
    const userSelf = parseUserSelf(await getJson(`${base}/api/user/self`, token, timeoutMs));
    if (!userSelf.ok) return { ok: false, error: userSelf.reason };

    // 2) 按登录账号用户名精确匹配站点用户（管理员令牌模式）。匹配不到 /
    //    多个同名都 fail-closed 报错，绝不显示别人的余额。
    let balanceQuota = userSelf.quota;
    let usedQuota = userSelf.usedQuota;
    let logUsername: string | undefined;
    let subscription: QuotaSubscriptionInfo | undefined;
    let plans: QuotaPlanBrief[] = [];
    if (input.siteUsername?.trim()) {
      const matched = parseUserSearch(
        await getJson(
          `${base}/api/user/search?keyword=${encodeURIComponent(input.siteUsername.trim())}`,
          token,
          timeoutMs,
          userSelf.adminId,
        ),
        input.siteUsername,
      );
      if (!matched.ok) return { ok: false, error: matched.reason };
      balanceQuota = matched.quota;
      usedQuota = matched.usedQuota;
      logUsername = matched.username;

      // 2.5) 站点原生订阅套餐：扣费默认 subscription_first（订阅额度先行、
      //      钱包兜底），权益进度必须读订阅本身。订阅查询按用户 id 走，站点
      //      响应缺 id（旧分叉）时跳过拉取，避免打到 /users/0/subscriptions。
      //      拉取失败（令牌缺 billing:read / 旧版本站点没有订阅功能）不影响
      //      余额展示：记日志后照常返回余额。
      if (matched.id > 0) {
        try {
          const [plansPayload, subsPayload] = await Promise.all([
            getJson(`${base}/api/subscription/admin/plans`, token, timeoutMs, userSelf.adminId),
            getJson(
              `${base}/api/subscription/admin/users/${matched.id}/subscriptions`,
              token,
              timeoutMs,
              userSelf.adminId,
            ),
          ]);
          const parsedPlans = parseSubscriptionPlans(plansPayload);
          plans = parsedPlans;
          subscription =
            resolveActiveSubscription(
              parsedPlans,
              parseUserSubscriptions(subsPayload),
              Date.now(),
            ) ?? undefined;
        } catch (e) {
          logEvent({
            level: "warn",
            source: "app",
            event: "newapi-subscription-fetch-failed",
            message: `订阅套餐拉取失败（余额照常展示）：${e instanceof Error ? e.message : String(e)}`,
            detail: { baseUrl: base, siteUsername: input.siteUsername },
          });
        }
      }
    }

    // 3) 消费日志：匹配到站点用户走管理员接口按 username 过滤（取该用户自己的
    //    明细）；自查模式走 /api/log/self。都不强求 New-Api-User 头，带上
    //    管理员 id 兼容更严格的分叉。
    const aggregated: QuotaLogEntry[] = [];
    const recent: QuotaLogEntry[] = [];
    const pageSize = 100;
    const maxPages = 45;
    const logUrl = (page: number): string =>
      logUsername
        ? `${base}/api/log/?p=${page}&page_size=${pageSize}&type=0&username=${encodeURIComponent(logUsername)}&start_timestamp=${sec(since)}&end_timestamp=${sec(Date.now() + 60_000)}`
        : `${base}/api/log/self?p=${page}&page_size=${pageSize}&type=0&start_timestamp=${sec(since)}&end_timestamp=${sec(Date.now() + 60_000)}`;
    for (let page = 1; page <= maxPages; page++) {
      const payload = await getJson(logUrl(page), token, timeoutMs, userSelf.adminId);
      const logs = parseLogItems(payload);
      if (logs.length === 0) break;
      aggregated.push(...logs);
      if (page === 1) recent.push(...logs.slice(0, 10));
      // 这一页最老的记录已经越过本月 1 号：本月数据齐了，停。
      const oldest = logs[logs.length - 1]!.createdAt;
      if (oldest < monthStart) break;
      // 不满一页 = 已经翻到最后：再翻必然是空页，省一次请求。
      if (logs.length < pageSize) break;
    }

    const now = Date.now();
    return {
      ok: true,
      balanceQuota,
      usedQuota,
      todayQuota: sumQuotaInWindow(aggregated, dayStart, now + 60_000),
      monthQuota: sumQuotaInWindow(aggregated, monthStart, now + 60_000),
      recent,
      plans,
      subscription,
      purchaseUrl: derivePurchaseUrl(input.baseUrl),
    };
  } catch (e) {
    const error = e instanceof Error ? e.message : String(e);
    logEvent({
      level: "warn",
      source: "app",
      event: "newapi-quota-fetch-failed",
      message: `New API 积分拉取失败：${error}`,
      detail: { baseUrl: base },
    });
    return { ok: false, error };
  }
}

// ---------------------------------------------------------------------------
// 缓存层：顶栏 60s 轮询，不能每次都打满三个接口。按 accountId + providerId
// 缓存快照 / 错误，TTL 内直接回缓存；同目标的并发请求合并成一次在途 fetch。
// 账号维度是强制的：积分令牌属于登录账号，切换账号后沿用单键缓存会把
// A 账号的余额快照回给 B 账号。
//
// 失效规则（唯一入口 invalidateQuotaCaches / invalidateAllQuotaCaches）：
// 令牌变更、账号切换、手动强制刷新都必须走它。它同时清快照与明细，并 bump
// 该账号的 epoch —— 失效前已发出的在途请求完成时若 epoch 已变，结果仍返回
// 给当时的调用方但**不写回缓存**，避免旧数据把刚刷新出的新值盖掉。
// ---------------------------------------------------------------------------

const TTL_MS = 60_000;

type CacheSlot = {
  status: QuotaProviderStatus;
  fetchedAt: number;
  inflight?: Promise<QuotaProviderStatus>;
};

const cache = new Map<string, CacheSlot>();

/** 每个账号的缓存代次：失效时 +1，用来丢弃失效前已发出的在途回写。 */
const epochs = new Map<string, number>();

function epochOf(accountId: string): number {
  return epochs.get(accountId) ?? 0;
}

function bumpEpoch(accountId: string): void {
  epochs.set(accountId, epochOf(accountId) + 1);
}

/** 供测试重置缓存态。 */
export function resetQuotaCache(): void {
  invalidateAllQuotaCaches();
}

function buildStatus(
  providerId: string,
  providerName: string,
  baseUrl: string,
  result: FetchNewApiQuotaResult,
): QuotaProviderStatus {
  const base = {
    providerId,
    providerName,
    // 购买入口由站点地址派生（/wallet），失败快照也带上（升级按钮不因断网置灰）。
    purchaseUrl: derivePurchaseUrl(baseUrl),
    fetchedAt: Date.now(),
  };
  if (result.ok) {
    return {
      ...base,
      ok: true,
      balanceQuota: result.balanceQuota,
      usedQuota: result.usedQuota,
      todayQuota: result.todayQuota,
      monthQuota: result.monthQuota,
      recent: result.recent,
      plans: result.plans,
      ...(result.subscription ? { subscription: result.subscription } : {}),
    };
  }
  return {
    ...base,
    ok: false,
    error: result.error,
    balanceQuota: 0,
    usedQuota: 0,
    todayQuota: 0,
    monthQuota: 0,
    recent: [],
    plans: [],
  };
}

/**
 * 取一个服务商的积分状态：TTL 内回缓存，过期重新拉。失败也会被缓存
 * （配 60s 的失败 TTL，避免站点暂时不可达时顶栏每秒都在重试打爆它）。
 */
export async function getQuotaStatusFor(
  accountId: string,
  providerId: string,
  providerName: string,
  baseUrl: string,
  token: string,
  siteUsername?: string,
): Promise<QuotaProviderStatus> {
  const cacheKey = `${accountId}|${providerId}`;
  const slot = cache.get(cacheKey);
  if (slot && Date.now() - slot.fetchedAt < TTL_MS) return slot.status;
  if (slot?.inflight) return slot.inflight;

  const epoch = epochOf(accountId);
  const store = (status: QuotaProviderStatus): QuotaProviderStatus => {
    // 失效后旧在途请求不得回写：epoch 变了就丢掉这次缓存写入。
    if (epochOf(accountId) === epoch) cache.set(cacheKey, { status, fetchedAt: Date.now() });
    return status;
  };
  const inflight = fetchNewApiQuota({ baseUrl, token, siteUsername })
    .then((result) => store(buildStatus(providerId, providerName, baseUrl, result)))
    .catch((e: unknown) => {
      // fetchNewApiQuota 自己不抛（内部已兜住）；这里只是双保险，失败也进缓存。
      return store(
        buildStatus(providerId, providerName, baseUrl, {
          ok: false,
          error: e instanceof Error ? e.message : String(e),
        }),
      );
    });
  cache.set(cacheKey, { ...(slot ?? { status: null as never, fetchedAt: 0 }), inflight });
  return inflight;
}

// 统一失效入口（invalidateQuotaCaches / invalidateAllQuotaCaches）见文件末尾：
// 快照与明细必须一起失效，任何调用方都不得再自己 delete 单个缓存键。

// ---------------------------------------------------------------------------
// 扣费明细按时间范围拉取（用量管理页「今天 / 7 天 / 30 天 + 日期范围」工具条）。
// 与积分快照分开：明细可能翻几十页，TTL 内按（服务商 × 窗口）缓存，切预设不重拉。
// ---------------------------------------------------------------------------

export type FetchNewApiLogsInput = {
  baseUrl: string;
  token: string;
  startMs: number;
  endMs: number;
  /** 登录账号的站点用户名：提供时走管理员接口按 username 过滤明细。 */
  siteUsername?: string;
  /** 最多翻多少页（1 页 100 条，默认 20 页 = 2000 条明细）。 */
  maxPages?: number;
  timeoutMs?: number;
};

export type FetchNewApiLogsResult =
  | { ok: true; entries: QuotaLogEntry[]; truncated: boolean }
  | { ok: false; error: string };

/**
 * 拉一个服务商在 [startMs, endMs] 窗口内的消费日志明细，按页翻到窗口起点。
 * 超过 maxPages 仍未翻完就停在已拉到的部分并标 truncated（页面会照实提示）。
 */
export async function fetchNewApiLogs(input: FetchNewApiLogsInput): Promise<FetchNewApiLogsResult> {
  const base = quotaApiBase(input.baseUrl);
  const token = input.token.trim();
  const timeoutMs = input.timeoutMs ?? 10_000;
  if (!base) return { ok: false, error: "缺少服务地址" };
  if (!token) return { ok: false, error: "缺少系统访问令牌" };
  const maxPages = input.maxPages ?? 20;

  try {
    const entries: QuotaLogEntry[] = [];
    let truncated = false;
    // 管理员按用户名过滤的明细：先拿令牌归属者 id（New-Api-User 头），再走
    // /api/log/?username= —— 明细就是匹配用户自己的，不是管理员的。
    let headerId: number | undefined;
    let logUrl = (page: number): string =>
      `${base}/api/log/self?p=${page}&page_size=100&type=0&start_timestamp=${sec(input.startMs)}&end_timestamp=${sec(input.endMs)}`;
    if (input.siteUsername?.trim()) {
      const userSelf = parseUserSelf(await getJson(`${base}/api/user/self`, token, timeoutMs));
      if (!userSelf.ok) return { ok: false, error: userSelf.reason };
      headerId = userSelf.adminId;
      const u = encodeURIComponent(input.siteUsername.trim());
      logUrl = (page: number): string =>
        `${base}/api/log/?p=${page}&page_size=100&type=0&username=${u}&start_timestamp=${sec(input.startMs)}&end_timestamp=${sec(input.endMs)}`;
    }
    for (let page = 1; page <= maxPages; page++) {
      const payload = await getJson(logUrl(page), token, timeoutMs, headerId);
      const logs = parseLogItems(payload);
      if (logs.length === 0) break;
      entries.push(...logs);
      // 不满一页 = 已经翻到最后。
      if (logs.length < 100) break;
      // 这一页最老的记录已经越过窗口起点：窗口数据齐了。
      const oldest = logs[logs.length - 1]!.createdAt;
      if (oldest < input.startMs) break;
      if (page === maxPages) truncated = true;
    }
    // 服务端窗口截断已生效，这里只做防御性过滤 + 稳定排序（新的在前）。
    const inWindow = entries.filter(
      (e) => e.createdAt >= input.startMs && e.createdAt <= input.endMs,
    );
    inWindow.sort((a, b) => b.createdAt - a.createdAt);
    return { ok: true, entries: inWindow, truncated };
  } catch (e) {
    const error = e instanceof Error ? e.message : String(e);
    logEvent({
      level: "warn",
      source: "app",
      event: "newapi-logs-fetch-failed",
      message: `New API 扣费明细拉取失败：${error}`,
      detail: { baseUrl: base },
    });
    return { ok: false, error };
  }
}

const LOGS_TTL_MS = 60_000;
/** 缓存键上限：日期范围是自由组合的，超过就整体清掉，防内存慢慢涨。 */
const LOGS_CACHE_MAX_KEYS = 50;

const logsCache = new Map<string, { result: FetchNewApiLogsResult; fetchedAt: number }>();

/**
 * 取一个服务商在窗口内的明细：60s TTL 内回缓存（切预设 / 重进页面不打站点）。
 * 失败同样进缓存，避免站点不可达时页面每次切换都重试。
 */
export async function getQuotaLogsFor(
  accountId: string,
  providerId: string,
  providerName: string,
  baseUrl: string,
  token: string,
  startMs: number,
  endMs: number,
  siteUsername?: string,
): Promise<QuotaLogsProviderResult> {
  const build = (result: FetchNewApiLogsResult, cachedAt: number): QuotaLogsProviderResult => {
    const base = { providerId, providerName, fetchedAt: cachedAt };
    if (result.ok) {
      return { ...base, ok: true, entries: result.entries, truncated: result.truncated };
    }
    return { ...base, ok: false, error: result.error, entries: [], truncated: false };
  };

  const key = `${accountId}|${providerId}|${startMs}|${endMs}`;
  const slot = logsCache.get(key);
  if (slot && Date.now() - slot.fetchedAt < LOGS_TTL_MS) {
    return build(slot.result, slot.fetchedAt);
  }
  if (logsCache.size >= LOGS_CACHE_MAX_KEYS) logsCache.clear();
  const epoch = epochOf(accountId);
  const result = await fetchNewApiLogs({ baseUrl, token, startMs, endMs, siteUsername });
  // 与快照同一条规则：失效前发出的在途明细不得覆盖刷新后的新数据。
  if (epochOf(accountId) === epoch) logsCache.set(key, { result, fetchedAt: Date.now() });
  return build(result, Date.now());
}

/** 供测试重置明细缓存态。 */
export function resetQuotaLogsCache(): void {
  invalidateAllQuotaCaches();
}

// ---------------------------------------------------------------------------
// 缓存失效的唯一规则入口。
// ---------------------------------------------------------------------------

/**
 * 按账号失效积分缓存：快照 + 明细一起清（可选只清某个服务商），并 bump 代次让
 * 在途请求失效。令牌保存/停用/删除、手动强制刷新都走这里，避免「快照刷新了、
 * 明细还是旧的」这类半失效状态。绝不碰其它账号的缓存键。
 */
export function invalidateQuotaCaches(accountId: string, providerId?: string): void {
  bumpEpoch(accountId);
  const prefix = `${accountId}|`;
  for (const key of [...cache.keys()]) {
    if (key.startsWith(prefix) && (!providerId || key === `${prefix}${providerId}`)) {
      cache.delete(key);
    }
  }
  for (const key of [...logsCache.keys()]) {
    if (key.startsWith(prefix) && (!providerId || key.startsWith(`${prefix}${providerId}|`))) {
      logsCache.delete(key);
    }
  }
}

/** 账号切换 / 登出：所有账号一律失效（fail-closed，宁可多拉一次也不串号）。 */
export function invalidateAllQuotaCaches(): void {
  const ids = new Set<string>(epochs.keys());
  for (const key of [...cache.keys(), ...logsCache.keys()]) ids.add(key.split("|")[0]!);
  for (const id of ids) bumpEpoch(id);
  cache.clear();
  logsCache.clear();
}
