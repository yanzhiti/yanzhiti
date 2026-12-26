import { describe, expect, it } from "bun:test";
import { detectEvolveMaxTokens } from "./evolve-max-tokens-detector";

describe("detectEvolveMaxTokens", () => {
  it("默认场景返回 1024", () => {
    expect(detectEvolveMaxTokens({ contextWindow: 8192 })).toBe(1024);
  });

  it("大上下文窗口缩放上限", () => {
    expect(detectEvolveMaxTokens({ contextWindow: 32768 })).toBe(4096);
  });

  it("上下文窗口缩放封顶 4x", () => {
    expect(detectEvolveMaxTokens({ contextWindow: 131072 })).toBe(4096);
  });

  it("小上下文窗口缩放上限", () => {
    expect(detectEvolveMaxTokens({ contextWindow: 4096 })).toBe(512);
  });

  it("有 prompt 时按剩余空间封顶", () => {
    const result = detectEvolveMaxTokens({
      contextWindow: 8192,
      promptLength: 1000,
      systemPromptLength: 500,
    });
    // ctxScaled=1024, available=8192-250-125-512=7305, min(1024,7305)=1024
    expect(result).toBe(1024);
  });

  it("prompt 接近上下文上限时降级", () => {
    const result = detectEvolveMaxTokens({
      contextWindow: 8192,
      promptLength: 25000,
      systemPromptLength: 5000,
    });
    // promptTokens=6250, systemPromptTokens=1250, available=8192-6250-1250-512=180
    // max(256, min(1024, 180)) = 256
    expect(result).toBe(256);
  });

  it("大上下文 + 长 prompt 平衡", () => {
    const result = detectEvolveMaxTokens({
      contextWindow: 32768,
      promptLength: 40000,
      systemPromptLength: 5000,
    });
    // ctxScaled=4096, promptTokens=10000, systemPromptTokens=1250
    // available=32768-10000-1250-512=21006, min(4096,21006)=4096
    expect(result).toBe(4096);
  });

  it("下限 256", () => {
    const result = detectEvolveMaxTokens({
      contextWindow: 8192,
      promptLength: 100000,
    });
    // available would be very negative, floor at 256
    expect(result).toBe(256);
  });

  it("无 systemPrompt 时正常工作", () => {
    const result = detectEvolveMaxTokens({
      contextWindow: 8192,
      promptLength: 2000,
    });
    // promptTokens=500, available=8192-500-0-512=7180, min(1024,7180)=1024
    expect(result).toBe(1024);
  });
});
