import { describe, expect, it } from "bun:test";
import { splitTranslationChunks } from "./translate";

describe("splitTranslationChunks", () => {
  it("短文本返回单块", () => {
    const chunks = splitTranslationChunks("你好，世界。");
    expect(chunks).toHaveLength(1);
    expect(chunks[0]).toBe("你好，世界。");
  });

  it("空文本返回空数组", () => {
    expect(splitTranslationChunks("")).toEqual([]);
    expect(splitTranslationChunks("   \n\n  ")).toEqual([]);
  });

  it("多段落按段落边界切分，不跨段拼接", () => {
    // 单段约 850 token（不超 1800 预算，保留整体），三段累积 2550 → 触发分块。
    const para = "这是一段足够长的中文文本用于触发分块。".repeat(50);
    const text = `${para}\n\n${para}\n\n${para}`;
    const chunks = splitTranslationChunks(text);
    expect(chunks.length).toBeGreaterThan(1);
    for (const c of chunks) expect(c.trim().length).toBeGreaterThan(0);
    // 每块都是完整段落的拼接（不跨段硬切）
    const joined = chunks.join("\n\n");
    for (let i = 0; i < 3; i++) expect(joined).toContain(para);
  });

  it("单段落超限时降级按行/句/字符切分", () => {
    // 单段无换行，超长 → 必须按句号或字符硬切
    const long = "这是一句很长的话".repeat(500);
    const chunks = splitTranslationChunks(long);
    expect(chunks.length).toBeGreaterThan(1);
    for (const c of chunks) expect(c.trim().length).toBeGreaterThan(0);
  });

  it("英文长文本按段落切分", () => {
    const para = "The quick brown fox jumps over the lazy dog. ".repeat(50);
    const text = `${para}\n\n${para}`;
    const chunks = splitTranslationChunks(text);
    expect(chunks.length).toBeGreaterThanOrEqual(1);
    for (const c of chunks) expect(c.trim().length).toBeGreaterThan(0);
  });

  it("英文单行长段句级切分保留句间空格", () => {
    // 无换行的英文长段，小预算强制走句级切分
    const sentence = "The quick brown fox jumps over the lazy dog.";
    const text = Array.from({ length: 20 }, () => sentence).join(" ");
    const chunks = splitTranslationChunks(text, 50);
    expect(chunks.length).toBeGreaterThan(1);
    // 拼接后必须还原原文 —— 句间空格不能丢（旧实现 \s* 会把 "dog. The" 变 "dog.The"）
    expect(chunks.join("")).toBe(text);
  });

  it("自定义 budget 生效：更小预算产生更多块", () => {
    const text = "一段中等长度的文本用于对比不同预算下的分块数量。".repeat(10);
    const big = splitTranslationChunks(text, 4000);
    const small = splitTranslationChunks(text, 200);
    expect(small.length).toBeGreaterThan(big.length);
  });
});
