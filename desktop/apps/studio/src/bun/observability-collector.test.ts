import { describe, test, expect, beforeEach, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { db } from "./db/index";
import { usageTurns, agentEvents, conversations } from "./db/schema";
import { collectTurnUsage } from "./observability-collector";
import { setModelPricing } from "./cost-accounting";

const TEST_CONV_ID = 999900;
const TEST_TURN_IDS = ["test-turn-1", "test-turn-2", "test-turn-3"];

beforeEach(() => {
  for (const tid of TEST_TURN_IDS) {
    db.delete(usageTurns).where(eq(usageTurns.turnId, tid)).run();
    db.delete(agentEvents).where(eq(agentEvents.turnId, tid)).run();
  }
  db.delete(conversations).where(eq(conversations.id, TEST_CONV_ID)).run();
  db.insert(conversations)
    .values({ id: TEST_CONV_ID, title: "test-conv", createdAt: 0, updatedAt: 0 })
    .run();
});

afterAll(() => {
  for (const tid of TEST_TURN_IDS) {
    db.delete(usageTurns).where(eq(usageTurns.turnId, tid)).run();
    db.delete(agentEvents).where(eq(agentEvents.turnId, tid)).run();
  }
  db.delete(conversations).where(eq(conversations.id, TEST_CONV_ID)).run();
});

describe("B2-T4 observability-collector", () => {
  test("成功回合写入 usage_turns + agent_events", async () => {
    const result = await collectTurnUsage({
      conversationId: TEST_CONV_ID,
      turnId: "test-turn-1",
      accountId: "acct-1",
      tokenBreakdown: {
        brainTokens: 100,
        visionTokens: 50,
        judgeTokens: 30,
        cloudTokens: 0,
        totalTokens: 180,
      },
      modelIds: { brain: "test-brain-local" },
      taskType: "chat",
      durationMs: 5000,
      success: true,
    });
    expect(result.ok).toBe(true);

    const turnRow = db.select().from(usageTurns).where(eq(usageTurns.turnId, "test-turn-1")).get();
    expect(turnRow).toBeDefined();
    expect(turnRow!.conversationId).toBe(TEST_CONV_ID);
    expect(turnRow!.accountId).toBe("acct-1");
    expect(turnRow!.taskType).toBe("chat");
    expect(turnRow!.durationMs).toBe(5000);
    expect(turnRow!.success).toBe(1);
    const breakdown = JSON.parse(turnRow!.tokenBreakdown);
    expect(breakdown.brainTokens).toBe(100);
    expect(breakdown.totalTokens).toBe(180);

    const eventRow = db
      .select()
      .from(agentEvents)
      .where(eq(agentEvents.turnId, "test-turn-1"))
      .get();
    expect(eventRow).toBeDefined();
    expect(eventRow!.taskType).toBe("chat");
    expect(eventRow!.isError).toBe(0);
  });

  test("失败回合也写入（success=false）", async () => {
    const result = await collectTurnUsage({
      conversationId: TEST_CONV_ID,
      turnId: "test-turn-2",
      accountId: "acct-1",
      tokenBreakdown: {
        brainTokens: 200,
        visionTokens: 0,
        judgeTokens: 0,
        cloudTokens: 0,
        totalTokens: 200,
      },
      modelIds: {},
      taskType: "pr_delivery",
      durationMs: 3000,
      success: false,
    });
    expect(result.ok).toBe(true);

    const turnRow = db.select().from(usageTurns).where(eq(usageTurns.turnId, "test-turn-2")).get();
    expect(turnRow!.success).toBe(0);

    const eventRow = db
      .select()
      .from(agentEvents)
      .where(eq(agentEvents.turnId, "test-turn-2"))
      .get();
    expect(eventRow!.isError).toBe(1);
  });

  test("本地模型成本 0", async () => {
    setModelPricing({
      modelId: "test-brain-local",
      inputPricePerM: 0,
      outputPricePerM: 0,
      isLocal: true,
    });
    await collectTurnUsage({
      conversationId: TEST_CONV_ID,
      turnId: "test-turn-3",
      accountId: "acct-1",
      tokenBreakdown: {
        brainTokens: 1000,
        visionTokens: 0,
        judgeTokens: 0,
        cloudTokens: 0,
        totalTokens: 1000,
      },
      modelIds: { brain: "test-brain-local" },
      taskType: "chat",
      durationMs: 1000,
      success: true,
    });
    const turnRow = db.select().from(usageTurns).where(eq(usageTurns.turnId, "test-turn-3")).get();
    expect(turnRow!.costUsd).toBe(0);
  });
});
