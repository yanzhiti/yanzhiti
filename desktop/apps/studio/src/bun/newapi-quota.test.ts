import { afterEach, describe, expect, test } from "bun:test";

import {
  extractUserIds,
  fetchNewApiQuota,
  getQuotaLogsFor,
  getQuotaStatusFor,
  invalidateAllQuotaCaches,
  invalidateQuotaCaches,
  parseLogItems,
  parseSubscriptionPlans,
  parseUserSearch,
  parseUserSelf,
  parseUserSubscriptions,
  quotaApiBase,
  resetQuotaCache,
  resolveActiveSubscription,
  startOfThisMonth,
  startOfToday,
  sumQuotaInWindow,
} from "./newapi-quota";

// ---------------------------------------------------------------------------
// New API 积分统计：解析层与网络无关（单测直接喂 JSON 快照），网络层用桩 fetch
// 钉住「三个接口各调一次 / 翻页停机条件 / 缓存 TTL」三条链路。
// ---------------------------------------------------------------------------

const DAY = 86_400_000;

afterEach(() => {
  resetQuotaCache();
});

describe("quotaApiBase", () => {
  test("去掉末尾斜杠与 /v1 版本段（管理接口在站点根，对话地址常填到 /v1）", () => {
    expect(quotaApiBase("http://192.168.3.14:3000/")).toBe("http://192.168.3.14:3000");
    expect(quotaApiBase("http://192.168.3.14:3000/v1")).toBe("http://192.168.3.14:3000");
    expect(quotaApiBase("https://api.example.com/v1/")).toBe("https://api.example.com");
    // /v1beta/openai 这类非纯版本段不动（Gemini 式 base 不该被误剥成 /v1beta 外的东西）
    expect(quotaApiBase("https://x.example.com/v1beta/openai")).toBe(
      "https://x.example.com/v1beta/openai",
    );
  });
});

describe("parseUserSelf", () => {
  test("标准成功形状", () => {
    const r = parseUserSelf({ success: true, data: { quota: 1_234_567, used_quota: 8_000 } });
    expect(r).toEqual({ ok: true, quota: 1_234_567, usedQuota: 8_000 });
  });

  test("success=false 把站点的 message 读出来给用户看", () => {
    const r = parseUserSelf({
      success: false,
      message: "无权进行此操作，未登录且未提供 access token",
    });
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.reason).toContain("无权");
  });

  test("缺 data / 缺字段给明确的 reason，不抛异常", () => {
    expect(parseUserSelf({ success: true }).ok).toBe(false);
    expect(parseUserSelf({ success: true, data: {} }).ok).toBe(false);
    expect(parseUserSelf(null).ok).toBe(false);
    expect(parseUserSelf("nope").ok).toBe(false);
  });
});

describe("parseUserSearch（按登录账号用户名匹配站点用户）", () => {
  test("username 精确相等（忽略大小写）才算匹配；id 缺失给 0（订阅查询会自行失败降级）", () => {
    const r = parseUserSearch(
      { success: true, data: [{ username: "Alice", quota: 7_000_000, used_quota: 500 }] },
      "alice",
    );
    expect(r).toEqual({ ok: true, id: 0, username: "Alice", quota: 7_000_000, usedQuota: 500 });
  });

  test("新版 data.items 形状同样可读", () => {
    const r = parseUserSearch(
      { success: true, data: { items: [{ username: "bob", quota: 1, used_quota: 2 }] } },
      "BOB",
    );
    expect(r.ok).toBe(true);
  });

  test("命中用户的 id 随结果带出（管理接口按 id 查订阅），非法值给 0", () => {
    const r = parseUserSearch(
      { success: true, data: { items: [{ id: 42, username: "carol", quota: 3, used_quota: 1 }] } },
      "carol",
    );
    expect(r).toEqual({ ok: true, id: 42, username: "carol", quota: 3, usedQuota: 1 });
    const bad = parseUserSearch(
      { success: true, data: [{ id: -1, username: "dave", quota: 3, used_quota: 1 }] },
      "dave",
    );
    expect(bad.ok && bad.id).toBe(0);
  });

  test("没有同名用户 → fail-closed，报错带账号名与指引", () => {
    const r = parseUserSearch(
      { success: true, data: [{ username: "other", quota: 1, used_quota: 1 }] },
      "alice",
    );
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.reason).toContain("alice");
  });

  test("多个同名用户 → 配置歧义，fail-closed，绝不挑第一个", () => {
    const r = parseUserSearch(
      {
        success: true,
        data: [
          { username: "alice", quota: 1, used_quota: 1 },
          { username: "Alice", quota: 2, used_quota: 2 },
        ],
      },
      "alice",
    );
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.reason).toContain("2 个同名用户");
  });

  test("站点拒绝（缺 user:read）→ message 原样透传", () => {
    const r = parseUserSearch(
      { success: false, message: "The access token lacks the required permission: user:read" },
      "alice",
    );
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.reason).toContain("user:read");
  });
});

