import { describe, test, expect, afterAll } from "bun:test";
import { recordJudgment, queryLedger } from "./judgment-ledger";
import { db } from "../db";
import { judgmentLedger } from "../db/schema";
import { eq } from "drizzle-orm";

const TEST_POINT = "test-ledger-b4t6";

afterAll(() => {
  db.delete(judgmentLedger).where(eq(judgmentLedger.point, TEST_POINT)).run();
});

describe("B4-T6 judgment-ledger", () => {
  test("每次判断写一行 ledger", () => {
    recordJudgment({
      point: TEST_POINT,
      judgeVersion: "v1.0",
      questionId: "noul",
      primitiveType: "noul",
      answer: "0.8",
      confidence: 0.9,
      policy: "pass",
      backend: "local_model",
      fallback: false,
      latencyMs: 50,
      stateDigest: "abc123",
    });

    const rows = queryLedger(TEST_POINT);
    expect(rows.length).toBeGreaterThanOrEqual(1);
    const last = rows[0]!;
    expect(last.point).toBe(TEST_POINT);
    expect(last.answer).toBe("0.8");
    expect(last.backend).toBe("local_model");
  });

  test("Shadow 模式 policy=pass", () => {
    recordJudgment({
      point: TEST_POINT,
      judgeVersion: "v1.0",
      questionId: "noul",
      primitiveType: "noul",
      answer: "0.9",
      confidence: 0.8,
      policy: "pass",
      backend: "local_model",
      fallback: false,
      latencyMs: 30,
      stateDigest: "shadow-test",
    });

    const rows = queryLedger(TEST_POINT);
    const shadowRow = rows.find((r) => r.stateDigest === "shadow-test");
    expect(shadowRow).toBeTruthy();
    expect(shadowRow!.policy).toBe("pass");
  });

  test("Enforce 模式 policy=allow/deny", () => {
    recordJudgment({
      point: TEST_POINT,
      judgeVersion: "v1.0",
      questionId: "noul",
      primitiveType: "noul",
      answer: "0.9",
      confidence: 0.8,
      policy: "allow",
      backend: "local_model",
      fallback: false,
      latencyMs: 30,
      stateDigest: "enforce-allow",
    });

    const rows = queryLedger(TEST_POINT);
    const enforceRow = rows.find((r) => r.stateDigest === "enforce-allow");
    expect(enforceRow).toBeTruthy();
    expect(enforceRow!.policy).toBe("allow");
  });

  test("stateDigest 记录判断输入摘要", () => {
    recordJudgment({
      point: TEST_POINT,
      judgeVersion: "v1.0",
      questionId: "noul",
      primitiveType: "noul",
      answer: "0.5",
      confidence: 0.5,
      policy: "pass",
      backend: "rule_fallback",
      fallback: true,
      latencyMs: 10,
      stateDigest: "digest-test-123",
    });

    const rows = queryLedger(TEST_POINT);
    const row = rows.find((r) => r.stateDigest === "digest-test-123");
    expect(row).toBeTruthy();
  });
});
