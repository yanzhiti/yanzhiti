import { describe, test, expect, beforeEach } from "bun:test";
import {
  pendingSignals,
  clearSignals,
  signalAccountEvent,
  signalWebhookReceived,
  type SignalSource,
} from "./agent-event-bus";

describe("SignalSource 扩展 account (B1-T15)", () => {
  beforeEach(() => {
    clearSignals();
  });

  test("SignalSource 联合类型含 account", () => {
    const source: SignalSource = "account";
    expect(source).toBe("account");
  });

  test("signalAccountEvent 汇入总线", () => {
    signalAccountEvent("account:switching", "切换到账号 B");
    const pending = pendingSignals();
    expect(pending).toHaveLength(1);
    expect(pending[0]!.source).toBe("account");
    expect(pending[0]!.priority).toBe("high");
    expect(pending[0]!.summary).toContain("切换到账号 B");
  });

  test("account:changed 为中优先级", () => {
    signalAccountEvent("account:changed", "已切换");
    const pending = pendingSignals();
    expect(pending[0]!.priority).toBe("medium");
  });

  test("account:open.failed 为中优先级", () => {
    signalAccountEvent("account:open.failed", "打开失败");
    const pending = pendingSignals();
    expect(pending[0]!.priority).toBe("medium");
  });

  test("现有信号源不受影响", () => {
    signalWebhookReceived("test-hook", "body");
    signalAccountEvent("account:switching", "切换中");
    const pending = pendingSignals();
    expect(pending).toHaveLength(2);
    expect(pending.some((s) => s.source === "webhook")).toBe(true);
    expect(pending.some((s) => s.source === "account")).toBe(true);
  });
});
