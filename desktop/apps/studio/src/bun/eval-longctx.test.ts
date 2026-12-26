/**
 * 长文多针检索（needle-in-a-haystack）扩展测试。
 *
 * 验证：
 * 1. 不同上下文规模（32K / 128K / 512K / 2M）下题目合成正确
 * 2. 针深度分档统计正确
 * 3. loadEvalSuite 支持 ctxScale 参数
 */
import { describe, expect, test } from "bun:test";
import { loadEvalSuite, LONGCTX_SCALES } from "./eval";

// 直接 import 内部函数（测试时需要）
// 如果 synthesizeLongContext 不是 export 的，我们通过 loadEvalSuite 间接测试

describe("longctx needle-in-a-haystack scales", () => {
  test("LONGCTX_SCALES 包含四个档位", () => {
    expect(LONGCTX_SCALES).toEqual([32_768, 131_072, 524_288, 2_097_152]);
  });

  test("默认 32K 规模下题目数 ≤ 30，每题有答案", () => {
    const { items, datasetTotal } = loadEvalSuite("longctx", 10);
    expect(items.length).toBeLessThanOrEqual(10);
    expect(datasetTotal).toBe(30);
    for (const item of items) {
      expect(item.answer).toBeTruthy();
      expect(item.answer.length).toBe(8); // 8 位十六进制魔数
    }
  });

  test("128K 规模下题目更长（针分布更稀疏）", () => {
    const small = loadEvalSuite("longctx", 5, 32_768);
    const large = loadEvalSuite("longctx", 5, 131_072);
    // 更大上下文 = 更长的问题文本
    const smallLen = small.items[0]?.question.length ?? 0;
    const largeLen = large.items[0]?.question.length ?? 0;
    expect(largeLen).toBeGreaterThan(smallLen);
  });

  test("针深度分档正确（≤30% / 31-60% / ≥61%）", () => {
    const { items } = loadEvalSuite("longctx", 10);
    const buckets = new Set(items.map((i) => i.subject));
    expect(buckets.size).toBeGreaterThan(0);
    for (const bucket of buckets) {
      expect(["≤30%", "31–60%", "≥61%"]).toContain(bucket);
    }
  });
});
