import { describe, expect, it } from "bun:test";
import { DEFAULT_PROBE_TTL_MS, getProbeTtlMs } from "./probe-ttl-detector";

describe("probe-ttl-detector", () => {
  it("默认场景返回基线值", () => {
    expect(getProbeTtlMs(1)).toBe(DEFAULT_PROBE_TTL_MS);
  });

  it("缓存多时延长TTL", () => {
    expect(getProbeTtlMs(15)).toBeGreaterThanOrEqual(5 * 60_000);
    expect(getProbeTtlMs(25)).toBeGreaterThanOrEqual(10 * 60_000);
  });

  it("钳位到 [60s, 15min]", () => {
    expect(getProbeTtlMs(0)).toBeGreaterThanOrEqual(60_000);
    expect(getProbeTtlMs(0)).toBeLessThanOrEqual(15 * 60_000);
    expect(getProbeTtlMs(10000)).toBeLessThanOrEqual(15 * 60_000);
  });
});
