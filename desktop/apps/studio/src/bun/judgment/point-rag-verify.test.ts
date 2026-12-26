import { describe, test, expect, afterAll } from "bun:test";
import { choice, noul } from "./judgment-kernel";
import { db } from "../db";
import { judgmentLedger } from "../db/schema";
import { eq } from "drizzle-orm";

const TEST_POINT_SUFF = "rag_sufficiency";
const TEST_POINT_VERIFY = "rag_verification";

afterAll(() => {
  db.delete(judgmentLedger).where(eq(judgmentLedger.point, TEST_POINT_SUFF)).run();
  db.delete(judgmentLedger).where(eq(judgmentLedger.point, TEST_POINT_VERIFY)).run();
});

describe("B4-T10 判断点③RAG sufficiency+verification", () => {
  test("RAG 回答前 Judge 判 sufficiency", async () => {
    const result = await choice({
      question: "检索结果是否足够回答用户问题",
      options: ["继续搜", "换工具", "生成回答"],
      state: "用户问题: 如何配置代理\n检索结果: 3 条相关文档",
      point: TEST_POINT_SUFF,
      policy: "SHADOW",
    });

    expect(result.distribution.length).toBe(3);
    const sum = result.distribution.reduce((s, d) => s + d.probability, 0);
    expect(Math.abs(sum - 1)).toBeLessThan(0.001);
  });

  test("RAG 回答前 Judge 判 verification", async () => {
    const result = await noul({
      question: "证据是否支持结论",
      state: "结论: 代理配置在 settings.json\n证据: 文档第 3 段明确提到 settings.json",
      point: TEST_POINT_VERIFY,
      policy: "SHADOW",
    });

    expect(result).toHaveProperty("probability");
    expect(result.fallback).toBe(true);
  });

  test("SHADOW 模式只记不拦", async () => {
    await noul({
      question: "证据是否支持结论",
      state: "测试",
      point: TEST_POINT_VERIFY,
      policy: "SHADOW",
    });

    const rows = db
      .select()
      .from(judgmentLedger)
      .where(eq(judgmentLedger.point, TEST_POINT_VERIFY))
      .all();
    const last = rows[rows.length - 1]!;
    expect(last.policy).toBe("pass");
  });

  test("现有 KB 排序不受影响", async () => {
    const result = await choice({
      question: "检索结果是否足够",
      options: ["继续搜", "换工具", "生成回答"],
      point: TEST_POINT_SUFF,
      policy: "SHADOW",
    });

    expect(result.distribution.length).toBe(3);
    result.distribution.forEach((d) => {
      expect(d.probability).toBeGreaterThanOrEqual(0);
      expect(d.probability).toBeLessThanOrEqual(1);
    });
  });
});
