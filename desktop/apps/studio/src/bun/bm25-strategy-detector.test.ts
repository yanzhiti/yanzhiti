import { describe, test, expect } from "bun:test";
import { predictBm25Strategy } from "./bm25-strategy-detector";

describe("bm25-strategy-detector", () => {
  test("短关键词 → 关键词优先(strategy=1)", () => {
    const cases = ["退款", "bun", "部署", "API", "OCR", "退款政策", "bun build"];
    for (const q of cases) {
      const r = predictBm25Strategy(q);
      expect(r.strategy).toBe(1);
      expect(r.k1).toBe(2.0);
      expect(r.b).toBe(0.5);
      expect(r.headingWeight).toBe(2.0);
    }
  });

  test("中等查询 → 标准(strategy=0)", () => {
    const r = predictBm25Strategy("bun build 和 npm build 区别");
    expect(r.strategy).toBe(0);
    expect(r.k1).toBe(1.5);
    expect(r.b).toBe(0.75);
    expect(r.headingWeight).toBe(1.5);
  });

  test("长查询 → 长文档优先(strategy=2)", () => {
    const cases = [
      "退款政策是什么需要多长时间才能到账有哪些条件限制",
      "OCR 识别准确率太低了有什么方法可以提高比如预处理或者换模型",
      "知识库检索时找不到相关文档怎么调优",
      "性能优化有哪些方法我的接口响应时间太长数据库查询也慢",
    ];
    for (const q of cases) {
      const r = predictBm25Strategy(q);
      expect(r.strategy).toBe(2);
      expect(r.k1).toBe(1.2);
      expect(r.b).toBe(0.9);
      expect(r.headingWeight).toBe(1.0);
    }
  });

  test("长英文查询 → 长文档优先", () => {
    const r = predictBm25Strategy(
      "How to deploy to production environment with all required environment variables configured properly and what are the common pitfalls",
    );
    expect(r.strategy).toBe(2);
  });

  test("短英文问句 → 关键词优先", () => {
    const r = predictBm25Strategy("what is bun");
    expect(r.strategy).toBe(1);
  });

  test("概率值在 [0, 1] 范围内", () => {
    const cases = ["退款", "bun", "退款政策是什么", "这是一个非常长的查询".repeat(5), ""];
    for (const q of cases) {
      const r = predictBm25Strategy(q);
      expect(r.prob).toBeGreaterThanOrEqual(0);
      expect(r.prob).toBeLessThanOrEqual(1);
    }
  });

  test("参数值正确", () => {
    for (const q of ["退款", "bun build 和 npm build 区别", "这是一个非常长的查询".repeat(5)]) {
      const r = predictBm25Strategy(q);
      expect([1.5, 2.0, 1.2]).toContain(r.k1);
      expect([0.75, 0.5, 0.9]).toContain(r.b);
      expect([1.5, 2.0, 1.0]).toContain(r.headingWeight);
    }
  });
});
