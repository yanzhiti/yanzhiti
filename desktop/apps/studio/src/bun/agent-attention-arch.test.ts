/**
 * 稀疏注意力架构识别 + 上下文预算适配测试。
 *
 * 验证两点：
 * 1. classifyAttentionArch 能正确识别已知的稀疏注意力模型
 * 2. effectiveActiveBudget 对稀疏注意力模型不做 16K 收紧
 */
import { describe, expect, it } from "bun:test";
import { classifyAttentionArch } from "../shared/modelscope";
import {
  effectiveActiveBudget,
  setActiveModelArch,
  getActiveModelArch,
  SMALL_WINDOW_ACTIVE_BUDGET,
} from "./agent-context";

describe("classifyAttentionArch", () => {
  it("识别 LongCat 稀疏注意力模型", () => {
    expect(classifyAttentionArch("LongCat-Flash-Lite-Sparse")).toBe("sparse");
    expect(classifyAttentionArch("longcat-flash-lite-sparse-69b-a3b")).toBe("sparse");
    expect(classifyAttentionArch("LongCat-2.0-Flash-Lite")).toBe("sparse");
  });

  it("识别 Qwen QSA 稀疏注意力模型", () => {
    expect(classifyAttentionArch("Qwen3.8-Flash-Next")).toBe("sparse");
    expect(classifyAttentionArch("qwen3.8-flash-next-125b")).toBe("sparse");
  });

  it("识别 DeepSeek NSA/DSA 稀疏注意力模型", () => {
    expect(classifyAttentionArch("DeepSeek-V3.1-NSA")).toBe("sparse");
    expect(classifyAttentionArch("deepseek-v3.2-dsa-exp")).toBe("sparse");
  });

  it("稠密模型返回 dense", () => {
    expect(classifyAttentionArch("Qwen3.5-4B")).toBe("dense");
    expect(classifyAttentionArch("Llama-3.1-8B-Instruct")).toBe("dense");
    expect(classifyAttentionArch("")).toBe("dense");
  });
});

describe("effectiveActiveBudget with sparse attention", () => {
  it("稠密模型在小窗口下被收紧到 16K", () => {
    setActiveModelArch("Qwen3.5-4B");
    expect(getActiveModelArch()).toBe("dense");
    const budget = effectiveActiveBudget(32_768);
    expect(budget).toBeLessThanOrEqual(SMALL_WINDOW_ACTIVE_BUDGET);
  });

  it("稀疏注意力模型在小窗口下不被收紧", () => {
    setActiveModelArch("LongCat-Flash-Lite-Sparse");
    expect(getActiveModelArch()).toBe("sparse");
    const window = 32_768;
    const budget = effectiveActiveBudget(window);
    // 稀疏模型直接用 60% 窗口，不收紧到 16K
    expect(budget).toBe(Math.floor(window * 0.6));
    expect(budget).toBeGreaterThan(SMALL_WINDOW_ACTIVE_BUDGET);
  });

  it("大窗口下两者一致（都走 60%）", () => {
    const largeWindow = 131_072; // 128K
    setActiveModelArch("Qwen3.5-4B");
    const denseBudget = effectiveActiveBudget(largeWindow);
    setActiveModelArch("Qwen3.8-Flash-Next");
    const sparseBudget = effectiveActiveBudget(largeWindow);
    expect(denseBudget).toBe(sparseBudget);
    expect(denseBudget).toBe(Math.floor(largeWindow * 0.6));
  });
});
