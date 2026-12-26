import { describe, expect, it } from "bun:test";
import { DEFAULT_MEMORY_POOL, getMemoryPool } from "./memory-pool-detector";

describe("memory-pool-detector", () => {
  it("默认场景返回基线值", () => {
    expect(getMemoryPool(10, 3, 100)).toBe(DEFAULT_MEMORY_POOL);
  });

  it("记忆量大时加大池", () => {
    expect(getMemoryPool(10, 3, 600)).toBeGreaterThanOrEqual(60);
    expect(getMemoryPool(10, 3, 1200)).toBeGreaterThanOrEqual(80);
  });

  it("记忆量小时缩小池", () => {
    expect(getMemoryPool(10, 3, 30)).toBeLessThanOrEqual(25);
    expect(getMemoryPool(10, 3, 10)).toBeLessThanOrEqual(15);
  });

  it("查询复杂时加大池", () => {
    expect(getMemoryPool(40, 10, 100)).toBeGreaterThanOrEqual(55);
  });

  it("查询简单时缩小池", () => {
    expect(getMemoryPool(3, 1, 100)).toBeLessThanOrEqual(25);
  });

  it("钳位到 [10, 120]", () => {
    expect(getMemoryPool(0, 0, 0)).toBeGreaterThanOrEqual(10);
    expect(getMemoryPool(1000, 100, 100000)).toBeLessThanOrEqual(120);
  });
});
