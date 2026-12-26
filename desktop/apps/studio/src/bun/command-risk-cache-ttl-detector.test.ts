import { describe, expect, it } from "bun:test";
import { DEFAULT_CACHE_TTL_MS, getCacheTtlMs } from "./command-risk-cache-ttl-detector";

describe("command-risk-cache-ttl-detector", () => {
  it("默认值与原常量一致（向后兼容）", () => {
    expect(DEFAULT_CACHE_TTL_MS).toBe(60_000);
  });

  it("中等缓存 → 默认 TTL", () => {
    expect(getCacheTtlMs(50)).toBe(DEFAULT_CACHE_TTL_MS);
  });

  it("缓存条目多（>100）→ 长 TTL", () => {
    expect(getCacheTtlMs(150)).toBe(120_000);
  });

  it("缓存条目少（<10）→ 短 TTL", () => {
    expect(getCacheTtlMs(5)).toBe(30_000);
  });

  it("所有值在钳位区间内", () => {
    for (const s of [0, 1, 10, 50, 100, 200, 500]) {
      const v = getCacheTtlMs(s);
      expect(v).toBeGreaterThanOrEqual(10_000);
      expect(v).toBeLessThanOrEqual(300_000);
    }
  });
});
