import { beforeEach, describe, expect, test } from "bun:test";

import {
  CORRECTION_RATE_THRESHOLD,
  getCalibrationStats,
  recordCorrectionEvent,
  type CorrectionEvent,
} from "./agent-feedback";
import { db } from "./db";
import { agentFeedback } from "./db/schema";

beforeEach(() => {
  db.delete(agentFeedback).run();
});

describe("recordCorrectionEvent", () => {
  test("记录一条推翻事件（isNegative=1）", () => {
    const event: CorrectionEvent = {
      originalDecision: "ask",
      userDecision: "override",
      permission: "bash",
      pattern: "npm test",
      timestamp: Date.now(),
    };
    recordCorrectionEvent(event);
    const rows = db.select().from(agentFeedback).all();
    expect(rows.length).toBe(1);
    expect(rows[0]?.kind).toBe("correction");
    expect(rows[0]?.toolName).toBe("correction:bash");
    expect(rows[0]?.isNegative).toBe(1);
    expect(rows[0]?.comment).toContain("ask → override");
  });

  test("记录一条接受事件（isNegative=0）", () => {
    const event: CorrectionEvent = {
      originalDecision: "ask",
      userDecision: "accept",
      permission: "edit",
      pattern: "src/foo.ts",
      timestamp: Date.now(),
    };
    recordCorrectionEvent(event);
    const rows = db.select().from(agentFeedback).all();
    expect(rows.length).toBe(1);
    expect(rows[0]?.isNegative).toBe(0);
  });
});

describe("getCalibrationStats", () => {
  test("空数据库返回零值", () => {
    const stats = getCalibrationStats();
    expect(stats.totalDecisions).toBe(0);
    expect(stats.correctionRate).toBe(0);
    expect(stats.alertTriggered).toBe(false);
    expect(stats.recommendation).toBe("none");
  });

  test("正确计算修正率", () => {
    // 3 次接受，2 次推翻
    for (let i = 0; i < 3; i++) {
      recordCorrectionEvent({
        originalDecision: "ask",
        userDecision: "accept",
        permission: "bash",
        pattern: `cmd${i}`,
        timestamp: Date.now(),
      });
    }
    for (let i = 0; i < 2; i++) {
      recordCorrectionEvent({
        originalDecision: "ask",
        userDecision: "override",
        permission: "bash",
        pattern: `cmd${i}`,
        timestamp: Date.now(),
      });
    }

    const stats = getCalibrationStats();
    expect(stats.totalDecisions).toBe(5);
    expect(stats.overrides).toBe(2);
    expect(stats.correctionRate).toBeCloseTo(0.4);
    expect(stats.alertTriggered).toBe(false); // 0.4 < 0.5
    expect(stats.recommendation).toBe("none");
  });

  test("修正率 >50% 触发降级建议", () => {
    // 2 次接受， 3 次推翻
    for (let i = 0; i < 2; i++) {
      recordCorrectionEvent({
        originalDecision: "ask",
        userDecision: "accept",
        permission: "edit",
        pattern: `file${i}`,
        timestamp: Date.now(),
      });
    }
    for (let i = 0; i < 3; i++) {
      recordCorrectionEvent({
        originalDecision: "ask",
        userDecision: "override",
        permission: "edit",
        pattern: `file${i}`,
        timestamp: Date.now(),
      });
    }

    const stats = getCalibrationStats();
    expect(stats.correctionRate).toBeCloseTo(0.6);
    expect(stats.alertTriggered).toBe(true);
    expect(stats.recommendation).toBe("downgrade_to_manual");
  });

  test("按权限分类统计正确", () => {
    recordCorrectionEvent({
      originalDecision: "ask",
      userDecision: "override",
      permission: "bash",
      pattern: "cmd1",
      timestamp: Date.now(),
    });
    recordCorrectionEvent({
      originalDecision: "ask",
      userDecision: "accept",
      permission: "edit",
      pattern: "file1",
      timestamp: Date.now(),
    });

    const stats = getCalibrationStats();
    expect(stats.byPermission.length).toBe(2);
    const bashStats = stats.byPermission.find((p) => p.permission === "bash");
    expect(bashStats?.total).toBe(1);
    expect(bashStats?.overrides).toBe(1);
    expect(bashStats?.correctionRate).toBe(1);
  });

  test("兼容升级前的旧数据（kind='tool' + correction: 前缀）", () => {
    // 升级前写入的记录 kind='tool'，getCalibrationStats 仍应能统计到
    db.insert(agentFeedback)
      .values({
        kind: "tool",
        toolName: "correction:bash",
        isNegative: 1,
        comment: "ask → override: legacy",
      })
      .run();
    const stats = getCalibrationStats();
    expect(stats.totalDecisions).toBe(1);
    expect(stats.overrides).toBe(1);
    expect(stats.correctionRate).toBe(1);
  });

  test("阈值常量", () => {
    expect(CORRECTION_RATE_THRESHOLD).toBe(0.5);
  });
});
