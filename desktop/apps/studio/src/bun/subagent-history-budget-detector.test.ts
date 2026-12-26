import { describe, expect, it } from "bun:test";
import { detectSubagentHistoryBudget } from "./subagent-history-budget-detector";

describe("detectSubagentHistoryBudget", () => {
  it("少量事件（≤3）返回 5 条 × 800 字符", () => {
    expect(detectSubagentHistoryBudget(0)).toEqual({ maxItems: 5, maxCharsPerItem: 800 });
    expect(detectSubagentHistoryBudget(1)).toEqual({ maxItems: 5, maxCharsPerItem: 800 });
    expect(detectSubagentHistoryBudget(3)).toEqual({ maxItems: 5, maxCharsPerItem: 800 });
  });

  it("默认区间（4-10）返回 5 条 × 500 字符", () => {
    expect(detectSubagentHistoryBudget(4)).toEqual({ maxItems: 5, maxCharsPerItem: 500 });
    expect(detectSubagentHistoryBudget(7)).toEqual({ maxItems: 5, maxCharsPerItem: 500 });
    expect(detectSubagentHistoryBudget(10)).toEqual({ maxItems: 5, maxCharsPerItem: 500 });
  });

  it("较多事件（11-20）返回 8 条 × 400 字符", () => {
    expect(detectSubagentHistoryBudget(11)).toEqual({ maxItems: 8, maxCharsPerItem: 400 });
    expect(detectSubagentHistoryBudget(15)).toEqual({ maxItems: 8, maxCharsPerItem: 400 });
    expect(detectSubagentHistoryBudget(20)).toEqual({ maxItems: 8, maxCharsPerItem: 400 });
  });

  it("大量事件（>20）返回 10 条 × 300 字符", () => {
    expect(detectSubagentHistoryBudget(21)).toEqual({ maxItems: 10, maxCharsPerItem: 300 });
    expect(detectSubagentHistoryBudget(50)).toEqual({ maxItems: 10, maxCharsPerItem: 300 });
  });

  it("总预算在各区间合理", () => {
    const few = detectSubagentHistoryBudget(2);
    expect(few.maxItems * few.maxCharsPerItem).toBe(4000);

    const medium = detectSubagentHistoryBudget(7);
    expect(medium.maxItems * medium.maxCharsPerItem).toBe(2500);

    const many = detectSubagentHistoryBudget(30);
    expect(many.maxItems * many.maxCharsPerItem).toBe(3000);
  });
});
