import { describe, test, expect } from "bun:test";
import { predictMemoryAllow } from "./memory-guard-detector";

describe("memory-guard-detector", () => {
  test("小模型+大内存 → 允许", () => {
    expect(predictMemoryAllow(1, 8, 16).allow).toBe(true);
    expect(predictMemoryAllow(2, 10, 16).allow).toBe(true);
    expect(predictMemoryAllow(0.5, 4, 8).allow).toBe(true);
  });

  test("模型=空闲 → 拒绝", () => {
    expect(predictMemoryAllow(8, 8, 16).allow).toBe(false);
  });

  test("大模型+小内存 → 拒绝", () => {
    expect(predictMemoryAllow(15, 8, 16).allow).toBe(false);
    expect(predictMemoryAllow(28, 16, 32).allow).toBe(false);
    expect(predictMemoryAllow(55, 50, 64).allow).toBe(false);
  });

  test("大模型+大系统 → 允许", () => {
    expect(predictMemoryAllow(45, 56, 64).allow).toBe(true);
    expect(predictMemoryAllow(35, 45, 64).allow).toBe(true);
  });

  test("加载后剩余不足 → 拒绝", () => {
    expect(predictMemoryAllow(10, 12, 16).allow).toBe(false);
  });

  test("接近系统极限 → 拒绝", () => {
    expect(predictMemoryAllow(30, 28, 32).allow).toBe(false);
    expect(predictMemoryAllow(25, 30, 32).allow).toBe(false);
  });

  test("大模型+小系统 → 拒绝", () => {
    expect(predictMemoryAllow(12, 14, 16).allow).toBe(false);
    expect(predictMemoryAllow(5, 7, 8).allow).toBe(false);
  });

  test("极小模型+极小空闲 → 拒绝", () => {
    expect(predictMemoryAllow(3, 1, 4).allow).toBe(false);
  });

  test("极小模型+足够空闲 → 允许", () => {
    expect(predictMemoryAllow(0.5, 2, 4).allow).toBe(true);
  });

  test("概率值在 [0, 1] 范围内", () => {
    const cases: [number, number, number][] = [
      [1, 8, 16],
      [50, 4, 8],
      [0.1, 0.1, 4],
      [100, 100, 128],
    ];
    for (const [m, f, t] of cases) {
      const r = predictMemoryAllow(m, f, t);
      expect(r.prob).toBeGreaterThanOrEqual(0);
      expect(r.prob).toBeLessThanOrEqual(1);
    }
  });
});
