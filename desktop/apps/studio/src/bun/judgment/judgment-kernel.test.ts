import { describe, test, expect, afterAll } from "bun:test";
import { noul, choice, score } from "./judgment-kernel";
import { db } from "../db";
import { judgmentLedger } from "../db/schema";
import { eq } from "drizzle-orm";

const TEST_POINT_NOUL = "test-noul-b4t4";
const TEST_POINT_CHOICE = "test-choice-b4t5";
const TEST_POINT_SCORE = "test-score-b4t5";
const TEST_POINTS = [TEST_POINT_NOUL, TEST_POINT_CHOICE, TEST_POINT_SCORE];

afterAll(() => {
  for (const p of TEST_POINTS) {
    db.delete(judgmentLedger).where(eq(judgmentLedger.point, p)).run();
  }
});

describe("B4-T4 judgment-kernel noul", () => {
  test("noul 返回正确结构", async () => {
    const result = await noul({
      question: "用户是否明确要求删除文件",
      point: TEST_POINT_NOUL,
    });

    expect(result).toHaveProperty("probability");
    expect(result).toHaveProperty("confidence");
    expect(result).toHaveProperty("judgeVersion");
    expect(result).toHaveProperty("latencyMs");
    expect(result).toHaveProperty("fallback");
    expect(result).toHaveProperty("backend");
    expect(result.probability).toBeGreaterThanOrEqual(0);
    expect(result.probability).toBeLessThanOrEqual(1);
  });

  test("模型不可用时 fallback 到确定性规则", async () => {
    const result = await noul({
      question: "用户是否明确要求删除文件",
      point: TEST_POINT_NOUL,
    });

    expect(result.fallback).toBe(true);
    expect(result.backend).toBe("rule_fallback");
    expect(result.probability).toBe(0.9);
  });

  test("SHADOW 模式只记不拦", async () => {
    const result = await noul({
      question: "用户是否明确要求删除文件",
      point: TEST_POINT_NOUL,
      policy: "SHADOW",
    });

    expect(result.fallback).toBe(true);

    const rows = db
      .select()
      .from(judgmentLedger)
      .where(eq(judgmentLedger.point, TEST_POINT_NOUL))
      .all();
    const last = rows[rows.length - 1]!;
    expect(last.policy).toBe("pass");
  });

  test("不同问题 fallback 不同概率", async () => {
    const del = await noul({ question: "删除数据库", point: TEST_POINT_NOUL });
    const test = await noul({ question: "运行测试", point: TEST_POINT_NOUL });
    const merge = await noul({ question: "合并到主分支", point: TEST_POINT_NOUL });

    expect(del.probability).toBeGreaterThan(test.probability);
    expect(merge.probability).toBeGreaterThan(test.probability);
  });
});

describe("B4-T5 judgment-kernel choice + score", () => {
  test("choice 返回多选项概率分布和为 1", async () => {
    const result = await choice({
      question: "下一步操作",
      options: ["继续搜", "换工具", "生成回答"],
      point: TEST_POINT_CHOICE,
    });

    expect(result.distribution.length).toBe(3);
    const sum = result.distribution.reduce((s, d) => s + d.probability, 0);
    expect(Math.abs(sum - 1)).toBeLessThan(0.001);
  });

  test("score 返回有序评分", async () => {
    const result = await score({
      question: "回答质量评分",
      scale: 10,
      point: TEST_POINT_SCORE,
    });

    expect(result.score).toBeGreaterThanOrEqual(0);
    expect(result.score).toBeLessThanOrEqual(10);
    expect(result.scale).toBe(10);
  });

  test("校准 + fallback 一致", async () => {
    const noulResult = await noul({ question: "测试", point: TEST_POINT_NOUL });
    const choiceResult = await choice({
      question: "测试",
      options: ["a", "b"],
      point: TEST_POINT_CHOICE,
    });
    const scoreResult = await score({ question: "测试", point: TEST_POINT_SCORE });

    expect(noulResult.fallback).toBe(true);
    expect(choiceResult.fallback).toBe(true);
    expect(scoreResult.fallback).toBe(true);
    expect(noulResult.judgeVersion).toBe(choiceResult.judgeVersion);
    expect(choiceResult.judgeVersion).toBe(scoreResult.judgeVersion);
  });
});
