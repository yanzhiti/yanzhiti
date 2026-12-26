import { describe, expect, it } from "bun:test";
import { DEFAULT_KB_MAX_CONCURRENCY, getKbMaxConcurrency } from "./kb-concurrency-detector";

describe("kb-concurrency-detector", () => {
  it("默认场景返回基线值", () => {
    expect(getKbMaxConcurrency(2, 1)).toBe(DEFAULT_KB_MAX_CONCURRENCY);
  });

  it("CPU核多时提高并发", () => {
    expect(getKbMaxConcurrency(6, 1)).toBeGreaterThanOrEqual(3);
    expect(getKbMaxConcurrency(12, 1)).toBeGreaterThanOrEqual(4);
  });

  it("队列长且CPU多时提高并发", () => {
    expect(getKbMaxConcurrency(4, 15)).toBeGreaterThanOrEqual(3);
    expect(getKbMaxConcurrency(6, 25)).toBeGreaterThanOrEqual(4);
  });

  it("单核时不提高", () => {
    expect(getKbMaxConcurrency(1, 100)).toBe(DEFAULT_KB_MAX_CONCURRENCY);
  });

  it("钳位到 [1, 6]", () => {
    expect(getKbMaxConcurrency(0, 0)).toBeGreaterThanOrEqual(1);
    expect(getKbMaxConcurrency(0, 0)).toBeLessThanOrEqual(6);
    expect(getKbMaxConcurrency(100, 1000)).toBeLessThanOrEqual(6);
  });
});
