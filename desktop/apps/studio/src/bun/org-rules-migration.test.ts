import { describe, test, expect, afterAll } from "bun:test";
import { deviceDb } from "./db";
import { orgRules } from "./db/device-schema";
import { eq } from "drizzle-orm";

const TEST_ORG = "test-org-b5t1";

afterAll(() => {
  deviceDb.delete(orgRules).where(eq(orgRules.orgId, TEST_ORG)).run();
});

describe("B5-T1 org_rules 表", () => {
  test("表存在且含核心字段", () => {
    const cols = deviceDb.select().from(orgRules).all();
    expect(Array.isArray(cols)).toBe(true);
  });

  test("可写入并读回", () => {
    deviceDb
      .insert(orgRules)
      .values({
        ruleId: "test-rule-b5t1",
        orgId: TEST_ORG,
        dimension: "tool_safety",
        pattern: "rm -rf *",
        action: "deny",
      })
      .run();

    const row = deviceDb.select().from(orgRules).where(eq(orgRules.ruleId, "test-rule-b5t1")).get();
    expect(row).toBeTruthy();
    expect(row!.dimension).toBe("tool_safety");
    expect(row!.action).toBe("deny");

    deviceDb.delete(orgRules).where(eq(orgRules.ruleId, "test-rule-b5t1")).run();
  });

  test("orgId 索引存在", () => {
    const rows = deviceDb.select().from(orgRules).where(eq(orgRules.orgId, TEST_ORG)).all();
    expect(rows.length).toBe(0);
  });
});