describe("parseLogItems", () => {
  const t0 = 1_700_000_000; // 秒级

  test("新版形状（data.items）与旧版形状（data 数组）都能读", () => {
    const item = {
      created_at: t0,
      model_name: "spark-x2.5-4b",
      quota: 1234,
      prompt_tokens: 100,
      completion_tokens: 50,
      type: 2,
    };
    expect(parseLogItems({ data: { items: [item], total: 1 } })[0]!.quota).toBe(1234);
    expect(parseLogItems({ data: [item] })[0]!.quota).toBe(1234);
    expect(parseLogItems([item])[0]!.modelName).toBe("spark-x2.5-4b");
  });

  test("只留消费日志（type=2），充值 / 签到不混进消耗里", () => {
    const items = [
      { created_at: t0, model_name: "a", quota: 100, type: 1 }, // 充值
      { created_at: t0 + 1, model_name: "b", quota: 200, type: 2 }, // 消费
      { created_at: t0 + 2, model_name: "c", quota: 300, type: 5 }, // 签到
    ];
    const r = parseLogItems({ data: items });
    expect(r.length).toBe(1);
    expect(r[0]!.modelName).toBe("b");
  });

  test("秒级时间戳翻成毫秒；乱序输入按新的在前排好", () => {
    const items = [
      { created_at: t0, model_name: "old", quota: 1, type: 2 },
      { created_at: t0 + 10, model_name: "new", quota: 2, type: 2 },
    ];
    const r = parseLogItems({ data: items });
    expect(r[0]!.modelName).toBe("new");
    expect(r[0]!.createdAt).toBe((t0 + 10) * 1000);
  });
});

describe("区间聚合", () => {
  test("startOfToday / startOfThisMonth 是本地时区的 0 点", () => {
    const today = new Date(startOfToday());
    expect(today.getHours()).toBe(0);
    expect(today.getMinutes()).toBe(0);
    const month = new Date(startOfThisMonth());
    expect(month.getDate()).toBe(1);
    expect(month.getHours()).toBe(0);
  });

  test("sumQuotaInWindow 含头不含尾", () => {
    const dayStart = startOfToday(1_700_000_000_000);
    const entries = [
      { createdAt: dayStart, modelName: "a", quota: 10, promptTokens: 0, completionTokens: 0 },
      {
        createdAt: dayStart + DAY - 1,
        modelName: "b",
        quota: 20,
        promptTokens: 0,
        completionTokens: 0,
      },
      {
        createdAt: dayStart + DAY,
        modelName: "c",
        quota: 40,
        promptTokens: 0,
        completionTokens: 0,
      }, // 明天
    ];
    expect(sumQuotaInWindow(entries, dayStart, dayStart + DAY)).toBe(30);
  });
});

