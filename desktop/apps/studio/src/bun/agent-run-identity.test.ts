import { describe, expect, test, mock } from "bun:test";
import * as realLog from "./app-log";

// O1 测试要断言"构造运行开始，日志含全部字段"——mock logEvent 捕获事件。
const captured: { event?: string; detail?: Record<string, unknown>; message?: string }[] = [];
mock.module("./app-log", () => ({
  ...realLog,
  logEvent: (e: { event?: string; detail?: Record<string, unknown>; message?: string }) => {
    captured.push(e);
    return e;
  },
}));

const { buildRunIdentityDetail, logRunIdentity } = await import("./agent-run-identity");

// 第八批 O1：模型身份入日志——构造运行开始，断言日志 detail 含全部字段。
describe("O1 运行身份日志 detail", () => {
  test("含 conversationId/modelId/provider/contextWindow/thinking/gitHash 全部字段", () => {
    const detail = buildRunIdentityDetail({
      conversationId: 31,
      modelId: "qwen4-35b-a3b-ud-iq3_xxs",
      provider: "yanzhiti-desk",
      contextWindow: 32768,
      thinking: "medium",
      gitHash: "c4224533bc706496931b3358686c799a9e020ec8",
    });
    expect(detail.conversationId).toBe(31);
    expect(detail.modelId).toBe("qwen4-35b-a3b-ud-iq3_xxs");
    expect(detail.provider).toBe("yanzhiti-desk");
    expect(detail.contextWindow).toBe(32768);
    expect(detail.thinking).toBe("medium");
    expect(detail.gitHash).toBe("c4224533bc706496931b3358686c799a9e020ec8");
  });

  test("thinking 关闭时如实记录 off；gitHash 缺省为 unknown", () => {
    const detail = buildRunIdentityDetail({
      conversationId: 7,
      modelId: "glm-5.3-flash",
      provider: "remote",
      contextWindow: 256000,
      thinking: "off",
    });
    expect(detail.thinking).toBe("off");
    expect(detail.gitHash).toBe("unknown");
  });

  test("logRunIdentity 写出 agent.run.identity 事件且 detail 全字段齐全", () => {
    captured.length = 0;
    logRunIdentity({
      conversationId: 31,
      modelId: "qwen4-35b-a3b-ud-iq3_xxs",
      provider: "yanzhiti-desk",
      contextWindow: 32768,
      thinking: "high",
      gitHash: "abc123",
    });
    expect(captured.length).toBe(1);
    expect(captured[0]!.event).toBe("agent.run.identity");
    const d = captured[0]!.detail!;
    for (const k of ["conversationId", "modelId", "provider", "contextWindow", "thinking", "gitHash"]) {
      expect(d[k]).toBeDefined();
    }
    expect(d.modelId).toBe("qwen4-35b-a3b-ud-iq3_xxs");
    expect(captured[0]!.message).toContain("运行开始");
  });
});
