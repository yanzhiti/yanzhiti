import { describe, expect, it } from "bun:test";
import { detectInstinctBudget } from "./instinct-budget-detector";

describe("detectInstinctBudget", () => {
  it("中等负载（20条）= 默认 8/600", () => {
    const r = detectInstinctBudget({ activeMemoryCount: 20 });
    expect(r.maxItems).toBe(8);
    expect(r.budgetChars).toBe(600);
  });

  it("重负载（60条）压缩到 5/400", () => {
    const r = detectInstinctBudget({ activeMemoryCount: 60 });
    expect(r.maxItems).toBe(5);
    expect(r.budgetChars).toBe(400);
  });

  it("轻负载（5条）放大到 12/900", () => {
    const r = detectInstinctBudget({ activeMemoryCount: 5 });
    expect(r.maxItems).toBe(12);
    expect(r.budgetChars).toBe(900);
  });

  it("空记忆库也放大到 12/900", () => {
    const r = detectInstinctBudget({ activeMemoryCount: 0 });
    expect(r.maxItems).toBe(12);
    expect(r.budgetChars).toBe(900);
  });

  it("中高负载（30条）= 7/500", () => {
    const r = detectInstinctBudget({ activeMemoryCount: 30 });
    expect(r.maxItems).toBe(7);
    expect(r.budgetChars).toBe(500);
  });

  it("maxItems 不低于 3", () => {
    const r = detectInstinctBudget({ activeMemoryCount: 1000 });
    expect(r.maxItems).toBeGreaterThanOrEqual(3);
  });

  it("budgetChars 不低于 200", () => {
    const r = detectInstinctBudget({ activeMemoryCount: 1000 });
    expect(r.budgetChars).toBeGreaterThanOrEqual(200);
  });

  it("记忆越多本能预算越紧", () => {
    const light = detectInstinctBudget({ activeMemoryCount: 5 });
    const heavy = detectInstinctBudget({ activeMemoryCount: 100 });
    expect(heavy.maxItems).toBeLessThan(light.maxItems);
    expect(heavy.budgetChars).toBeLessThan(light.budgetChars);
  });
});
