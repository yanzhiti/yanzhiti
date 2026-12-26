/**
 * O2（第八批）：摘要空返回原始响应记录。
 * L5「模型返回了空摘要」缺下一步取证所需的事实：finish/stop 原因、content 长度、
 * reasoning 长度、是否含 refusal/tool_call、请求 maxTokens、响应 usage。
 * 本测试构造空正文响应，断言日志字段齐全。
 */
import { describe, expect, test } from "bun:test";
import { buildEmptySummaryRawLog } from "./agent-summary";

describe("O2 摘要空返回原始响应日志", () => {
  test("空正文响应：日志含 finish/stop、content 长度、reasoning 长度、refusal/tool_call、maxTokens、usage", () => {
    const log = buildEmptySummaryRawLog({
      attempt: 0,
      maxTokens: 24576,
      stopReason: "stop",
      contentBlocks: [
        { type: "thinking", text: "x".repeat(100) },
        { type: "text", text: "" },
      ],
      usage: { output: 24000, reasoning: 23900, input: 1000 },
    });
    expect(log.event).toBe("agent.compact.summary_empty_raw");
    expect(log.detail).toMatchObject({
      attempt: 0,
      maxTokens: 24576,
      stopReason: "stop",
      contentChars: 0,
      reasoningChars: 100,
      hasRefusal: false,
      hasToolCall: false,
      outputTokens: 24000,
      reasoningTokens: 23900,
      inputTokens: 1000,
    });
  });

  test("refusal 与 tool_call 命中时如实记录为 true", () => {
    const log = buildEmptySummaryRawLog({
      attempt: 1,
      maxTokens: 8192,
      stopReason: "toolUse",
      contentBlocks: [
        { type: "text", text: "拒绝回答", refusal: true },
        { type: "toolCall", name: "read_file" },
      ],
      usage: null,
    });
    expect(log.detail).toMatchObject({
      hasRefusal: true,
      hasToolCall: true,
      stopReason: "toolUse",
      contentChars: 4,
      outputTokens: 0,
      reasoningTokens: 0,
    });
  });

  test("P0 请求层 setup 失败（stop=error / 0 token / errorMessage）：如实落进 message 与 detail", () => {
    const log = buildEmptySummaryRawLog({
      attempt: 0,
      maxTokens: 18022,
      stopReason: "error",
      contentBlocks: [],
      usage: { input: 0, output: 0, reasoning: 0 },
      errorMessage: "The operation was aborted.",
    });
    expect(log.event).toBe("agent.compact.summary_empty_raw");
    expect(log.detail).toMatchObject({
      stopReason: "error",
      contentChars: 0,
      reasoningChars: 0,
      inputTokens: 0,
      outputTokens: 0,
      reasoningTokens: 0,
      errorMessage: "The operation was aborted.",
    });
    expect(log.message).toContain("errorMsg=The operation was aborted.");
  });

  test("contentBlocks/usage 缺失时不抛异常，字段给 0/false", () => {
    const log = buildEmptySummaryRawLog({
      attempt: 0,
      maxTokens: 4096,
      stopReason: undefined,
      contentBlocks: undefined,
      usage: undefined,
    });
    expect(log.detail).toMatchObject({
      stopReason: "unknown",
      contentChars: 0,
      reasoningChars: 0,
      hasRefusal: false,
      hasToolCall: false,
      outputTokens: 0,
    });
  });
});
