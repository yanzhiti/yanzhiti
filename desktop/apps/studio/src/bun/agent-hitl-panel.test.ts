import { describe, test, expect, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { db } from "./db";
import { hitlReviewItems } from "./db/schema";
import {
  createReviewItem,
  listReviewItems,
  resolveReviewItem,
  getOverdueItems,
} from "./agent-hitl-panel";

const TEST_ITEMS: string[] = [];

afterAll(() => {
  for (const id of TEST_ITEMS) {
    db.delete(hitlReviewItems).where(eq(hitlReviewItems.itemId, id)).run();
  }
});

describe("B6-T12 agent-hitl-panel", () => {
  test("创建审核项", () => {
    const result = createReviewItem({
      itemId: "hitl-test-1",
      kind: "pr_merge",
      risk: "high",
      conversationId: 1,
    });
    expect(result.ok).toBe(true);
    TEST_ITEMS.push("hitl-test-1");
  });

  test("三按钮操作后项消失", () => {
    createReviewItem({ itemId: "hitl-test-2", kind: "sensitive_command", risk: "medium" });
    TEST_ITEMS.push("hitl-test-2");

    const pending = listReviewItems({ reviewStatus: "pending" });
    expect(pending.some((r) => r.itemId === "hitl-test-2")).toBe(true);

    const result = resolveReviewItem({ itemId: "hitl-test-2", action: "approve" });
    expect(result.ok).toBe(true);

    const afterApprove = listReviewItems({ reviewStatus: "pending" });
    expect(afterApprove.some((r) => r.itemId === "hitl-test-2")).toBe(false);
  });

  test("会话隔离展示", () => {
    createReviewItem({
      itemId: "hitl-test-3",
      kind: "pr_merge",
      risk: "high",
      conversationId: 100,
    });
    createReviewItem({
      itemId: "hitl-test-4",
      kind: "pr_merge",
      risk: "high",
      conversationId: 200,
    });
    TEST_ITEMS.push("hitl-test-3", "hitl-test-4");

    const conv100 = listReviewItems({ conversationId: 100 });
    const conv200 = listReviewItems({ conversationId: 200 });

    expect(conv100.some((r) => r.itemId === "hitl-test-3")).toBe(true);
    expect(conv100.some((r) => r.itemId === "hitl-test-4")).toBe(false);
    expect(conv200.some((r) => r.itemId === "hitl-test-4")).toBe(true);
  });

  test("超时项检测", () => {
    createReviewItem({
      itemId: "hitl-test-5",
      kind: "sensitive_command",
      risk: "medium",
      timeout: Date.now() - 1000,
    });
    TEST_ITEMS.push("hitl-test-5");

    const overdue = getOverdueItems();
    expect(overdue.some((r) => r.itemId === "hitl-test-5")).toBe(true);
  });
});