describe("站点原生订阅（Trae 式权益口径）", () => {
  const plans = parseSubscriptionPlans({
    success: true,
    data: [
      { plan: { id: 7, title: "专业版", total_amount: 30_000_000, quota_reset_period: "monthly" } },
      { plan: { id: 8, title: "旗舰版", total_amount: 100_000_000, quota_reset_period: "never" } },
      { plan: { id: 0, title: "坏条目" } }, // 非法 id → 跳过
      { nope: true }, // 缺 plan → 跳过
    ],
  });

  test("parseSubscriptionPlans：data=[{plan}] 数组，非法条目跳过", () => {
    expect(plans.map((p) => p.id)).toEqual([7, 8]);
    expect(plans[0]!.title).toBe("专业版");
    expect(plans[0]!.totalAmount).toBe(30_000_000);
    expect(parseSubscriptionPlans({})).toEqual([]);
    expect(parseSubscriptionPlans(null)).toEqual([]);
  });

  test("parseUserSubscriptions：秒级时间戳翻毫秒，负值钳 0", () => {
    const subs = parseUserSubscriptions({
      success: true,
      data: [
        {
          subscription: {
            id: 9,
            plan_id: 7,
            amount_total: 30_000_000,
            amount_used: -5,
            status: "active",
            end_time: 1_800_000_000,
            next_reset_time: 0,
          },
        },
      ],
    });
    expect(subs).toEqual([
      {
        subscriptionId: 9,
        planId: 7,
        total: 30_000_000,
        used: 0,
        status: "active",
        expiresAt: 1_800_000_000_000,
        nextResetAt: 0,
      },
    ]);
    expect(parseUserSubscriptions({ data: [] })).toEqual([]);
  });

  test("resolveActiveSubscription：活跃订阅 → 套餐快照；过期 / 取消不算活跃", () => {
    const now = 1_800_000_000_500;
    const subs = parseUserSubscriptions({
      data: [
        {
          subscription: {
            id: 9,
            plan_id: 7,
            amount_total: 30_000_000,
            amount_used: 12_000_000,
            status: "active",
            end_time: 1_800_001_000,
          },
        },
        {
          subscription: {
            id: 10,
            plan_id: 8,
            amount_total: 100_000_000,
            amount_used: 90_000_000,
            status: "active",
            end_time: 1_800_002_000,
          },
        },
        {
          subscription: {
            id: 11,
            plan_id: 8,
            amount_total: 100_000_000,
            amount_used: 1,
            status: "expired",
            end_time: 1_900_000_000,
          },
        },
        {
          subscription: {
            id: 12,
            plan_id: 8,
            amount_total: 100_000_000,
            amount_used: 1,
            status: "active",
            end_time: 1_700_000_000,
          },
        }, // 已到期
      ],
    });
    const r = resolveActiveSubscription(plans, subs, now);
    expect(r).not.toBeNull();
    // 聚合记账：两个活跃订阅 total/used 求和；到期取最早非零。
    expect(r!.totalPoints).toBe(130_000_000);
    expect(r!.usedPoints).toBe(102_000_000);
    expect(r!.remainingPoints).toBe(28_000_000);
    expect(r!.expiresAt).toBe(1_800_001_000_000);
    // 套餐名取剩余额度最大的那份（旗舰版 10M > 专业版 18M？—— 30M-12M=18M > 100M-90M=10M，应为专业版）。
    expect(r!.planTitle).toBe("专业版");
  });

  test("resolveActiveSubscription：无活跃订阅 / 空输入 → null", () => {
    expect(resolveActiveSubscription(plans, [], Date.now())).toBeNull();
    expect(resolveActiveSubscription([], [], Date.now())).toBeNull();
    const expired = parseUserSubscriptions({
      data: [
        {
          subscription: {
            id: 9,
            plan_id: 7,
            amount_total: 1,
            amount_used: 0,
            status: "active",
            end_time: 1,
          },
        },
      ],
    });
    expect(resolveActiveSubscription(plans, expired, Date.now())).toBeNull();
  });
});

