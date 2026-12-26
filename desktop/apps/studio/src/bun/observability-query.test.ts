import { describe, test, expect, beforeEach, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { db, sqliteClient } from "./db/index";
import { usageTurns, conversations } from "./db/schema";
import { queryUsage } from "./observability-query";

const TEST_CONV_IDS = [999800, 999801];
const TEST_TURN_IDS = ["q-test-1", "q-test-2", "q-test-3", "q-test-4"];
const TEST_ACCT = "query-acct";

beforeEach(() => {
  for (const tid of TEST_TURN_IDS) {
    db.delete(usageTurns).where(eq(usageTurns.turnId, tid)).run();
  }
  for (const cid of TEST_CONV_IDS) {
    db.delete(conversations).where(eq(conversations.id, cid)).run();
    db.insert(conversations).values({ id: cid, title: "q-test", createdAt: 0, updatedAt: 0 }).run();
  }
});

afterAll(() => {
  for (const tid of TEST_TURN_IDS) {
    db.delete(usageTurns).where(eq(usageTurns.turnId, tid)).run();
  }
  for (const cid of TEST_CONV_IDS) {
    db.delete(conversations).where(eq(conversations.id, cid)).run();
  }
});

async function insertTurn(
  turnId: string,
  convId: number,
  taskType: string,
  totalTokens: number,
  costUsd: number,
  success: boolean,
  createdAt: number,
) {
  sqliteClient.exec(
    `INSERT INTO usage_turns (turn_id, conversation_id, account_id, token_breakdown, model_ids, task_type, duration_ms, success, cost_usd, created_at) ` +
      `VALUES ('${turnId}', ${convId}, '${TEST_ACCT}', '{"totalTokens":${totalTokens}}', '{"brain":"model-a"}', '${taskType}', 5000, ${success ? 1 : 0}, ${costUsd}, ${createdAt});`,
  );
}

describe("B2-T6 observability-query", () => {
  test("按任务类型聚合", async () => {
    await insertTurn("q-test-1", TEST_CONV_IDS[0]!, "chat", 100, 0.01, true, 1000);
    await insertTurn("q-test-2", TEST_CONV_IDS[0]!, "chat", 200, 0.02, true, 2000);
    await insertTurn("q-test-3", TEST_CONV_IDS[0]!, "ocr", 300, 0.03, false, 3000);

    const result = queryUsage({
      accountId: TEST_ACCT,
      groupBy: ["taskType"],
    });
    expect(result.ok).toBe(true);
    expect(result.results.length).toBe(2);

    const chatRow = result.results.find((r) => r.key.taskType === "chat")!;
    expect(chatRow).toBeDefined();
    expect(chatRow.totalTokens).toBe(300);
    expect(chatRow.totalCostUsd).toBe(0.03);
    expect(chatRow.successCount).toBe(2);
    expect(chatRow.failureCount).toBe(0);

    const ocrRow = result.results.find((r) => r.key.taskType === "ocr")!;
    expect(ocrRow.totalTokens).toBe(300);
    expect(ocrRow.failureCount).toBe(1);
  });

  test("按会话聚合", async () => {
    await insertTurn("q-test-1", TEST_CONV_IDS[0]!, "chat", 100, 0.01, true, 1000);
    await insertTurn("q-test-2", TEST_CONV_IDS[1]!, "chat", 200, 0.02, true, 2000);

    const result = queryUsage({
      accountId: TEST_ACCT,
      groupBy: ["conversationId"],
    });
    expect(result.ok).toBe(true);
    expect(result.results.length).toBe(2);
  });

  test("时间范围过滤", async () => {
    await insertTurn("q-test-1", TEST_CONV_IDS[0]!, "chat", 100, 0.01, true, 1000);
    await insertTurn("q-test-2", TEST_CONV_IDS[0]!, "chat", 200, 0.02, true, 5000);

    const result = queryUsage({
      accountId: TEST_ACCT,
      timeRange: { start: 0, end: 2000 },
      groupBy: [],
    });
    expect(result.ok).toBe(true);
    expect(result.results.length).toBe(1);
    expect(result.results[0]!.totalTokens).toBe(100);
  });

  test("按天聚合", async () => {
    await insertTurn("q-test-1", TEST_CONV_IDS[0]!, "chat", 100, 0.01, true, 1000);
    await insertTurn("q-test-2", TEST_CONV_IDS[0]!, "chat", 200, 0.02, true, 86400000 + 1000);

    const result = queryUsage({
      accountId: TEST_ACCT,
      groupBy: ["day"],
    });
    expect(result.ok).toBe(true);
    expect(result.results.length).toBe(2);
  });

  test("无 groupBy 返回汇总", async () => {
    await insertTurn("q-test-1", TEST_CONV_IDS[0]!, "chat", 100, 0.01, true, 1000);
    await insertTurn("q-test-2", TEST_CONV_IDS[0]!, "ocr", 200, 0.02, false, 2000);

    const result = queryUsage({
      accountId: TEST_ACCT,
      groupBy: [],
    });
    expect(result.ok).toBe(true);
    expect(result.results.length).toBe(1);
    expect(result.results[0]!.totalTokens).toBe(300);
    expect(result.results[0]!.successCount).toBe(1);
    expect(result.results[0]!.failureCount).toBe(1);
  });
});
