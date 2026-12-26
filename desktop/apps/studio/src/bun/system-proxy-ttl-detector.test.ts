import { describe, it, expect } from "bun:test";
import { detectSystemProxyTtl } from "./system-proxy-ttl-detector";

describe("detectSystemProxyTtl", () => {
  it("returns 60s when no proxy (source=none)", () => {
    expect(detectSystemProxyTtl("none", false)).toBe(60_000);
  });

  it("returns 15s when PAC script present", () => {
    expect(detectSystemProxyTtl("env", true)).toBe(15_000);
    expect(detectSystemProxyTtl("os", true)).toBe(15_000);
  });

  it("returns 30s for standard proxy", () => {
    expect(detectSystemProxyTtl("env", false)).toBe(30_000);
    expect(detectSystemProxyTtl("os", false)).toBe(30_000);
  });

  it("none takes priority over pac", () => {
    expect(detectSystemProxyTtl("none", true)).toBe(60_000);
  });
});
