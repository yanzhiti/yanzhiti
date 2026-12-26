import { describe, it, expect } from "bun:test";
import { detectGatewayCacheTtl } from "./gateway-cache-ttl-detector";

describe("detectGatewayCacheTtl", () => {
  it("returns 15s for small cache", () => {
    expect(detectGatewayCacheTtl(0)).toBe(15_000);
    expect(detectGatewayCacheTtl(4)).toBe(15_000);
  });

  it("returns 20s for cacheSize >= 5", () => {
    expect(detectGatewayCacheTtl(5)).toBe(20_000);
    expect(detectGatewayCacheTtl(14)).toBe(20_000);
  });

  it("returns 25s for cacheSize >= 15", () => {
    expect(detectGatewayCacheTtl(15)).toBe(25_000);
    expect(detectGatewayCacheTtl(29)).toBe(25_000);
  });

  it("returns 30s cap for cacheSize >= 30", () => {
    expect(detectGatewayCacheTtl(30)).toBe(30_000);
    expect(detectGatewayCacheTtl(100)).toBe(30_000);
  });

  it("never goes below default 15s", () => {
    for (let i = 0; i <= 100; i++) {
      expect(detectGatewayCacheTtl(i)).toBeGreaterThanOrEqual(15_000);
    }
  });
});
