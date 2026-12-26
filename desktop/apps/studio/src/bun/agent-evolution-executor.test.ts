import { describe, expect, test, afterEach } from "bun:test";
import { like, eq } from "drizzle-orm";

import { db } from "./db";
import { agentMinedSkills, agentTrajectories, experiencePool } from "./db/schema";
import { executeStrategies } from "./agent-evolution-executor";
import { KEY_LAST_CONTRAST_CONSUMED } from "./agent-evolution-strategy";
import { getPersistentState, setPersistentState } from "./agent-persistent-state";

/**
 * behavior_contrast 策略执行全链路：兜底对 → 双方向候选编辑。
 *
 * 守住的语义（对齐 Harness² Propose 的证据消费）：
 * 1. 通用缺陷方向——仅出现在失败路径的步骤 → 反模式回填同意图技能；
 * 2. 领域知识方向——云端成功路径独有的额外步骤 → 经验池策略条目；
 * 3. 消费水位推进——同一批对只解读一次，重复执行返回"无新增"；
 * 4. 幂等——水位重置后重复解读，写入端去重（反模式 merge / 经验查重）不重复入库。
 */
describe("executeStrategies > behavior_contrast", () => {
  const INTENT = "fbtest意图";
  const SKILL_ID = `skill_${INTENT}`.toLowerCase();

  afterEach(() => {
    db.delete(agentTrajectories).where(like(agentTrajectories.fallbackPairId, "fbtest_%")).run();
    db.delete(agentMinedSkills).where(like(agentMinedSkills.skillId, "skill_fbtest%")).run();
    db.delete(experiencePool).where(like(experiencePool.pattern, "fbtest%")).run();
    setPersistentState(KEY_LAST_CONTRAST_CONSUMED, 0);
  });

  function setupContrastFixtures(): void {
    // 技能载体：backfillAntiPatterns 只回填已存在的技能
    db.insert(agentMinedSkills)
      .values({
        skillId: SKILL_ID,
        intent: INTENT,
        steps: JSON.stringify(["read_file"]),
        antiPatterns: "[]",
        support: 2,
        confidence: 0.9,
        adopted: 1,
      })
      .run();

    // 两对兜底对：edit_file 仅出现在失败路径；run_bash 仅出现在成功路径
    const now = Date.now();
    db.insert(agentTrajectories)
      .values({
        intent: INTENT,
        steps: JSON.stringify(["read_file", "edit_file"]),
        ok: 0,
        error: "edit_file 调用失败: 参数缺失",
        fallbackPairId: `fbtest_ex_a_${now}`,
        fallbackRole: "local_fail",
        createdAt: now,
      })
      .run();
    db.insert(agentTrajectories)
      .values({
        intent: INTENT,
        steps: JSON.stringify(["read_file", "run_bash", "write_file"]),
        ok: 1,
        fallbackPairId: `fbtest_ex_a_${now}`,
        fallbackRole: "cloud_success",
        createdAt: now,
      })
      .run();
    db.insert(agentTrajectories)
      .values({
        intent: INTENT,
        steps: JSON.stringify(["read_file", "edit_file"]),
        ok: 0,
        error: "edit_file 调用失败: 参数缺失",
        fallbackPairId: `fbtest_ex_b_${now}`,
        fallbackRole: "local_fail",
        createdAt: now + 1,
      })
      .run();
    db.insert(agentTrajectories)
      .values({
        intent: INTENT,
        steps: JSON.stringify(["read_file", "run_bash"]),
        ok: 1,
        fallbackPairId: `fbtest_ex_b_${now}`,
        fallbackRole: "cloud_success",
        createdAt: now + 1,
      })
      .run();
  }

  function contrastStrategy() {
    return {
      id: `strat_test_contrast_${Date.now()}`,
      type: "behavior_contrast" as const,
      trigger: "fallback_accumulation" as const,
      triggerReason: "测试：新增兜底对",
      targetDimension: "toolSuccess",
      action: "双方向候选编辑（测试）",
      expectedOutput: "反模式回填 + 经验池条目",
      priority: 1,
      createdAt: Date.now(),
    };
  }

  test("双方向候选：反模式回填技能 + 经验入池 + 水位推进", () => {
    setupContrastFixtures();
    setPersistentState(KEY_LAST_CONTRAST_CONSUMED, 0);

    const results = executeStrategies([contrastStrategy()]);
    expect(results.length).toBe(1);
    expect(results[0]!.executed).toBe(true);
    expect(results[0]!.result).toContain("双方向候选完成");

    // ① 通用缺陷方向：反模式回填进技能
    const skill = db
      .select({ antiPatterns: agentMinedSkills.antiPatterns })
      .from(agentMinedSkills)
      .where(eq(agentMinedSkills.skillId, SKILL_ID))
      .get();
    expect(skill).toBeDefined();
    const anti = JSON.parse(skill!.antiPatterns ?? "[]") as string[];
    expect(anti.length).toBeGreaterThan(0);
    expect(anti.some((t) => t.includes("edit_file") && t.includes("仅出现在失败路径"))).toBe(true);

    // ② 领域知识方向：云端额外步骤进入经验池
    const exp = db
      .select({ strategy: experiencePool.strategy })
      .from(experiencePool)
      .where(eq(experiencePool.pattern, INTENT))
      .all();
    expect(exp.length).toBe(1);
    expect(exp[0]!.strategy).toContain("run_bash");

    // 水位推进：消费后无"新增"对
    const consumedAt = getPersistentState(KEY_LAST_CONTRAST_CONSUMED, 0);
    expect(consumedAt).toBeGreaterThan(0);
  });

  test("消费水位推进后重复执行：无新增可解读", () => {
    setupContrastFixtures();
    setPersistentState(KEY_LAST_CONTRAST_CONSUMED, 0);

    const first = executeStrategies([contrastStrategy()]);
    expect(first[0]!.executed).toBe(true);

    // 同一批对已消费，水位之上无新增 → 不产出也不误报
    const second = executeStrategies([contrastStrategy()]);
    expect(second[0]!.executed).toBe(false);
    expect(second[0]!.result).toContain("无新增兜底对");
  });

  test("水位重置后重复解读：幂等，不重复入库", () => {
    setupContrastFixtures();
    setPersistentState(KEY_LAST_CONTRAST_CONSUMED, 0);

    const first = executeStrategies([contrastStrategy()]);
    expect(first[0]!.executed).toBe(true);

    // 模拟"策略生成了但水位没消费就再跑一轮"：重置水位重新解读同一批对
    setPersistentState(KEY_LAST_CONTRAST_CONSUMED, 0);
    const second = executeStrategies([contrastStrategy()]);

    // 反模式 merge 去重（文本相同不再追加）；经验池 pattern+strategy 查重跳过
    const skill = db
      .select({ antiPatterns: agentMinedSkills.antiPatterns })
      .from(agentMinedSkills)
      .where(eq(agentMinedSkills.skillId, SKILL_ID))
      .get();
    const anti = JSON.parse(skill!.antiPatterns ?? "[]") as string[];
    const missedEntries = anti.filter((t) => t.includes("仅出现在失败路径"));
    expect(missedEntries.length).toBe(1);

    const exp = db
      .select({ id: experiencePool.id })
      .from(experiencePool)
      .where(eq(experiencePool.pattern, INTENT))
      .all();
    expect(exp.length).toBe(1);

    // 第二轮因全部去重而零产出
    expect(second[0]!.executed).toBe(false);
  });

  test("技能载体不存在时：经验方向照常入库，反模式跳过", () => {
    const now = Date.now();
    db.insert(agentTrajectories)
      .values({
        intent: INTENT,
        steps: JSON.stringify(["read_file"]),
        ok: 0,
        error: "read_file 调用失败",
        fallbackPairId: `fbtest_noskill_${now}`,
        fallbackRole: "local_fail",
        createdAt: now,
      })
      .run();
    db.insert(agentTrajectories)
      .values({
        intent: INTENT,
        steps: JSON.stringify(["read_file", "run_bash"]),
        ok: 1,
        fallbackPairId: `fbtest_noskill_${now}`,
        fallbackRole: "cloud_success",
        createdAt: now + 1,
      })
      .run();
    setPersistentState(KEY_LAST_CONTRAST_CONSUMED, 0);

    // 不插 agentMinedSkills —— 无技能可避坑
    const results = executeStrategies([contrastStrategy()]);
    expect(results[0]!.executed).toBe(true);
    expect(results[0]!.result).toContain("经验");

    const exp = db
      .select({ id: experiencePool.id })
      .from(experiencePool)
      .where(eq(experiencePool.pattern, INTENT))
      .all();
    expect(exp.length).toBe(1);
  });
});
