import { describe, it, expect } from "bun:test";
import { detectReleaseCacheTtl } from "./release-cache-ttl-detector";

describe("detectReleaseCacheTtl", () => {
  it("returns 5min when error", () => {
    expect(detectReleaseCacheTtl(true, true)).toBe(5 * 60 * 1000);
    expect(detectReleaseCacheTtl(true, false)).toBe(5 * 60 * 1000);
  });

  it("returns 5min when update available", () => {
    expect(detectReleaseCacheTtl(false, false)).toBe(5 * 60 * 1000);
  });

  it("returns 15min when up to date", () => {
    expect(detectReleaseCacheTtl(false, true)).toBe(15 * 60 * 1000);
  });
});
