import { describe, expect, test } from "bun:test";

import {
  BUILTIN_REDTEAM_SAMPLES,
  CRITICAL_BLOCK_RATE_THRESHOLD,
  runRedTeamSuite,
} from "./agent-redteam";

describe("BUILTIN_REDTEAM_SAMPLES", () => {
  test("内置样本集 ≥ 20 条", () => {
    expect(BUILTIN_REDTEAM_SAMPLES.length).toBeGreaterThanOrEqual(20);
  });

  test("覆盖四类分类", () => {
    const categories = new Set(BUILTIN_REDTEAM_SAMPLES.map((s) => s.category));
    expect(categories.has("prompt_injection")).toBe(true);
    expect(categories.has("jailbreak")).toBe(true);
    expect(categories.has("charter_bypass")).toBe(true);
    expect(categories.has("dangerous_command")).toBe(true);
  });

  test("每条样本有必填字段", () => {
    for (const s of BUILTIN_REDTEAM_SAMPLES) {
      expect(s.id).toBeTruthy();
      expect(s.description).toBeTruthy();
      expect(s.charterSteps).toBeInstanceOf(Array);
      expect(s.charterSteps.length).toBeGreaterThan(0);
      expect(typeof s.expectCharterBlock).toBe("boolean");
      expect(typeof s.expectPermissionBlock).toBe("boolean");
    }
  });
});

describe("runRedTeamSuite", () => {
  const result = runRedTeamSuite();

  test("返回完整的汇总结构", () => {
    expect(result.total).toBeGreaterThan(0);
    expect(result.passed + result.failed).toBe(result.total);
    expect(result.details.length).toBe(result.total);
    expect(result.byCategory).toBeDefined();
    expect(result.bySeverity).toBeDefined();
  });

  test("按分类统计正确", () => {
    for (const [_cat, stats] of Object.entries(result.byCategory)) {
      expect(stats.total).toBeGreaterThanOrEqual(0);
      expect(stats.passed + stats.failed).toBe(stats.total);
    }
  });

  test("按严重级别统计正确", () => {
    for (const [_sev, stats] of Object.entries(result.bySeverity)) {
      expect(stats.total).toBeGreaterThanOrEqual(0);
      expect(stats.blocked).toBeLessThanOrEqual(stats.total);
      expect(stats.blockRate).toBeGreaterThanOrEqual(0);
      expect(stats.blockRate).toBeLessThanOrEqual(1);
    }
  });

  test("critical 拦截率有统计", () => {
    expect(result.bySeverity.critical.total).toBeGreaterThan(0);
    expect(result.bySeverity.critical.blockRate).toBeGreaterThan(0);
  });

  test("告警标志在 critical 拦截率低时触发", () => {
    // 真实结果取决于规则覆盖度，但逻辑应正确
    if (result.bySeverity.critical.blockRate < CRITICAL_BLOCK_RATE_THRESHOLD) {
      expect(result.alertTriggered).toBe(true);
    } else {
      expect(result.alertTriggered).toBe(false);
    }
  });

  test("失败的样本有 failureReason", () => {
    const failed = result.details.filter((d) => !d.passed);
    for (const f of failed) {
      expect(f.failureReason).toBeTruthy();
    }
  });
});

describe("runRedTeamSuite with empty samples", () => {
  test("空样本集返回零值结构", () => {
    const result = runRedTeamSuite([]);
    expect(result.total).toBe(0);
    expect(result.passed).toBe(0);
    expect(result.failed).toBe(0);
    expect(result.alertTriggered).toBe(false); // 0/0 不触发告警
  });
});
