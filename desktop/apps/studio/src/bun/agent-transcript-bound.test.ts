import { describe, expect, test } from "bun:test";

import {
  boundTranscript,
  DEFAULT_TRANSCRIPT_MAX_MESSAGES,
} from "./agent-transcript-bound";

type Msg = { role: string; content: string };

function makeMessages(n: number): Msg[] {
  const out: Msg[] = [{ role: "system", content: "system prompt" }];
  out.push({ role: "user", content: "task statement" });
  for (let i = 0; i < n; i += 1) {
    out.push({ role: "assistant", content: `answer ${i}` });
    out.push({ role: "user", content: `follow ${i}` });
  }
  return out;
}

const placeholder = (dropped: number): Msg => ({
  role: "user",
  content: `（已省略 ${dropped} 条历史消息）`,
});

describe("boundTranscript", () => {
  test("未超上限：原样返回，同一引用（避免无意义写回）", () => {
    const messages = makeMessages(3);
    const result = boundTranscript(messages, { maxMessages: 120, placeholder });
    expect(result.dropped).toBe(0);
    expect(result.messages).toBe(messages);
    expect(result.tokensAfter).toBe(result.tokensBefore);
  });

  test("超条数上限：折叠中间，保留头（system + 首条 user）与最近消息", () => {
    const messages = makeMessages(100);
    const maxMessages = 20;
    const result = boundTranscript(messages, { maxMessages, placeholder });
    expect(result.dropped).toBeGreaterThan(0);
    expect(result.messages.length).toBeLessThanOrEqual(maxMessages);
    // 头部保护段还在。
    expect(result.messages[0]?.role).toBe("system");
    expect(result.messages[1]?.role).toBe("user");
    expect(result.messages[1]?.content).toBe("task statement");
    // 占位存在。
    expect(result.messages.some((m) => m.content.includes("已省略"))).toBe(true);
    // 最近消息保留。
    expect(result.messages[result.messages.length - 1]?.content).toBe("follow 99");
    // token 数下降。
    expect(result.tokensAfter).toBeLessThan(result.tokensBefore);
  });

  test("裁剪后尾部若以 toolResult 开头会被移除（避免 OpenAI 兼容服务 400）", () => {
    const messages: Msg[] = [
      { role: "system", content: "sys" },
      { role: "user", content: "task" },
      ...Array.from({ length: 30 }, (_, i) => ({
        role: "assistant",
        content: `msg ${i}`,
      })),
      // 一条孤立的 toolResult 出现在被保留段的开头边界。
      { role: "toolResult", content: "orphan tool result" },
      { role: "assistant", content: "final" },
    ];
    const result = boundTranscript(messages, { maxMessages: 8, placeholder });
    // 占位之后的第一条不能是 toolResult。
    const phIdx = result.messages.findIndex((m) => m.content.includes("已省略"));
    if (phIdx >= 0 && phIdx + 1 < result.messages.length) {
      expect(result.messages[phIdx + 1]?.role).not.toBe("toolResult");
    }
    // 最后一条消息总是保留。
    expect(result.messages[result.messages.length - 1]?.content).toBe("final");
  });

  test("折叠边界不破坏最新工具回合：assistant(tool_calls) 不会失去它的 toolResult", () => {
    // 回归：旧实现在 candidates（从新到旧）的**开头**剥 toolResult，等于把刚刚执行完
    // 的工具结果删掉，留下 assistant(tool_calls) 孤儿 → OpenAI 兼容服务 400 →
    // 用户看到「上下文一满就不工作」。折叠边界在**最旧**一端，不能动最新尾部。
    const messages: (Msg & { toolCallId?: string })[] = [
      { role: "system", content: "sys" },
      { role: "user", content: "task" },
    ];
    for (let i = 0; i < 20; i += 1) {
      messages.push({ role: "assistant", content: `a${i}` });
      messages.push({ role: "user", content: `u${i}` });
    }
    messages.push({
      role: "assistant",
      content: [{ type: "toolCall", id: "call-final", name: "read_file", arguments: {} }] as never,
    });
    messages.push({
      role: "toolResult",
      toolCallId: "call-final",
      content: [{ type: "text", text: "RESULT-FINAL" }] as never,
    });

    const result = boundTranscript(messages, { maxMessages: 10, placeholder });
    // 最新的 toolResult 必须完好保留。
    const last = result.messages[result.messages.length - 1] as Msg & { toolCallId?: string };
    expect(last.role).toBe("toolResult");
    expect(last.toolCallId).toBe("call-final");
    // 每个 assistant toolCall 都有对应的 toolResult。
    const callIds = new Set<string>();
    const resultIds = new Set<string>();
    for (const message of result.messages as (Msg & { toolCallId?: string })[]) {
      if (message.role === "assistant" && Array.isArray(message.content)) {
        for (const part of message.content as { type?: string; id?: string }[]) {
          if (part.type === "toolCall" && part.id) callIds.add(part.id);
        }
      }
      if (message.role === "toolResult" && message.toolCallId) resultIds.add(message.toolCallId);
    }
    for (const id of callIds) expect(resultIds.has(id)).toBe(true);
    // 占位之后的第一条不能是孤儿 toolResult。
    const phIdx = result.messages.findIndex((m) => String(m.content).includes("已省略"));
    expect(phIdx).toBeGreaterThanOrEqual(0);
    expect((result.messages[phIdx + 1] as Msg).role).not.toBe("toolResult");
  });

  test("折叠边界恰好落在孤儿 toolResult 上时会被剥掉", () => {
    // 旧工具回合的 assistant(toolCall) 因 token 预算被折叠掉，只剩它的 toolResult
    // 卡在保留区最旧位置 —— 必须剥掉，否则就是孤儿 toolResult（400）。
    const huge = "x".repeat(10000);
    const messages = [
      { role: "system", content: "sys" },
      { role: "user", content: "task" },
      {
        role: "assistant",
        // 这个助手消息本身巨大（超出 token 预算），会连同它的 toolCall 一起被折叠掉；
        // 它后面的 toolResult 很小、会留在保留区最旧位置，形成孤儿。
        content: [
          { type: "toolCall", id: "old", name: "read_file", arguments: {} },
          { type: "text", text: huge },
        ] as never,
      },
      {
        role: "toolResult",
        toolCallId: "old",
        content: [{ type: "text", text: "ORPHAN-RESULT" }] as never,
      },
      { role: "assistant", content: "a0" },
      { role: "user", content: "u0" },
      { role: "assistant", content: "a1" },
      { role: "user", content: "u1" },
    ];
    const result = boundTranscript(messages, { maxTokens: 400, placeholder });
    expect(result.dropped).toBeGreaterThan(0);
    // 最近的小消息确实在保留区里（说明裁剪真的走到了这个边界）。
    expect(JSON.stringify(result.messages)).toContain("u0");
    expect(JSON.stringify(result.messages)).not.toContain("ORPHAN-RESULT");
    const phIdx = result.messages.findIndex((m) => String(m.content).includes("已省略"));
    expect(phIdx).toBeGreaterThanOrEqual(0);
    expect((result.messages[phIdx + 1] as Msg).role).not.toBe("toolResult");
  });

  test("重复裁剪幂等：第二次不再产生 dropped", () => {
    const messages = makeMessages(80);
    const first = boundTranscript(messages, { maxMessages: 16, placeholder });
    const second = boundTranscript(first.messages, { maxMessages: 16, placeholder });
    expect(second.dropped).toBe(0);
    expect(second.messages).toBe(first.messages);
  });

  test("token 软上限也会触发裁剪（条数没超但内容很长）", () => {
    const messages: Msg[] = [
      { role: "system", content: "sys" },
      { role: "user", content: "task" },
      ...Array.from({ length: 10 }, (_, i) => ({
        role: "assistant",
        content: `long content ${i} `.repeat(2000),
      })),
    ];
    const result = boundTranscript(messages, {
      maxMessages: DEFAULT_TRANSCRIPT_MAX_MESSAGES,
      maxTokens: 100,
      placeholder,
    });
    expect(result.dropped).toBeGreaterThan(0);
    expect(result.messages.length).toBeLessThanOrEqual(DEFAULT_TRANSCRIPT_MAX_MESSAGES);
  });

  test("不修改入参数组", () => {
    const messages = makeMessages(50);
    const snapshot = messages.map((m) => ({ ...m }));
    boundTranscript(messages, { maxMessages: 10, placeholder });
    expect(messages).toEqual(snapshot);
  });
});
