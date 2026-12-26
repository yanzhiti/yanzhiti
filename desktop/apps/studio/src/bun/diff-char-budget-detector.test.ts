import { describe, expect, it } from "bun:test";
import { detectDiffCharBudget } from "./diff-char-budget-detector";

describe("detectDiffCharBudget", () => {
  it("少量文件（≤3）返回默认 12_000", () => {
    expect(detectDiffCharBudget(1)).toBe(12_000);
    expect(detectDiffCharBudget(2)).toBe(12_000);
    expect(detectDiffCharBudget(3)).toBe(12_000);
  });

  it("中等文件数（4-10）返回 16_000", () => {
    expect(detectDiffCharBudget(4)).toBe(16_000);
    expect(detectDiffCharBudget(7)).toBe(16_000);
    expect(detectDiffCharBudget(10)).toBe(16_000);
  });

  it("较多文件（11-20）返回 18_000", () => {
    expect(detectDiffCharBudget(11)).toBe(18_000);
    expect(detectDiffCharBudget(15)).toBe(18_000);
    expect(detectDiffCharBudget(20)).toBe(18_000);
  });

  it("大量文件（>20）封顶 20_000", () => {
    expect(detectDiffCharBudget(21)).toBe(20_000);
    expect(detectDiffCharBudget(50)).toBe(20_000);
    expect(detectDiffCharBudget(100)).toBe(20_000);
  });

  it("永不低于默认值 12_000", () => {
    for (const n of [0, 1, 5, 10, 15, 20, 30, 100]) {
      expect(detectDiffCharBudget(n)).toBeGreaterThanOrEqual(12_000);
    }
  });
});
