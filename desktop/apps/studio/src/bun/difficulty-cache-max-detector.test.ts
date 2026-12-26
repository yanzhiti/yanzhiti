import { describe, it, expect } from "bun:test";
import { detectDifficultyCacheMax } from "./difficulty-cache-max-detector";

describe("detectDifficultyCacheMax", () => {
  it("returns 128 for small cache", () => {
    expect(detectDifficultyCacheMax(0)).toBe(128);
    expect(detectDifficultyCacheMax(64)).toBe(128);
    expect(detectDifficultyCacheMax(127)).toBe(128);
  });

  it("returns 256 when cacheSize >= 128", () => {
    expect(detectDifficultyCacheMax(128)).toBe(256);
    expect(detectDifficultyCacheMax(200)).toBe(256);
    expect(detectDifficultyCacheMax(255)).toBe(256);
  });

  it("returns 384 when cacheSize >= 256", () => {
    expect(detectDifficultyCacheMax(256)).toBe(384);
    expect(detectDifficultyCacheMax(300)).toBe(384);
    expect(detectDifficultyCacheMax(383)).toBe(384);
  });

  it("returns 512 hard cap when cacheSize >= 384", () => {
    expect(detectDifficultyCacheMax(384)).toBe(512);
    expect(detectDifficultyCacheMax(500)).toBe(512);
    expect(detectDifficultyCacheMax(1000)).toBe(512);
  });

  it("is monotonically non-decreasing", () => {
    let prev = 0;
    for (let i = 0; i <= 600; i++) {
      const v = detectDifficultyCacheMax(i);
      expect(v).toBeGreaterThanOrEqual(prev);
      prev = v;
    }
  });
});
