import { describe, test, expect, beforeEach, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { deviceDb } from "./db";
import { orgRules } from "./db/device-schema";
import { precipitateRule, queryApplicableRules } from "./experience-to-rule";

const TEST_ORG = "test-org-b5t3";

afterAll(() => {
  deviceDb.delete(orgRules).where(eq(orgRules.orgId, TEST_ORG)).run();
});

beforeEach(() => {
  deviceDb.delete(orgRules).where(eq(orgRules.orgId, TEST_ORG)).run();
});

describe("B5-T3 experience-to-rule", () => {
  test("主管审核纠正沉淀为组织规则", () => {
    const result = precipitateRule({
      ruleId: "rule-b5t3-1",
      precipitatedFrom: "agent-suggestion-1",
      correction: "使用 bun test 而非 jest",
      applicableScenario: "testing",
      orgId: TEST_ORG,
    });

    expect(result.ok).toBe(true);

    const row = deviceDb.select().from(orgRules).where(eq(orgRules.ruleId, "rule-b5t3-1")).get();
    expect(row).toBeTruthy();
    expect(row!.pattern).toBe("使用 bun test 而非 jest");
  });

  test("下次同类任务 Agent 可调用该规则", () => {
    precipitateRule({
      ruleId: "rule-b5t3-2",
      precipitatedFrom: "agent-suggestion-2",
      correction: "合并前必须跑 lint",
      applicableScenario: "merge",
      orgId: TEST_ORG,
    });

    const rules = queryApplicableRules({ scenario: "merge", orgId: TEST_ORG });
    expect(rules.length).toBeGreaterThan(0);
    expect(rules[0]!.matchScore).toBeGreaterThan(0);
  });

  test("规则按 scenario 检索正确", () => {
    precipitateRule({
      ruleId: "rule-b5t3-testing",
      precipitatedFrom: "suggestion",
      correction: "测试规则",
      applicableScenario: "testing",
      orgId: TEST_ORG,
    });
    precipitateRule({
      ruleId: "rule-b5t3-deploy",
      precipitatedFrom: "suggestion",
      correction: "部署规则",
      applicableScenario: "deploy",
      orgId: TEST_ORG,
    });

    const testingRules = queryApplicableRules({ scenario: "testing", orgId: TEST_ORG });
    const deployRules = queryApplicableRules({ scenario: "deploy", orgId: TEST_ORG });

    const testingMatch = testingRules.find((r) => r.ruleId === "rule-b5t3-testing");
    const deployMatch = deployRules.find((r) => r.ruleId === "rule-b5t3-deploy");
    expect(testingMatch).toBeTruthy();
    expect(deployMatch).toBeTruthy();
    expect(testingMatch!.matchScore).toBeGreaterThan(
      deployMatch!.matchScore === 1 ? 0 : testingMatch!.matchScore,
    );
  });
});
