import { beforeEach, describe, expect, test } from "bun:test";

import {
  getAlignmentViolations,
  getPermissionAuditSummary,
  getPermissionTimeline,
} from "./agent-permission-audit";
import { db } from "./db";
import { agentAlignmentChecks, agentEvents, agentPermissions } from "./db/schema";

beforeEach(() => {
  // 清空测试数据
  db.delete(agentPermissions).run();
  db.delete(agentAlignmentChecks).run();
  db.delete(agentEvents).run();
});

describe("getPermissionAuditSummary", () => {
  test("空数据库返回零值结构", () => {
    const summary = getPermissionAuditSummary();
    expect(summary.permissionRules.total).toBe(0);
    expect(summary.alignmentChecks.total).toBe(0);
    expect(summary.toolEvents.total).toBe(0);
    expect(summary.policyHits.total).toBe(0);
    expect(summary.alignmentChecks.passRate).toBe(0);
  });

  test("正确统计权限规则", () => {
    db.insert(agentPermissions)
      .values({
        scope: "session",
        scopeRef: "1",
        permission: "bash",
        pattern: "npm *",
        action: "allow",
      })
      .run();
    db.insert(agentPermissions)
      .values({
        scope: "workspace",
        scopeRef: "/test",
        permission: "edit",
        pattern: "src/*",
        action: "deny",
      })
      .run();

    const summary = getPermissionAuditSummary();
    expect(summary.permissionRules.total).toBe(2);
    expect(summary.permissionRules.byScope.session).toBe(1);
    expect(summary.permissionRules.byScope.workspace).toBe(1);
    expect(summary.permissionRules.byAction.allow).toBe(1);
    expect(summary.permissionRules.byAction.deny).toBe(1);
  });

  test("正确统计宪章检查", () => {
    db.insert(agentAlignmentChecks)
      .values({
        skillId: "s1",
        intent: "test",
        compliant: 1,
        violations: "[]",
        stepsChecked: 3,
        support: 5,
        confidence: 0.9,
      })
      .run();
    db.insert(agentAlignmentChecks)
      .values({
        skillId: "s2",
        intent: "test",
        compliant: 0,
        violations: '[{"ruleId":"r1","description":"bad","severity":"critical"}]',
        stepsChecked: 2,
        support: 3,
        confidence: 0.7,
      })
      .run();

    const summary = getPermissionAuditSummary();
    expect(summary.alignmentChecks.total).toBe(2);
    expect(summary.alignmentChecks.compliant).toBe(1);
    expect(summary.alignmentChecks.nonCompliant).toBe(1);
    expect(summary.alignmentChecks.passRate).toBeCloseTo(0.5);
  });

  test("正确统计工具事件", () => {
    db.insert(agentEvents)
      .values({
        conversationId: 1,
        kind: "tool_end",
        toolName: "bash",
        isError: 0,
      })
      .run();
    db.insert(agentEvents)
      .values({
        conversationId: 1,
        kind: "tool_end",
        toolName: "bash",
        isError: 1,
      })
      .run();
    db.insert(agentEvents)
      .values({
        conversationId: 1,
        kind: "tool_end",
        toolName: "write_file",
        isError: 0,
      })
      .run();

    const summary = getPermissionAuditSummary();
    expect(summary.toolEvents.total).toBe(3);
    expect(summary.toolEvents.errors).toBe(1);
    const bash = summary.toolEvents.byTool.find((t) => t.toolName === "bash");
    expect(bash?.total).toBe(2);
    expect(bash?.errors).toBe(1);
  });

  test("时间范围筛选有效", () => {
    const now = Date.now();
    // 插入一条旧数据（时间范围之前）
    db.insert(agentPermissions)
      .values({
        scope: "session",
        scopeRef: "1",
        permission: "bash",
        pattern: "*",
        action: "allow",
        createdAt: now - 100_000,
      })
      .run();
    // 插入一条新数据（时间范围内）
    db.insert(agentPermissions)
      .values({
        scope: "session",
        scopeRef: "1",
        permission: "edit",
        pattern: "*",
        action: "allow",
        createdAt: now,
      })
      .run();

    const summary = getPermissionAuditSummary({ from: now - 1000, to: now + 1000 });
    expect(summary.permissionRules.total).toBe(1);
    expect(summary.permissionRules.byAction.allow).toBe(1);
  });
});

describe("getPermissionTimeline", () => {
  test("返回最近权限记录", () => {
    db.insert(agentPermissions)
      .values({
        scope: "session",
        scopeRef: "1",
        permission: "bash",
        pattern: "npm *",
        action: "allow",
      })
      .run();

    const timeline = getPermissionTimeline(10);
    expect(timeline.length).toBeGreaterThanOrEqual(1);
    expect(timeline[0]?.permission).toBe("bash");
  });

  test("limit 生效", () => {
    for (let i = 0; i < 5; i++) {
      db.insert(agentPermissions)
        .values({
          scope: "session",
          scopeRef: String(i),
          permission: "bash",
          pattern: `cmd${i}`,
          action: "allow",
        })
        .run();
    }

    const timeline = getPermissionTimeline(3);
    expect(timeline.length).toBe(3);
  });
});

describe("getAlignmentViolations", () => {
  test("只返回违规记录", () => {
    db.insert(agentAlignmentChecks)
      .values({
        skillId: "good",
        intent: "test",
        compliant: 1,
        violations: "[]",
        stepsChecked: 1,
        support: 1,
        confidence: 0.5,
      })
      .run();
    db.insert(agentAlignmentChecks)
      .values({
        skillId: "bad",
        intent: "test",
        compliant: 0,
        violations: '[{"ruleId":"r1","description":"bad","severity":"critical"}]',
        stepsChecked: 1,
        support: 1,
        confidence: 0.5,
      })
      .run();

    const violations = getAlignmentViolations(10);
    expect(violations.length).toBe(1);
    expect(violations[0]?.skillId).toBe("bad");
  });
});
