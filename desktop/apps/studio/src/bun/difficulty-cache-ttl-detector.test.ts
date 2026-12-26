import { describe, it, expect } from "bun:test";
import { detectDifficultyCacheTtl } from "./difficulty-cache-ttl-detector";

describe("detectDifficultyCacheTtl", () => {
  it("returns 60s for small cache", () => {
    expect(detectDifficultyCacheTtl(0)).toBe(60_000);
    expect(detectDifficultyCacheTtl(19)).toBe(60_000);
  });

  it("returns 80s for cacheSize >= 20", () => {
    expect(detectDifficultyCacheTtl(20)).toBe(80_000);
    expect(detectDifficultyCacheTtl(49)).toBe(80_000);
  });

  it("returns 100s for cacheSize >= 50", () => {
    expect(detectDifficultyCacheTtl(50)).toBe(100_000);
    expect(detectDifficultyCacheTtl(99)).toBe(100_000);
  });

  it("returns 120s cap for cacheSize >= 100", () => {
    expect(detectDifficultyCacheTtl(100)).toBe(120_000);
    expect(detectDifficultyCacheTtl(500)).toBe(120_000);
  });

  it("never goes below default 60s", () => {
    for (let i = 0; i <= 200; i++) {
      expect(detectDifficultyCacheTtl(i)).toBeGreaterThanOrEqual(60_000);
    }
  });
});
