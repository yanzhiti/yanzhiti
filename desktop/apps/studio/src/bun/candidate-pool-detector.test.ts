/**
 * 候选池大小自适应单测。
 */
import { describe, expect, test } from "bun:test";

import { DEFAULT_CANDIDATE_POOL, getCandidatePool } from "./candidate-pool-detector";

describe("getCandidatePool：默认值", () => {
  test("中等查询+中等KB返回默认值", () => {
    expect(getCandidatePool(10, 3, 500)).toBe(DEFAULT_CANDIDATE_POOL);
  });
});

describe("getCandidatePool：KB大小适应", () => {
  test("大KB(>1000)加大池", () => {
    expect(getCandidatePool(10, 3, 2000)).toBeGreaterThanOrEqual(80);
  });

  test("小KB(<100)缩小池", () => {
    expect(getCandidatePool(10, 3, 50)).toBeLessThanOrEqual(30);
  });
});

describe("getCandidatePool：查询复杂度适应", () => {
  test("复杂查询(长)加大池", () => {
    expect(getCandidatePool(30, 5, 500)).toBeGreaterThanOrEqual(70);
  });

  test("复杂查询(多词)加大池", () => {
    expect(getCandidatePool(15, 15, 500)).toBeGreaterThanOrEqual(70);
  });

  test("简单查询(短)缩小池", () => {
    expect(getCandidatePool(3, 1, 500)).toBeLessThanOrEqual(30);
  });
});

describe("getCandidatePool：钳位", () => {
  test("始终在 [10, 100] 范围内且为整数", () => {
    for (const ql of [0, 1, 5, 10, 20, 50, 100]) {
      for (const wc of [0, 1, 3, 5, 10, 20]) {
        for (const cc of [0, 1, 50, 100, 500, 1000, 5000]) {
          const p = getCandidatePool(ql, wc, cc);
          expect(p).toBeGreaterThanOrEqual(10);
          expect(p).toBeLessThanOrEqual(100);
          expect(Number.isInteger(p)).toBe(true);
        }
      }
    }
  });
});
