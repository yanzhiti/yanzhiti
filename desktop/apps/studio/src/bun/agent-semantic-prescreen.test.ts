/**
 * 语义相关性预筛测试。
 *
 * 验证：锚点选取、相似度打分、低相关标记、短消息保护。
 */
import { describe, expect, it } from "bun:test";
import { semanticRelevancePrescreen, rankByRelevance } from "./agent-semantic-prescreen";

describe("semanticRelevancePrescreen", () => {
  it("消息太少时跳过（返回全 1 分）", () => {
    const messages = [
      { role: "user", content: "hello" },
      { role: "assistant", content: "hi" },
    ];
    const result = semanticRelevancePrescreen(messages);
    expect(result.scores).toEqual([1, 1]);
    expect(result.lowRelevanceIndices.size).toBe(0);
    expect(result.anchorIndex).toBe(-1);
  });

  it("正确选取最近的 user 消息作为锚点", () => {
    const messages = [
      { role: "user", content: "帮我修复 auth 模块的 bug" },
      { role: "assistant", content: "我来看看 auth.ts 文件" },
      { role: "toolResult", content: "auth.ts 内容..." },
      { role: "assistant", content: "找到了 bug" },
      { role: "user", content: "帮我写一个 test 文件" },
    ];
    const result = semanticRelevancePrescreen(messages);
    expect(result.anchorIndex).toBe(4);
  });

  it("与锚点语义相关的消息得分更高", () => {
    const messages = [
      { role: "user", content: "帮我修复 authentication 模块的 bug" },
      { role: "assistant", content: "查看 authentication 代码" },
      { role: "toolResult", content: "authentication module source code" },
      { role: "assistant", content: "找到了问题" },
      { role: "user", content: "修复 authentication 的 bug" },
    ];
    const result = semanticRelevancePrescreen(messages, 0.03);
    expect(result.anchorIndex).toBe(4);
    // authentication 相关的消息应该比"找到了问题"得分更高
    const authScore = result.scores[0]!;
    const unrelatedScore = result.scores[3]!;
    expect(authScore).toBeGreaterThan(unrelatedScore);
  });

  it("低相关消息被标记", () => {
    const messages = [
      { role: "user", content: "fix authentication module bug" },
      { role: "assistant", content: "checking authentication code" },
      { role: "toolResult", content: "the quick brown fox jumps over the lazy dog repeatedly" },
      { role: "assistant", content: "found issue" },
      { role: "user", content: "fix authentication bug now" },
    ];
    const result = semanticRelevancePrescreen(messages, 0.05);
    expect(result.lowRelevanceIndices.size).toBeGreaterThan(0);
    // "the quick brown fox..." 消息应该被标记低相关
    expect(result.lowRelevanceIndices.has(2)).toBe(true);
  });

  it("rankByRelevance 与 semanticRelevancePrescreen 同构", () => {
    const messages = [
      { role: "user", content: "fix authentication module bug" },
      { role: "assistant", content: "checking authentication code" },
      { role: "toolResult", content: "completely unrelated gardening tips" },
      { role: "assistant", content: "found issue" },
      { role: "user", content: "fix authentication bug now" },
    ];
    const a = semanticRelevancePrescreen(messages);
    const b = rankByRelevance(messages);
    expect(b.scores).toEqual(a.scores);
    expect(b.lowRelevanceIndices).toEqual(a.lowRelevanceIndices);
  });
});
