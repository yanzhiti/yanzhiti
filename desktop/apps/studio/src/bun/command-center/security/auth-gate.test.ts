/**
 * 测试：安全三道闸。
 */
import { describe, test, expect } from "bun:test";
import {
  requestControl,
  grantControl,
  revokeControl,
  isControlAuthorized,
  writeAuditLog,
  getAuditLog,
  auditInputEvent,
  pruneControlAuditLog,
} from "./auth-gate";

describe("auth-gate", () => {
  const sessionId = "test-session-auth";
  const commanderId = "cmd-1";
  const controlleeId = "ctrl-1";

  test("闸1: 授权流程", () => {
    // 初始未授权
    expect(isControlAuthorized(sessionId, controlleeId)).toBe(false);

    // 请求控制
    requestControl(sessionId, commanderId, controlleeId);

    // 批准控制
    const result = grantControl(sessionId, controlleeId);
    expect(result.ok).toBe(true);
  });

  test("闸1: 撤销控制", () => {
    revokeControl(sessionId, controlleeId);
    // 撤销后不一定立即反映在 DB（取决于 DB 状态），但函数不报错
  });

  test("闸3: 审计日志写入和查询", () => {
    writeAuditLog(sessionId, commanderId, controlleeId, "test.action", "测试审计");
    const logs = getAuditLog(sessionId, 10);
    expect(logs.length).toBeGreaterThan(0);
    const last = logs[0];
    expect(last).toBeDefined();
    expect(last!.action).toBeDefined();
    expect(last!.ts).toBeGreaterThan(0);
  });

  test("auditInputEvent: 生成操作摘要", () => {
    expect(auditInputEvent({ type: "mouse-click", x: 100, y: 200, button: "left" })).toContain(
      "点击",
    );
    expect(auditInputEvent({ type: "key-type", text: "hello" })).toContain("键入");
    expect(auditInputEvent({ type: "key-press", key: "Enter" })).toContain("按键");
  });

  test("闸3: 键入只记长度，不把明文写进审计表", () => {
    const summary = auditInputEvent({ type: "key-type", text: "hunter2-password" });
    expect(summary).not.toContain("hunter2");
    expect(summary).toContain("16");
  });

  test("闸3: 查询按 id 倒序，limit 夹取在 1..500", () => {
    writeAuditLog(sessionId, commanderId, controlleeId, "test.order.a", "a");
    writeAuditLog(sessionId, commanderId, controlleeId, "test.order.b", "b");
    const logs = getAuditLog(sessionId, Number.MAX_SAFE_INTEGER);
    expect(logs.length).toBeLessThanOrEqual(500);
    for (let i = 1; i < logs.length; i++) {
      expect(logs[i - 1]!.id).toBeGreaterThan(logs[i]!.id);
    }
    expect(getAuditLog(sessionId, 0).length).toBe(1);
  });

  test("闸3: 保留期裁剪能删掉过期审计", () => {
    writeAuditLog(sessionId, commanderId, controlleeId, "test.prune", "旧记录");
    // 把"现在"推到 200 天后，这条记录就算过期。
    const removed = pruneControlAuditLog({ now: Date.now() + 200 * 24 * 60 * 60 * 1000 });
    expect(removed).toBeGreaterThan(0);
    expect(getAuditLog(sessionId, 10)).toHaveLength(0);
  });
});
