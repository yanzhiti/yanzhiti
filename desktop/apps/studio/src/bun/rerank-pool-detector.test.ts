/**
 * 重排池大小自适应单测。
 */
import { describe, expect, test } from "bun:test";

import { DEFAULT_RERANK_POOL, getRerankPool } from "./rerank-pool-detector";

describe("getRerankPool：默认值", () => {
  test("中等查询+中等KB返回默认值", () => {
    expect(getRerankPool(10, 3, 500)).toBe(DEFAULT_RERANK_POOL);
  });
});

describe("getRerankPool：KB大小适应", () => {
  test("大KB(>1000)加大重排池", () => {
    expect(getRerankPool(10, 3, 2000)).toBeGreaterThanOrEqual(40);
  });

  test("小KB(<100)缩小重排池", () => {
    expect(getRerankPool(10, 3, 50)).toBeLessThanOrEqual(12);
  });
});

describe("getRerankPool：查询复杂度适应", () => {
  test("复杂查询(长)加大重排池", () => {
    expect(getRerankPool(30, 5, 500)).toBeGreaterThanOrEqual(36);
  });

  test("复杂查询(多词)加大重排池", () => {
    expect(getRerankPool(15, 15, 500)).toBeGreaterThanOrEqual(36);
  });

  test("简单查询(短)缩小重排池", () => {
    expect(getRerankPool(3, 1, 500)).toBeLessThanOrEqual(12);
  });
});

describe("getRerankPool：钳位", () => {
  test("始终在 [6, 60] 范围内且为整数", () => {
    for (const ql of [0, 1, 5, 10, 20, 50, 100]) {
      for (const wc of [0, 1, 3, 5, 10, 20]) {
        for (const cc of [0, 1, 50, 100, 500, 1000, 5000]) {
          const p = getRerankPool(ql, wc, cc);
          expect(p).toBeGreaterThanOrEqual(6);
          expect(p).toBeLessThanOrEqual(60);
          expect(Number.isInteger(p)).toBe(true);
        }
      }
    }
  });
});
