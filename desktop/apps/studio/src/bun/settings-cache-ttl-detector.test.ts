import { describe, it, expect } from "bun:test";
import { detectSettingsCacheTtl } from "./settings-cache-ttl-detector";

describe("detectSettingsCacheTtl", () => {
  it("returns 2000ms for empty or small cache", () => {
    expect(detectSettingsCacheTtl(0)).toBe(2000);
    expect(detectSettingsCacheTtl(1)).toBe(2000);
    expect(detectSettingsCacheTtl(19)).toBe(2000);
  });

  it("returns 3000ms when cacheSize >= 20", () => {
    expect(detectSettingsCacheTtl(20)).toBe(3000);
    expect(detectSettingsCacheTtl(30)).toBe(3000);
    expect(detectSettingsCacheTtl(39)).toBe(3000);
  });

  it("returns 4000ms when cacheSize >= 40", () => {
    expect(detectSettingsCacheTtl(40)).toBe(4000);
    expect(detectSettingsCacheTtl(50)).toBe(4000);
    expect(detectSettingsCacheTtl(59)).toBe(4000);
  });

  it("returns 5000ms cap when cacheSize >= 60", () => {
    expect(detectSettingsCacheTtl(60)).toBe(5000);
    expect(detectSettingsCacheTtl(100)).toBe(5000);
    expect(detectSettingsCacheTtl(200)).toBe(5000);
  });

  it("is monotonically non-decreasing", () => {
    let prev = 0;
    for (let i = 0; i <= 100; i++) {
      const v = detectSettingsCacheTtl(i);
      expect(v).toBeGreaterThanOrEqual(prev);
      prev = v;
    }
  });
});
