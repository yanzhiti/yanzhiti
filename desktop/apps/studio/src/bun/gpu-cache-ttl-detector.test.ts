import { describe, expect, it } from "bun:test";
import { getGpuCacheTtl } from "./gpu-cache-ttl-detector";

describe("gpu-cache-ttl-detector", () => {
  it("无数据(null)→2s默认", () => {
    expect(getGpuCacheTtl(null)).toBe(2000);
  });

  it("高利用率(>80%)→1s", () => {
    expect(getGpuCacheTtl(81)).toBe(1000);
    expect(getGpuCacheTtl(95)).toBe(1000);
    expect(getGpuCacheTtl(100)).toBe(1000);
  });

  it("中利用率(20-80%)→2s默认", () => {
    expect(getGpuCacheTtl(20)).toBe(2000);
    expect(getGpuCacheTtl(50)).toBe(2000);
    expect(getGpuCacheTtl(80)).toBe(2000);
  });

  it("低利用率(<20%)→5s", () => {
    expect(getGpuCacheTtl(0)).toBe(5000);
    expect(getGpuCacheTtl(10)).toBe(5000);
    expect(getGpuCacheTtl(19)).toBe(5000);
  });
});
