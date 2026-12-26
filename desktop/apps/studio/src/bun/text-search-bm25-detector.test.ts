import { describe, expect, test } from "bun:test";

import { getTextSearchBm25Params } from "./text-search-bm25-detector";

describe("getTextSearchBm25Params", () => {
  test("默认（中等查询+中等索引）→ 基线值", () => {
    const p = getTextSearchBm25Params(10, 3, 200);
    expect(p.k1).toBe(1.5);
    expect(p.b).toBe(0.75);
    expect(p.tagWeight).toBe(2);
  });

  test("短查询 → 关键词优先", () => {
    const p = getTextSearchBm25Params(3, 1, 200);
    expect(p.k1).toBe(2.0);
    expect(p.b).toBe(0.5);
    expect(p.tagWeight).toBe(2.5);
  });

  test("长查询 → 长文档优先", () => {
    const p = getTextSearchBm25Params(30, 15, 200);
    expect(p.k1).toBe(1.2);
    expect(p.b).toBe(0.9);
    expect(p.tagWeight).toBe(1.5);
  });

  test("索引小 → 低 k1", () => {
    const p = getTextSearchBm25Params(10, 3, 20);
    expect(p.k1).toBe(1.0);
  });

  test("索引大 → 高标签权重", () => {
    const p = getTextSearchBm25Params(10, 3, 2000);
    expect(p.tagWeight).toBe(2.5);
  });

  test("短查询+小索引 → k1 被小索引拉低", () => {
    const p = getTextSearchBm25Params(3, 1, 20);
    expect(p.k1).toBe(1.0);
    expect(p.b).toBe(0.5);
    expect(p.tagWeight).toBe(2.5);
  });

  test("长查询+大索引 → 低 k1 + 高标签权重", () => {
    const p = getTextSearchBm25Params(30, 15, 2000);
    expect(p.k1).toBe(1.2);
    expect(p.b).toBe(0.9);
    expect(p.tagWeight).toBe(2.5);
  });
});
