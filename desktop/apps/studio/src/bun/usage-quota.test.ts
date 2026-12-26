import { describe, test, expect, beforeEach, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { db, sqliteClient } from "./db/index";
import { usageQuotas, usageTurns, conversations } from "./db/schema";
import { setUsageQuota, checkUsageQuota } from "./usage-quota";

const TEST_ACCT = "quota-acct";
const TEST_CONV_ID = 999700;
const TEST_TURN_IDS = ["quota-turn-1", "quota-turn-2", "quota-turn-3", "quota-turn-other-conv"];

beforeEach(() => {
  db.delete(usageQuotas).where(eq(usageQuotas.scopeId, TEST_ACCT)).run();
  db.delete(usageQuotas)
    .where(eq(usageQuotas.scopeId, String(TEST_CONV_ID)))
    .run();
  for (const tid of TEST_TURN_IDS) {
    db.delete(usageTurns).where(eq(usageTurns.turnId, tid)).run();
  }
  db.delete(conversations).where(eq(conversations.id, TEST_CONV_ID)).run();
  db.insert(conversations)
    .values({ id: TEST_CONV_ID, title: "quota-test", createdAt: 0, updatedAt: 0 })
    .run();
});

afterAll(() => {
  db.delete(usageQuotas).where(eq(usageQuotas.scopeId, TEST_ACCT)).run();
  db.delete(usageQuotas)
    .where(eq(usageQuotas.scopeId, String(TEST_CONV_ID)))
    .run();
  for (const tid of TEST_TURN_IDS) {
    db.delete(usageTurns).where(eq(usageTurns.turnId, tid)).run();
  }
  db.delete(conversations).where(eq(conversations.id, TEST_CONV_ID)).run();
});

function insertUsage(turnId: string, totalTokens: number, createdAt: number) {
  sqliteClient.exec(
    `INSERT INTO usage_turns (turn_id, conversation_id, account_id, token_breakdown, task_type, duration_ms, success, cost_usd, created_at) ` +
      `VALUES ('${turnId}', ${TEST_CONV_ID}, '${TEST_ACCT}', '{"totalTokens":${totalTokens}}', 'chat', 1000, 1, 0, ${createdAt});`,
  );
}

describe("B2-T7 usage-quota", () => {
  test("未配置配额返回未超限", () => {
    const result = checkUsageQuota({ accountId: TEST_ACCT });
    expect(result.ok).toBe(true);
    expect(result.exceeded).toBe(false);
    expect(result.usageRatio).toBe(0);
  });

  test("未超限返回 exceeded=false", () => {
    setUsageQuota({
      scope: "account",
      scopeId: TEST_ACCT,
      limitTokens: 10000,
      period: "daily",
      exceedPolicy: "warn",
    });
    insertUsage("quota-turn-1", 1000, Date.now());

    const result = checkUsageQuota({ accountId: TEST_ACCT });
    expect(result.ok).toBe(true);
    expect(result.exceeded).toBe(false);
    expect(result.usageRatio).toBeGreaterThan(0);
    expect(result.usageRatio).toBeLessThan(1);
  });

  test("超限返回 exceeded=true + policy", () => {
    setUsageQuota({
      scope: "account",
      scopeId: TEST_ACCT,
      limitTokens: 500,
      period: "daily",
      exceedPolicy: "block",
    });
    insertUsage("quota-turn-2", 600, Date.now());

    const result = checkUsageQuota({ accountId: TEST_ACCT });
    expect(result.ok).toBe(true);
    expect(result.exceeded).toBe(true);
    expect(result.policy).toBe("block");
    expect(result.usageRatio).toBeGreaterThanOrEqual(1);
  });

  test("setUsageQuota 更新已存在配置", () => {
    setUsageQuota({
      scope: "account",
      scopeId: TEST_ACCT,
      limitTokens: 1000,
      period: "daily",
      exceedPolicy: "warn",
    });
    setUsageQuota({
      scope: "account",
      scopeId: TEST_ACCT,
      limitTokens: 5000,
      period: "weekly",
      exceedPolicy: "block",
    });
    insertUsage("quota-turn-3", 600, Date.now());

    const result = checkUsageQuota({ accountId: TEST_ACCT });
    expect(result.ok).toBe(true);
    expect(result.exceeded).toBe(false);
    expect(result.usageRatio).toBeLessThan(1);
  });

  test("session 级配额按本会话用量统计，不受其他会话影响", () => {
    setUsageQuota({
      scope: "session",
      scopeId: String(TEST_CONV_ID),
      limitTokens: 500,
      period: "daily",
      exceedPolicy: "block",
    });
    // 本会话用量 300
    insertUsage("quota-turn-1", 300, Date.now());
    // 另一会话（同账户）用量 10000，不应计入本会话配额
    sqliteClient.exec(
      `INSERT INTO usage_turns (turn_id, conversation_id, account_id, token_breakdown, task_type, duration_ms, success, cost_usd, created_at) ` +
        `VALUES ('quota-turn-other-conv', 999701, '${TEST_ACCT}', '{"totalTokens":10000}', 'chat', 1000, 1, 0, ${Date.now()});`,
    );

    const result = checkUsageQuota({ accountId: TEST_ACCT, conversationId: TEST_CONV_ID });
    expect(result.ok).toBe(true);
    // 修复前：查询按 account_id 统计，10300/500 >= 1 → exceeded=true（错误）
    // 修复后：按 conversation_id 统计，300/500 = 0.6 → exceeded=false
    expect(result.exceeded).toBe(false);
    expect(result.usageRatio).toBeGreaterThanOrEqual(0.6);
    expect(result.usageRatio).toBeLessThan(1);
  });
});
