import { describe, expect, it } from "bun:test";
import { detectEvolveTimeoutMs } from "./evolve-timeout-detector";

describe("detectEvolveTimeoutMs", () => {
  it("默认场景返回 60s", () => {
    const result = detectEvolveTimeoutMs({
      contextWindow: 8192,
      maxTokens: 1024,
      promptLength: 1000,
      serverRunning: true,
    });
    expect(result).toBe(60_000);
  });

  it("大上下文窗口增加超时", () => {
    const result = detectEvolveTimeoutMs({
      contextWindow: 32768,
      maxTokens: 1024,
      promptLength: 1000,
      serverRunning: true,
    });
    // (32768-8192)/8192 * 15000 = 3 * 15000 = 45000
    expect(result).toBe(105_000);
  });

  it("更多 maxTokens 增加超时", () => {
    const result = detectEvolveTimeoutMs({
      contextWindow: 8192,
      maxTokens: 2048,
      promptLength: 1000,
      serverRunning: true,
    });
    // (2048-1024)/1024 * 20000 = 1 * 20000 = 20000
    expect(result).toBe(80_000);
  });

  it("长 prompt 增加超时", () => {
    const result = detectEvolveTimeoutMs({
      contextWindow: 8192,
      maxTokens: 1024,
      promptLength: 6000,
      serverRunning: true,
    });
    // (6000-2000)/2000 * 10000 = 2 * 10000 = 20000
    expect(result).toBe(80_000);
  });

  it("系统 prompt 也计入 prompt 长度", () => {
    const result = detectEvolveTimeoutMs({
      contextWindow: 8192,
      maxTokens: 1024,
      promptLength: 1000,
      systemPromptLength: 3000,
      serverRunning: true,
    });
    // totalPrompt = 4000, (4000-2000)/2000 * 10000 = 10000
    expect(result).toBe(70_000);
  });

  it("服务器非应用拉起时加 20s 缓冲", () => {
    const result = detectEvolveTimeoutMs({
      contextWindow: 8192,
      maxTokens: 1024,
      promptLength: 1000,
      serverRunning: false,
    });
    expect(result).toBe(80_000);
  });

  it("所有因素叠加", () => {
    const result = detectEvolveTimeoutMs({
      contextWindow: 32768,
      maxTokens: 2048,
      promptLength: 6000,
      systemPromptLength: 2000,
      serverRunning: false,
    });
    // ctx: 45000, token: 20000, prompt: (8000-2000)/2000*10000=30000, server: 20000
    // total: 60000 + 45000 + 20000 + 30000 + 20000 = 175000
    expect(result).toBe(175_000);
  });

  it("封顶 300s", () => {
    const result = detectEvolveTimeoutMs({
      contextWindow: 131072,
      maxTokens: 8192,
      promptLength: 50000,
      systemPromptLength: 10000,
      serverRunning: false,
    });
    expect(result).toBe(300_000);
  });

  it("小上下文窗口不产生负向因子", () => {
    const result = detectEvolveTimeoutMs({
      contextWindow: 4096,
      maxTokens: 512,
      promptLength: 100,
      serverRunning: true,
    });
    expect(result).toBe(60_000);
  });
});
