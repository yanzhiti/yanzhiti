import { describe, expect, it } from "bun:test";
import { DEFAULT_MIN_PRUNE_TOKENS, getMinPruneTokens } from "./min-prune-tokens-detector";

describe("min-prune-tokens-detector", () => {
  it("默认值与原常量一致（向后兼容）", () => {
    expect(DEFAULT_MIN_PRUNE_TOKENS).toBe(200);
  });

  it("中等消息 + 中等替换 + 中等 token → 默认值", () => {
    const r = getMinPruneTokens(20, 2, 4000);
    expect(r).toBe(DEFAULT_MIN_PRUNE_TOKENS);
  });

  it("消息很多（>50）→ 门槛高", () => {
    const r = getMinPruneTokens(60, 2, 4000);
    expect(r).toBe(300);
  });

  it("消息很少（<10）→ 门槛低", () => {
    const r = getMinPruneTokens(5, 2, 4000);
    expect(r).toBe(100);
  });

  it("可替换条数多（>5）→ 门槛低", () => {
    const r = getMinPruneTokens(20, 8, 4000);
    expect(r).toBe(150);
  });

  it("总 token 多（>8000）→ 门槛高", () => {
    const r = getMinPruneTokens(20, 2, 10000);
    expect(r).toBe(300);
  });

  it("消息多 + token 多 → 门槛高（叠加）", () => {
    const r = getMinPruneTokens(60, 2, 10000);
    expect(r).toBe(300);
  });

  it("消息少 + 替换多 → 门槛低（取最小）", () => {
    const r = getMinPruneTokens(5, 8, 4000);
    expect(r).toBe(100);
  });

  it("所有值在钳位区间内", () => {
    const cases: [number, number, number][] = [
      [0, 0, 0],
      [1, 1, 100],
      [10, 5, 1000],
      [100, 20, 50000],
    ];
    for (const [m, r, t] of cases) {
      const v = getMinPruneTokens(m, r, t);
      expect(v).toBeGreaterThanOrEqual(50);
      expect(v).toBeLessThanOrEqual(500);
      expect(Number.isInteger(v)).toBe(true);
    }
  });
});
