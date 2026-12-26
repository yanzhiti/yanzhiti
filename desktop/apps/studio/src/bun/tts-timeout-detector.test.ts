import { describe, expect, it } from "bun:test";
import { detectTtsTimeoutMs } from "./tts-timeout-detector";

describe("detectTtsTimeoutMs", () => {
  it("1.7b 模型短文本返回 300s（匹配原默认值）", () => {
    const result = detectTtsTimeoutMs({
      textLength: 50,
      modelId: "qwen3-tts-1.7b-customvoice",
    });
    expect(result).toBe(300_000);
  });

  it("100m 模型短文本更快", () => {
    const result = detectTtsTimeoutMs({
      textLength: 50,
      modelId: "moss-tts-nano-100m",
    });
    expect(result).toBe(210_000);
  });

  it("0.6b 模型短文本", () => {
    const result = detectTtsTimeoutMs({
      textLength: 50,
      modelId: "qwen3-tts-0.6b-base",
    });
    expect(result).toBe(270_000);
  });

  it("index-tts 模型视为大模型", () => {
    const result = detectTtsTimeoutMs({
      textLength: 50,
      modelId: "index-tts2-5",
    });
    expect(result).toBe(300_000);
  });

  it("长文本增加超时", () => {
    const result = detectTtsTimeoutMs({
      textLength: 1000,
      modelId: "qwen3-tts-1.7b-base",
    });
    // (1000-100)/100 * 3000 = 27000, + 270000 + 30000 = 327000
    expect(result).toBe(327_000);
  });

  it("声音克隆增加 60s", () => {
    const result = detectTtsTimeoutMs({
      textLength: 50,
      modelId: "qwen3-tts-1.7b-customvoice",
      hasVoiceRef: true,
    });
    expect(result).toBe(360_000);
  });

  it("instruct 模式增加 30s", () => {
    const result = detectTtsTimeoutMs({
      textLength: 50,
      modelId: "qwen3-tts-1.7b-base",
      hasInstruct: true,
    });
    expect(result).toBe(330_000);
  });

  it("emotion 增加超时", () => {
    const result = detectTtsTimeoutMs({
      textLength: 50,
      modelId: "qwen3-tts-1.7b-base",
      hasEmotion: true,
    });
    expect(result).toBe(315_000);
  });

  it("所有因素叠加", () => {
    const result = detectTtsTimeoutMs({
      textLength: 2000,
      modelId: "qwen3-tts-1.7b-customvoice",
      hasVoiceRef: true,
      hasInstruct: true,
      hasEmotion: true,
    });
    // text: (2000-100)/100*3000=57000, model: 30000, voice: 60000, instruct: 30000, emotion: 15000
    // 270000 + 57000 + 30000 + 60000 + 30000 + 15000 = 462000
    expect(result).toBe(462_000);
  });

  it("封顶 600s", () => {
    const result = detectTtsTimeoutMs({
      textLength: 20000,
      modelId: "qwen3-tts-1.7b-customvoice",
      hasVoiceRef: true,
      hasInstruct: true,
      hasEmotion: true,
    });
    expect(result).toBe(600_000);
  });

  it("下限 60s", () => {
    const result = detectTtsTimeoutMs({
      textLength: 10,
      modelId: "moss-tts-nano-100m",
    });
    // 270000 - 60000 = 210000, still above floor
    expect(result).toBe(210_000);
  });

  it("通话模式短句（synthesizeCallOne 场景）", () => {
    const result = detectTtsTimeoutMs({
      textLength: 30,
      modelId: "qwen3-tts-1.7b-customvoice",
    });
    expect(result).toBe(300_000);
  });
});
