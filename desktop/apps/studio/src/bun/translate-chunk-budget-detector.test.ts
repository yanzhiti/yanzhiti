import { describe, expect, it } from "bun:test";
import { DEFAULT_CHUNK_TOKEN_BUDGET, getChunkTokenBudget } from "./translate-chunk-budget-detector";

describe("translate-chunk-budget-detector", () => {
  it("本地模型返回基线值", () => {
    expect(getChunkTokenBudget("model", "local", 1000)).toBe(DEFAULT_CHUNK_TOKEN_BUDGET);
  });

  it("Google引擎返回基线值", () => {
    expect(getChunkTokenBudget("google", "remote", 1000)).toBe(DEFAULT_CHUNK_TOKEN_BUDGET);
  });

  it("云端模型提高预算", () => {
    expect(getChunkTokenBudget("model", "remote", 1000)).toBeGreaterThanOrEqual(3000);
  });

  it("长文本+云端模型进一步提高", () => {
    expect(getChunkTokenBudget("model", "remote", 60000)).toBeGreaterThanOrEqual(3500);
  });

  it("钳位到 [800, 4000]", () => {
    expect(getChunkTokenBudget("model", "local", 0)).toBeGreaterThanOrEqual(800);
    expect(getChunkTokenBudget("model", "remote", 1000000)).toBeLessThanOrEqual(4000);
  });
});
