import { describe, expect, it } from "bun:test";
import { detectReflectionTtlMs } from "./reflection-ttl-detector";

describe("detectReflectionTtlMs", () => {
  it("简短失败（<100）返回 30 天", () => {
    expect(detectReflectionTtlMs(0)).toBe(30 * 24 * 60 * 60 * 1000);
    expect(detectReflectionTtlMs(50)).toBe(30 * 24 * 60 * 60 * 1000);
    expect(detectReflectionTtlMs(99)).toBe(30 * 24 * 60 * 60 * 1000);
  });

  it("详细失败（≥100）返回 45 天", () => {
    expect(detectReflectionTtlMs(100)).toBe(45 * 24 * 60 * 60 * 1000);
    expect(detectReflectionTtlMs(300)).toBe(45 * 24 * 60 * 60 * 1000);
  });

  it("永不低于 30 天", () => {
    for (const n of [0, 50, 100, 300]) {
      expect(detectReflectionTtlMs(n)).toBeGreaterThanOrEqual(30 * 24 * 60 * 60 * 1000);
    }
  });
});
