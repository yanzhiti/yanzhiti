import { describe, expect, it } from "bun:test";
import { DEFAULT_EMBED_BATCH_LIMIT, getEmbedBatchLimit } from "./embed-batch-limit-detector";

describe("embed-batch-limit-detector", () => {
  it("默认场景返回基线值", () => {
    expect(getEmbedBatchLimit(100)).toBe(DEFAULT_EMBED_BATCH_LIMIT);
  });

  it("记忆多时加大批量", () => {
    expect(getEmbedBatchLimit(600)).toBeGreaterThanOrEqual(300);
    expect(getEmbedBatchLimit(1200)).toBeGreaterThanOrEqual(400);
  });

  it("钳位到 [50, 500]", () => {
    expect(getEmbedBatchLimit(0)).toBeGreaterThanOrEqual(50);
    expect(getEmbedBatchLimit(0)).toBeLessThanOrEqual(500);
    expect(getEmbedBatchLimit(100000)).toBeLessThanOrEqual(500);
  });
});
