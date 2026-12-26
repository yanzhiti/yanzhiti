import { describe, it, expect } from "bun:test";
import { detectCommandRiskCacheMax } from "./command-risk-cache-max-detector";

describe("detectCommandRiskCacheMax", () => {
  it("returns 200 for small cache", () => {
    expect(detectCommandRiskCacheMax(0)).toBe(200);
    expect(detectCommandRiskCacheMax(100)).toBe(200);
    expect(detectCommandRiskCacheMax(199)).toBe(200);
  });

  it("returns 400 when cacheSize >= 200", () => {
    expect(detectCommandRiskCacheMax(200)).toBe(400);
    expect(detectCommandRiskCacheMax(300)).toBe(400);
    expect(detectCommandRiskCacheMax(399)).toBe(400);
  });

  it("returns 600 when cacheSize >= 400", () => {
    expect(detectCommandRiskCacheMax(400)).toBe(600);
    expect(detectCommandRiskCacheMax(500)).toBe(600);
    expect(detectCommandRiskCacheMax(599)).toBe(600);
  });

  it("returns 800 hard cap when cacheSize >= 600", () => {
    expect(detectCommandRiskCacheMax(600)).toBe(800);
    expect(detectCommandRiskCacheMax(1000)).toBe(800);
  });

  it("is monotonically non-decreasing", () => {
    let prev = 0;
    for (let i = 0; i <= 800; i++) {
      const v = detectCommandRiskCacheMax(i);
      expect(v).toBeGreaterThanOrEqual(prev);
      prev = v;
    }
  });
});
