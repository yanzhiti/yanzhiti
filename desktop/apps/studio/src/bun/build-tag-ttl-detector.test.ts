import { describe, expect, it } from "bun:test";
import { detectBuildTagTtlMs } from "./build-tag-ttl-detector";

const MIN = 60 * 1000;

describe("detectBuildTagTtlMs", () => {
  it("无代理无缓存 = 10 分钟", () => {
    expect(detectBuildTagTtlMs({ proxyMode: "none", hasCachedValue: false })).toBe(10 * MIN);
  });

  it("有代理无缓存 = 15 分钟", () => {
    expect(detectBuildTagTtlMs({ proxyMode: "custom", hasCachedValue: false })).toBe(15 * MIN);
  });

  it("有代理有缓存 = 17 分钟", () => {
    expect(detectBuildTagTtlMs({ proxyMode: "system", hasCachedValue: true })).toBe(17 * MIN);
  });

  it("无代理有缓存 = 12 分钟", () => {
    expect(detectBuildTagTtlMs({ proxyMode: "none", hasCachedValue: true })).toBe(12 * MIN);
  });

  it("不低于下限 5 分钟", () => {
    expect(
      detectBuildTagTtlMs({ proxyMode: "none", hasCachedValue: false }),
    ).toBeGreaterThanOrEqual(5 * MIN);
  });

  it("不超过上限 30 分钟", () => {
    expect(detectBuildTagTtlMs({ proxyMode: "custom", hasCachedValue: true })).toBeLessThanOrEqual(
      30 * MIN,
    );
  });

  it("代理模式比直连缓存更久", () => {
    const direct = detectBuildTagTtlMs({ proxyMode: "none", hasCachedValue: false });
    const proxied = detectBuildTagTtlMs({ proxyMode: "custom", hasCachedValue: false });
    expect(proxied).toBeGreaterThan(direct);
  });
});
