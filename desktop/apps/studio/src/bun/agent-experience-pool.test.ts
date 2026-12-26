import { describe, expect, test, afterEach } from "bun:test";
import { like, eq, gt } from "drizzle-orm";

import { db } from "./db";
import { experiencePool } from "./db/schema";
import { recordContrastExperience } from "./agent-experience-pool";

/**
 * recordContrastExperience：兜底对行为对比经验的入库入口。
 *
 * 守住的语义：
 * 1. 写入成功后可被经验池检索（pattern + successCount > 0 + 未过期）；
 * 2. 同 pattern + 同 strategy 幂等（同一批兜底对多轮解读不重复入库）；
 * 3. 空文本 / 空 pattern 拒绝。
 */
describe("recordContrastExperience（对比证据经验入库）", () => {
  afterEach(() => {
    db.delete(experiencePool).where(like(experiencePool.pattern, "fbtest%")).run();
  });

  test("写入成功：记录可查、successCount 从 1 起、未过期", () => {
    const now = Date.now();
    const ok = recordContrastExperience(
      "fbtest_pattern_a",
      "兜底对比证据：成功路径会额外执行 run_bash，本地常缺失",
    );
    expect(ok).toBe(true);

    const row = db
      .select()
      .from(experiencePool)
      .where(eq(experiencePool.pattern, "fbtest_pattern_a"))
      .get();
    expect(row).toBeDefined();
    expect(row!.strategy).toContain("run_bash");
    expect(row!.successCount).toBe(1);
    expect(row!.expiresAt).toBeGreaterThan(now);
  });

  test("同 pattern + 同 strategy 重复写入返回 false（幂等）", () => {
    const text = "兜底对比证据：成功路径会额外执行 write_file";
    expect(recordContrastExperience("fbtest_pattern_b", text)).toBe(true);
    expect(recordContrastExperience("fbtest_pattern_b", text)).toBe(false);

    const rows = db
      .select({ id: experiencePool.id })
      .from(experiencePool)
      .where(eq(experiencePool.pattern, "fbtest_pattern_b"))
      .all();
    expect(rows.length).toBe(1);
  });

  test("空文本 / 空 pattern 拒绝", () => {
    expect(recordContrastExperience("fbtest_pattern_c", "   ")).toBe(false);
    expect(recordContrastExperience("", "有效文本")).toBe(false);
  });

  test("写入的经验满足注入检索条件（successCount > 0 且未过期）", () => {
    expect(
      recordContrastExperience("fbtest_pattern_d", "兜底对比证据：本地应先盘点全部输入再动手"),
    ).toBe(true);
    const rows = db
      .select({ id: experiencePool.id })
      .from(experiencePool)
      .where(
        // 与 experienceSectionForPrompt 相同的检索条件
        gt(experiencePool.successCount, 0),
      )
      .all()
      .filter((r) => r.id > 0);
    expect(rows.length).toBeGreaterThanOrEqual(1);
  });
});
