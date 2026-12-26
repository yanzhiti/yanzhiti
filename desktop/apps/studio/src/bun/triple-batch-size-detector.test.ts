import { describe, expect, it } from "bun:test";
import { DEFAULT_TRIPLE_BATCH_SIZE, getTripleBatchSize } from "./triple-batch-size-detector";

describe("triple-batch-size-detector", () => {
  it("默认场景返回基线值", () => {
    expect(getTripleBatchSize(10)).toBe(DEFAULT_TRIPLE_BATCH_SIZE);
  });

  it("分块多时加大批量", () => {
    expect(getTripleBatchSize(60)).toBeGreaterThanOrEqual(5);
    expect(getTripleBatchSize(120)).toBeGreaterThanOrEqual(6);
  });

  it("钳位到 [2, 8]", () => {
    expect(getTripleBatchSize(0)).toBeGreaterThanOrEqual(2);
    expect(getTripleBatchSize(0)).toBeLessThanOrEqual(8);
    expect(getTripleBatchSize(10000)).toBeLessThanOrEqual(8);
  });
});