describe("fetchNewApiQuota（桩 fetch）", () => {
  const originalFetch = globalThis.fetch;

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  test("余额 + 两页日志：今日 / 本月聚合正确，翻到越过本月 1 号就停", async () => {
    const monthStart = Math.floor(startOfThisMonth() / 1000);
    let calls = 0;
    globalThis.fetch = (async (_url: unknown) => {
      calls++;
      const url = String(_url);
      if (url.endsWith("/api/user/self")) {
        return new Response(
          JSON.stringify({ success: true, data: { quota: 500_000, used_quota: 1_000 } }),
          {
            headers: { "content-type": "application/json" },
          },
        );
      }
      if (url.includes("/api/log/self")) {
        // 注意别用 includes("p=1") 匹配页码 —— "timestamp=1792..." 里就有 "p=1"。
        const page = Number(url.match(/[?&]p=(\d+)/)?.[1] ?? 0);
        if (page === 1) {
          // 塞满一页（100 条）：不满一页会触发「翻到最后」的提前停机，测不到翻页。
          const now = Math.floor(Date.now() / 1000);
          const items = Array.from({ length: 100 }, (_, i) => ({
            created_at: now,
            model_name: `m${i}`,
            quota: 1,
            prompt_tokens: 1,
            completion_tokens: 1,
            type: 2,
          }));
          return new Response(JSON.stringify({ data: { items } }));
        }
        // 第二页：最老记录早于本月 1 号 → 停
        return new Response(
          JSON.stringify({
            data: {
              items: [{ created_at: monthStart - 3600, model_name: "m0", quota: 500, type: 2 }],
            },
          }),
        );
      }
      return new Response("{}", { status: 404 });
    }) as typeof fetch;

    const r = await fetchNewApiQuota({ baseUrl: "http://192.168.3.14:3000/v1", token: "tok" });
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    expect(r.balanceQuota).toBe(500_000);
    expect(r.todayQuota).toBe(100); // 第一页 100 条 × quota 1
    expect(r.monthQuota).toBe(100); // 第二页在窗口外
    expect(r.recent.length).toBe(10); // recent 只取第一页前 10 条
    expect(calls).toBe(3); // user/self + 两页日志，第二页越过本月 1 号即停
  });

  test("令牌无效：站点 success=false 的 message 原样返回", async () => {
    globalThis.fetch = (async () =>
      new Response(
        JSON.stringify({ success: false, message: "无权进行此操作，未登录且未提供 access token" }),
        {
          headers: { "content-type": "application/json" },
        },
      )) as unknown as typeof fetch;
    const r = await fetchNewApiQuota({ baseUrl: "http://x:3000", token: "bad" });
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.error).toContain("无权");
  });

  test("缺地址 / 缺令牌直接拒绝，不发请求", async () => {
    expect((await fetchNewApiQuota({ baseUrl: "", token: "t" })).ok).toBe(false);
    expect((await fetchNewApiQuota({ baseUrl: "http://x", token: "" })).ok).toBe(false);
  });

  test("新版站点：self 先行拿到归属者 id，后续管理调用带 New-Api-User 头", async () => {
    const seenUserHeaders: string[] = [];
    globalThis.fetch = (async (_url: unknown, init?: { headers?: Record<string, string> }) => {
      const url = String(_url);
      const ua = init?.headers?.["New-Api-User"];
      if (url.endsWith("/api/user/self")) {
        // 裸调（不带 New-Api-User 头）是第一步：返回管理员自己的 id。
        expect(ua).toBeUndefined();
        return new Response(
          JSON.stringify({
            success: true,
            data: { id: 3, username: "admin", quota: 1_000, used_quota: 7 },
          }),
          { headers: { "content-type": "application/json" } },
        );
      }
      seenUserHeaders.push(`${url.includes("/api/log") ? "log" : url}=${ua ?? ""}`);
      return new Response(JSON.stringify({ data: { items: [] } }), {
        headers: { "content-type": "application/json" },
      });
    }) as unknown as typeof fetch;

    const r = await fetchNewApiQuota({ baseUrl: "http://x:3000", token: "tok" });
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    expect(r.balanceQuota).toBe(1_000);
    // 日志调用必须带上 self 发现的归属者 id（新版站点按头校验令牌归属）。
    expect(seenUserHeaders).toEqual(["log=3"]);
  });

  test("按登录账号匹配：余额与明细取匹配用户的，订阅套餐与购买地址随快照带回", async () => {
    const seen: string[] = [];
    globalThis.fetch = (async (_url: unknown, init?: { headers?: Record<string, string> }) => {
      const url = String(_url);
      const ua = init?.headers?.["New-Api-User"];
      if (url.endsWith("/api/user/self")) {
        return new Response(
          JSON.stringify({
            success: true,
            data: { id: 1, username: "admin", quota: 999_999, used_quota: 1 },
          }),
          { headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/user/search")) {
        seen.push(`search:${ua ?? ""}:${decodeURIComponent(url.split("keyword=")[1] ?? "")}`);
        return new Response(
          JSON.stringify({
            success: true,
            data: [{ id: 42, username: "alice", quota: 7_000_000, used_quota: 500 }],
          }),
          { headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/subscription/admin/plans")) {
        return new Response(
          JSON.stringify({
            success: true,
            data: [
              {
                plan: {
                  id: 7,
                  title: "专业版",
                  total_amount: 30_000_000,
                  quota_reset_period: "monthly",
                },
              },
            ],
          }),
          { headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/subscription/admin/users/42/subscriptions")) {
        seen.push(`subs:${ua ?? ""}`);
        const nowSec = Math.floor(Date.now() / 1000);
        return new Response(
          JSON.stringify({
            success: true,
            data: [
              {
                subscription: {
                  id: 9,
                  plan_id: 7,
                  amount_total: 30_000_000,
                  amount_used: 12_000_000,
                  status: "active",
                  end_time: nowSec + 86_400,
                  next_reset_time: 0,
                },
              },
            ],
          }),
          { headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/log/?")) {
        seen.push(
          `log:${ua ?? ""}:${decodeURIComponent(url.match(/[?&]username=([^&]*)/)?.[1] ?? "")}`,
        );
        return new Response(
          JSON.stringify({
            data: {
              items: [
                { created_at: Math.floor(Date.now() / 1000), model_name: "m", quota: 12, type: 2 },
              ],
            },
          }),
          { headers: { "content-type": "application/json" } },
        );
      }
      return new Response("{}", { status: 404 });
    }) as unknown as typeof fetch;

    const r = await fetchNewApiQuota({
      baseUrl: "http://x:3000/v1",
      token: "tok",
      siteUsername: "alice",
    });
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    // 余额是匹配用户（alice）的，不是管理员自己的 999_999。
    expect(r.balanceQuota).toBe(7_000_000);
    expect(r.usedQuota).toBe(500);
    expect(r.todayQuota).toBe(12);
    // 订阅权益：套餐名 / 剩余额度 / 到期都来自站点原生订阅。
    expect(r.subscription).toEqual({
      planTitle: "专业版",
      totalPoints: 30_000_000,
      usedPoints: 12_000_000,
      remainingPoints: 18_000_000,
      expiresAt: r.subscription!.expiresAt,
      nextResetAt: 0,
    });
    expect(r.subscription!.expiresAt).toBeGreaterThan(Date.now());
    // 购买入口从站点地址派生（/v1 版本段剥掉，指向站点根 /wallet）。
    expect(r.purchaseUrl).toBe("http://x:3000/wallet");
    expect(seen).toEqual(["search:1:alice", "subs:1", "log:1:alice"]);
  });

  test("订阅接口失败（缺 billing:read / 旧版站点）不影响余额展示：fail-open 降级", async () => {
    globalThis.fetch = (async (_url: unknown) => {
      const url = String(_url);
      if (url.endsWith("/api/user/self")) {
        return new Response(
          JSON.stringify({
            success: true,
            data: { id: 1, username: "admin", quota: 999_999, used_quota: 1 },
          }),
          { headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/user/search")) {
        return new Response(
          JSON.stringify({
            success: true,
            data: [{ id: 42, username: "alice", quota: 7_000_000, used_quota: 500 }],
          }),
          { headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/api/subscription")) {
        return new Response(
          JSON.stringify({
            code: "ACCESS_TOKEN_SCOPE_DENIED",
            message: "The access token lacks the required permission: billing:read",
            message_params: { scope: "billing:read" },
            success: false,
          }),
          { status: 403 },
        );
      }
      return new Response(JSON.stringify({ data: { items: [] } }), {
        headers: { "content-type": "application/json" },
      });
    }) as unknown as typeof fetch;

    const r = await fetchNewApiQuota({
      baseUrl: "http://x:3000",
      token: "tok",
      siteUsername: "alice",
    });
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    expect(r.balanceQuota).toBe(7_000_000);
    expect(r.subscription).toBeUndefined();
  });

  test("站点无同名用户 → fail-closed 报错，不显示管理员的余额", async () => {
    globalThis.fetch = (async (_url: unknown) => {
      const url = String(_url);
      if (url.endsWith("/api/user/self")) {
        return new Response(
          JSON.stringify({
            success: true,
            data: { id: 1, username: "admin", quota: 999_999, used_quota: 1 },
          }),
          { headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ success: true, data: [] }), {
        headers: { "content-type": "application/json" },
      });
    }) as unknown as typeof fetch;

    const r = await fetchNewApiQuota({
      baseUrl: "http://x:3000",
      token: "tok",
      siteUsername: "nobody",
    });
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.error).toContain("nobody");
  });

  test("缺 profile:read 权限：报错里透传 scope 名与补权限指引", async () => {
    globalThis.fetch = (async (_url: unknown) => {
      const url = String(_url);
      if (url.includes("/api/log/self")) {
        // 账号还没有任何日志 → 发现不到 user_id
        return new Response(JSON.stringify({ data: { items: [] } }));
      }
      return new Response(
        JSON.stringify({
          code: "ACCESS_TOKEN_SCOPE_DENIED",
          message: "The access token lacks the required permission: profile:read",
          message_params: { scope: "profile:read" },
          success: false,
        }),
        { status: 403 },
      );
    }) as unknown as typeof fetch;

    const r = await fetchNewApiQuota({ baseUrl: "http://x:3000", token: "tok" });
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.error).toContain("profile:read");
  });
});

describe("extractUserIds", () => {
  test("新版 data.items / 旧版 data 数组都能取 user_id，去重且滤掉非法值", () => {
    expect(
      extractUserIds({ data: { items: [{ user_id: 7 }, { user_id: 7 }, { user_id: 0 }, {}] } }),
    ).toEqual([7]);
    expect(extractUserIds({ data: [{ user_id: "3" }] })).toEqual([3]);
    expect(extractUserIds({ data: { items: [] } })).toEqual([]);
    expect(extractUserIds(null)).toEqual([]);
  });
});

describe("缓存层", () => {
  const originalFetch = globalThis.fetch;

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  test("TTL 内第二次查询不打站点；invalidate 后重拉", async () => {
    let calls = 0;
    globalThis.fetch = (async () => {
      calls++;
      const url = "x";
      if (url)
        return new Response(JSON.stringify({ success: true, data: { quota: 42, used_quota: 0 } }), {
          headers: { "content-type": "application/json" },
        });
      return new Response("{}", { status: 404 });
    }) as unknown as typeof fetch;

    const a = await getQuotaStatusFor("acc_a", "p1", "P1", "http://x:3000", "tok");
    const b = await getQuotaStatusFor("acc_a", "p1", "P1", "http://x:3000", "tok");
    expect(a.ok).toBe(true);
    expect(b.balanceQuota).toBe(42);
    // 桩对日志接口也回 user/self 形状 → 解析不出日志条目 → 翻一页即停：
    // user/self + 1 页日志 = 2 次调用，第二次查询全走缓存。
    expect(calls).toBe(2);

    invalidateQuotaCaches("acc_a", "p1");
    await getQuotaStatusFor("acc_a", "p1", "P1", "http://x:3000", "tok");
    expect(calls).toBe(4);
  });

  test("缓存键带 accountId：换账号不命中旧账号的余额快照", async () => {
    let calls = 0;
    globalThis.fetch = (async () => {
      calls++;
      // 新顺序：每个账号先打 self 再打一页日志；acc_a 的 self 是第 1 笔。
      return new Response(
        JSON.stringify({ success: true, data: { quota: calls === 1 ? 42 : 99, used_quota: 0 } }),
        { headers: { "content-type": "application/json" } },
      );
    }) as unknown as typeof fetch;

    const a = await getQuotaStatusFor("acc_a", "p1", "P1", "http://x:3000", "tok");
    expect(a.balanceQuota).toBe(42);
    // 同一 providerId、不同账号：必须重新拉，不能回 acc_a 的快照。
    const b = await getQuotaStatusFor("acc_b", "p1", "P1", "http://x:3000", "tok");
    expect(b.balanceQuota).toBe(99);
    expect(calls).toBeGreaterThan(2);
  });
});

// ---------------------------------------------------------------------------
// 统一失效规则：快照 + 明细必须一起失效、按账号隔离，且失效前发出的在途请求
// 不能把旧值写回缓存（否则「强制刷新」会被紧接着返回的旧请求悄悄盖掉）。
// ---------------------------------------------------------------------------
describe("统一失效规则", () => {
  const originalFetch = globalThis.fetch;

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  const jsonResponse = (payload: unknown) =>
    new Response(JSON.stringify(payload), {
      headers: { "content-type": "application/json" },
    });

  test("按账号失效同时清快照与明细，且不碰其它账号", async () => {
    let calls = 0;
    globalThis.fetch = (async () => {
      calls++;
      return jsonResponse({ success: true, data: { quota: 42, used_quota: 0 } });
    }) as unknown as typeof fetch;

    const args = ["http://x:3000", "tok"] as const;
    const startMs = Date.now() - 86_400_000;
    const endMs = Date.now();
    await getQuotaStatusFor("acc_a", "p1", "P1", args[0], args[1]);
    await getQuotaLogsFor("acc_a", "p1", "P1", args[0], args[1], startMs, endMs);
    await getQuotaStatusFor("acc_b", "p1", "P1", args[0], args[1]);
    const baseline = calls;

    // TTL 内三次查询全部命中缓存
    await getQuotaStatusFor("acc_a", "p1", "P1", args[0], args[1]);
    await getQuotaLogsFor("acc_a", "p1", "P1", args[0], args[1], startMs, endMs);
    await getQuotaStatusFor("acc_b", "p1", "P1", args[0], args[1]);
    expect(calls).toBe(baseline);

    invalidateQuotaCaches("acc_a");
    await getQuotaStatusFor("acc_a", "p1", "P1", args[0], args[1]);
    await getQuotaLogsFor("acc_a", "p1", "P1", args[0], args[1], startMs, endMs);
    await getQuotaStatusFor("acc_b", "p1", "P1", args[0], args[1]);
    // acc_a 快照（日志 + self 两次请求）+ 明细（一次）重拉；acc_b 仍命中缓存。
    expect(calls - baseline).toBe(3);
  });

  test("失效前发出的在途请求不会覆盖刷新后的新快照", async () => {
    let releaseOld: (() => void) | undefined;
    let selfCalls = 0;
    globalThis.fetch = (async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/user/self")) {
        selfCalls++;
        if (selfCalls === 1) {
          // 第一笔 self（旧请求）挂起，模拟失效前已在途。
          await new Promise<void>((resolve) => {
            releaseOld = resolve;
          });
          return jsonResponse({ success: true, data: { quota: 111, used_quota: 0 } });
        }
        return jsonResponse({ success: true, data: { quota: 999, used_quota: 0 } });
      }
      return jsonResponse({ data: [] });
    }) as unknown as typeof fetch;

    const pending = getQuotaStatusFor("acc_a", "p1", "P1", "http://x:3000", "tok");
    for (let i = 0; i < 50 && !releaseOld; i++) {
      await new Promise((resolve) => setTimeout(resolve, 1));
    }
    expect(releaseOld).toBeDefined();

    invalidateQuotaCaches("acc_a");
    const fresh = await getQuotaStatusFor("acc_a", "p1", "P1", "http://x:3000", "tok");
    expect(fresh.balanceQuota).toBe(999);

    releaseOld!();
    const stale = await pending;
    expect(stale.balanceQuota).toBe(111); // 旧调用方仍拿到自己那次结果，但不入缓存

    const again = await getQuotaStatusFor("acc_a", "p1", "P1", "http://x:3000", "tok");
    expect(again.balanceQuota).toBe(999);
  });

  test("账号切换统一失效：两个账号都不复用旧快照", async () => {
    let calls = 0;
    globalThis.fetch = (async () => {
      calls++;
      return jsonResponse({ success: true, data: { quota: calls, used_quota: 0 } });
    }) as unknown as typeof fetch;

    const args = ["http://x:3000", "tok"] as const;
    await getQuotaStatusFor("acc_a", "p1", "P1", args[0], args[1]);
    await getQuotaStatusFor("acc_b", "p1", "P1", args[0], args[1]);
    const baseline = calls;

    invalidateAllQuotaCaches();
    await getQuotaStatusFor("acc_a", "p1", "P1", args[0], args[1]);
    await getQuotaStatusFor("acc_b", "p1", "P1", args[0], args[1]);
    expect(calls - baseline).toBe(4); // 每个账号快照各 2 次请求
  });
});
