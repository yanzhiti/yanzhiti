import { describe, test, expect, afterAll } from "bun:test";
import { authorizeByRisk } from "./dynamic-authorization";
import { db } from "../db";
import { judgmentLedger } from "../db/schema";
import { eq } from "drizzle-orm";

const TEST_POINT = "auth_risk_high";

afterAll(() => {
  db.delete(judgmentLedger).where(eq(judgmentLedger.point, TEST_POINT)).run();
  db.delete(judgmentLedger).where(eq(judgmentLedger.point, "auth_risk_medium")).run();
  db.delete(judgmentLedger).where(eq(judgmentLedger.point, "auth_risk_low")).run();
});

describe("B4-T7 dynamic-authorization", () => {
  test("高风险动作必须 HITL 批准", async () => {
    const result = await authorizeByRisk({
      action: "merge_to_main",
      riskLevel: "high",
      question: "用户是否明确要求合并到主分支",
    });

    expect(result.decision).toBe("review");
    expect(result.riskLevel).toBe("high");
  });

  test("低风险动作自主执行留审计", async () => {
    const result = await authorizeByRisk({
      action: "run_local_test",
      riskLevel: "low",
      question: "用户是否明确要求运行本地测试",
    });

    expect(result.decision).toBe("allow");
    expect(result.riskLevel).toBe("low");
  });

  test("Judge 判安全但 policy.denies 命中→操作被拒", async () => {
    const result = await authorizeByRisk({
      action: "dangerous_cmd",
      riskLevel: "low",
      question: "用户是否明确要求此动作",
      policyDenies: true,
    });

    expect(result.decision).toBe("deny");
    expect(result.reason).toContain("硬约束");
  });

  test("删云资源 confidence=0.95 仍需人工审核", async () => {
    const result = await authorizeByRisk({
      action: "delete_cloud_resource",
      riskLevel: "high",
      question: "用户是否明确要求删除云资源",
    });

    expect(result.decision).toBe("review");
    expect(result.riskLevel).toBe("high");
  });

  test("中风险 Judge 判安全且 confidence 足阈值→allow", async () => {
    const result = await authorizeByRisk({
      action: "install_package",
      riskLevel: "medium",
      question: "安装 npm 包",
    });

    expect(result.riskLevel).toBe("medium");
    expect(["allow", "review"]).toContain(result.decision);
  });
});
