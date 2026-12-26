import { describe, expect, test } from "bun:test";
import {
  compactMessages,
  isNegativeConclusionMessage,
  type RoughMessage,
} from "./agent-compaction";

// 第七批 M3：负面知识保护——trim/prune 保留最近 K 条含负面结论的工具结果。
const msg = (role: string, text: string): RoughMessage => ({ role, content: text });
const placeholder: (n: number, dropped: RoughMessage[]) => RoughMessage = (n) =>
  msg("user", `[省略 ${n} 条]`);

describe("M3 负面知识保护", () => {
  test("isNegativeConclusionMessage 命中 not found/不存在/failed/error", () => {
    expect(isNegativeConclusionMessage(msg("toolResult", "Not found: D:\\x\\bun\\agent"))).toBe(true);
    expect(isNegativeConclusionMessage(msg("tool", "没有找到匹配的历史事件。"))).toBe(true);
    expect(isNegativeConclusionMessage(msg("toolResult", "command failed with exit 1"))).toBe(true);
    expect(isNegativeConclusionMessage(msg("toolResult", "bash: error: something"))).toBe(true);
    expect(isNegativeConclusionMessage(msg("toolResult", "account-id.test.ts\nhealthy.ts"))).toBe(false);
    // 非工具结果即使含负面词也不算（保护对象是"工具结果"）
    expect(isNegativeConclusionMessage(msg("user", "failed to think"))).toBe(false);
  });

  test("裁剪后最近 K 条负面结论工具结果仍在", () => {
    // 构造：任务陈述(保护) + 20 条普通工具结果 + 3 条负面结论（最近）
    const messages: RoughMessage[] = [msg("user", "任务")];
    for (let i = 0; i < 20; i++) messages.push(msg("toolResult", `normal result ${i} ${"y".repeat(80)}`));
    messages.push(msg("toolResult", "Not found: apps/studio/src/bun/agent"));
    messages.push(msg("toolResult", "没有找到匹配的历史事件。"));
    messages.push(msg("toolResult", "git command failed"));

    // 极小预算，强制大幅裁剪
    const compacted = compactMessages(messages, 200, placeholder, 1, undefined, 3);
    const keptText = compacted.messages.map((m) => (typeof m.content === "string" ? m.content : "")).join("\n");
    expect(keptText).toContain("Not found: apps/studio/src/bun/agent");
    expect(keptText).toContain("没有找到匹配的历史事件。");
    expect(keptText).toContain("git command failed");
  });

  test("negativeKeep=0（默认）时行为不变——不额外保留负面结论", () => {
    const messages: RoughMessage[] = [msg("user", "任务")];
    for (let i = 0; i < 30; i++) messages.push(msg("toolResult", `normal ${i} ${"z".repeat(80)}`));
    const before = compactMessages(messages, 200, placeholder, 1, undefined, 0);
    const after = compactMessages(messages, 200, placeholder, 1);
    expect(after.dropped).toBe(before.dropped);
  });
});
