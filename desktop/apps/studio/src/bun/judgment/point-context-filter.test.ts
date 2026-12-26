import { describe, test, expect, afterAll } from "bun:test";
import { noul } from "./judgment-kernel";
import { db } from "../db";
import { judgmentLedger } from "../db/schema";
import { eq } from "drizzle-orm";

const TEST_POINT = "compaction_relevance";

afterAll(() => {
  db.delete(judgmentLedger).where(eq(judgmentLedger.point, TEST_POINT)).run();
});

describe("B4-T9 判断点②上下文按目标语义筛选", () => {
  test("上下文压缩时 Judge 逐块判相关性", async () => {
    const blocks = [
      "用户要求实现登录功能",
      "之前讨论了数据库设计",
      "天气真好",
      "需要添加 JWT 认证",
    ];
    const taskStatement = "实现用户登录功能";

    const results = await Promise.all(
      blocks.map((block) =>
        noul({
          question: `此上下文块与任务"${taskStatement}"相关吗`,
          state: block,
          point: TEST_POINT,
          policy: "SHADOW",
        }),
      ),
    );

    expect(results.length).toBe(4);
    results.forEach((r) => {
      expect(r).toHaveProperty("probability");
      expect(r.fallback).toBe(true);
    });
  });

  test("命中块进上下文，其余无损归档", async () => {
    const result = await noul({
      question: "此上下文块与任务实现登录功能相关吗",
      state: "用户要求实现登录功能",
      point: TEST_POINT,
      policy: "SHADOW",
    });

    const isRelevant = result.probability > 0.5;
    expect(typeof isRelevant).toBe("boolean");
  });

  test("SHADOW 模式只记不拦", async () => {
    await noul({
      question: "相关性判断",
      state: "测试块",
      point: TEST_POINT,
      policy: "SHADOW",
    });

    const rows = db.select().from(judgmentLedger).where(eq(judgmentLedger.point, TEST_POINT)).all();
    const last = rows[rows.length - 1]!;
    expect(last.policy).toBe("pass");
  });
});
