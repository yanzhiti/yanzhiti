import { describe, test, expect } from "bun:test";
import { predictCompactionStrategy } from "./compaction-strategy-detector";

describe("compaction-strategy-detector", () => {
  test("小上下文+少消息 → 温和(0)", () => {
    const r = predictCompactionStrategy(0, 1000, 8192, 5, 1.0, false, 0.1, 0.12);
    expect(r.strategy).toBe(0);
    expect(r.pressureDecay).toBe(0.85);
  });

  test("大窗口+低压力 → 温和(0)", () => {
    const r = predictCompactionStrategy(0, 50000, 131072, 20, 1.0, false, 0.1, 0.38);
    expect(r.strategy).toBe(0);
  });

  test("超窗2次 → 激进(2)", () => {
    const r = predictCompactionStrategy(2, 12000, 8192, 40, 1.8, true, 0.6, 1.46);
    expect(r.strategy).toBe(2);
    expect(r.pressureDecay).toBe(0.5);
  });

  test("超窗5次 → 紧急(3)", () => {
    const r = predictCompactionStrategy(5, 20000, 8192, 60, 2.5, true, 0.8, 2.44);
    expect(r.strategy).toBe(3);
    expect(r.pressureDecay).toBe(0.3);
    expect(r.keepRecentRatio).toBe(0.1);
  });

  test("中等窗口+超窗3次 → 激进(2)", () => {
    const r = predictCompactionStrategy(3, 50000, 32768, 60, 2.0, true, 0.6, 1.53);
    expect(r.strategy).toBe(2);
  });

  test("中等窗口+超窗5次 → 紧急(3)", () => {
    const r = predictCompactionStrategy(5, 60000, 32768, 80, 2.5, true, 0.7, 1.83);
    expect(r.strategy).toBe(3);
  });

  test("大窗口+超窗3次 → 激进(2)", () => {
    const r = predictCompactionStrategy(3, 150000, 131072, 70, 2.0, true, 0.5, 1.14);
    expect(r.strategy).toBe(2);
  });

  test("大窗口+超窗5次 → 紧急(3)", () => {
    const r = predictCompactionStrategy(5, 200000, 131072, 100, 2.5, true, 0.7, 1.53);
    expect(r.strategy).toBe(3);
  });

  test("概率值在 [0, 1] 范围内", () => {
    const cases: [number, number, number, number, number, boolean, number, number][] = [
      [0, 1000, 8192, 5, 1.0, false, 0.1, 0.12],
      [5, 20000, 8192, 60, 2.5, true, 0.8, 2.44],
      [0, 200000, 262144, 30, 1.0, false, 0.1, 0.76],
    ];
    for (const [o, e, cw, m, s, hs, td, bp] of cases) {
      const r = predictCompactionStrategy(o, e, cw, m, s, hs, td, bp);
      expect(r.prob).toBeGreaterThanOrEqual(0);
      expect(r.prob).toBeLessThanOrEqual(1);
    }
  });

  test("参数值正确", () => {
    const r = predictCompactionStrategy(0, 1000, 8192, 5, 1.0, false, 0.1, 0.12);
    expect([0.85, 0.7, 0.5, 0.3]).toContain(r.pressureDecay);
    expect([0.35, 0.25, 0.15, 0.1]).toContain(r.keepRecentRatio);
    expect([0.7, 0.6, 0.4, 0.25]).toContain(r.budgetRatio);
    expect([0.25, 0.2, 0.15, 0.1]).toContain(r.summaryRatio);
  });
});
