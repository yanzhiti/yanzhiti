import { describe, expect, test, afterEach } from "bun:test";
import { like } from "drizzle-orm";

import { db } from "./db";
import { agentTrajectories, agentMinedSkills, experiencePool } from "./db/schema";
import { updateSettings } from "./db/settings";
import { normalizeIntent } from "./agent-skill-mining";
import {
  parsePlanSteps,
  planOverlapScore,
  compareVerdict,
  selectReplayTasks,
  buildInjectedContext,
  runReplayCompare,
  replayCompareEnabled,
  DEFAULT_MAX_TASKS,
} from "./agent-replay-compare";

/**
 * 任务重放对比（Harness² Probe 的轻量替代）。
 *
 * 纯函数部分（解析 / 判分 / verdict）精确断言；数据相关部分（选任务 /
 * 注入上下文）用 fbtest-rp 前缀隔离，断言按 intent 精确定位，不依赖
 * 表中其他数据；runReplayCompare 只测降级路径（测试环境无本地模型）。
 */
describe("agent-replay-compare", () => {
  afterEach(() => {
    db.delete(agentTrajectories).where(like(agentTrajectories.intent, "fbtest-rp%")).run();
    db.delete(agentMinedSkills).where(like(agentMinedSkills.intent, "fbtest-rp%")).run();
    db.delete(experiencePool).where(like(experiencePool.pattern, "fbtest-rp%")).run();
    updateSettings({ AGENT_EVOLVE_REPLAY_ENABLED: "0" });
  });

  describe("parsePlanSteps（规划解析）", () => {
    test("剥掉破折号/序号标记，逐行取步骤", () => {
      expect(parsePlanSteps("- read_file\n- grep\n2. edit_file")).toEqual([
        "read_file",
        "grep",
        "edit_file",
      ]);
    });

    test("跳过以冒号结尾的标题/引导行", () => {
      expect(parsePlanSteps("步骤规划：\n- read_file\n\n- edit_file")).toEqual([
        "read_file",
        "edit_file",
      ]);
    });

    test("空文本返回空数组", () => {
      expect(parsePlanSteps("")).toEqual([]);
    });

    test("最多解析 12 步（防模型跑飞）", () => {
      const text = Array.from({ length: 20 }, (_, i) => `- step_${i}`).join("\n");
      expect(parsePlanSteps(text).length).toBe(12);
    });
  });

  describe("planOverlapScore（规则判分）", () => {
    test("完全重合 = 1", () => {
      expect(planOverlapScore(["read_file"], ["read_file"])).toBe(1);
    });

    test("步骤名归一化后可比（空格/下划线/大小写）", () => {
      expect(planOverlapScore(["Read File"], ["read_file"])).toBe(1);
    });

    test("部分重合：Jaccard × 步骤数偏差惩罚", () => {
      // plan 2 步 / ref 1 步：交集 1、并集 2 → jaccard 0.5；偏差 1 步 → 惩罚 10%
      const score = planOverlapScore(["read_file", "run_bash"], ["read_file"]);
      expect(score).toBeCloseTo(0.45, 5);
    });

    test("无交集得 0 分", () => {
      expect(planOverlapScore(["x", "y", "z"], ["a", "b"])).toBe(0);
    });

    test("空输入得 0 分（不抛）", () => {
      expect(planOverlapScore([], ["a"])).toBe(0);
      expect(planOverlapScore(["a"], [])).toBe(0);
    });
  });

  describe("compareVerdict（±5% 阈值）", () => {
    test("处理组高 5% 及以上 → improvement", () => {
      expect(compareVerdict(0.75, 0.7)).toBe("improvement");
    });

    test("处理组低 5% 及以上 → degradation", () => {
      expect(compareVerdict(0.65, 0.7)).toBe("degradation");
    });

    test("差值在阈值内 → neutral", () => {
      expect(compareVerdict(0.72, 0.7)).toBe("neutral");
    });
  });

  describe("selectReplayTasks（选代表性任务）", () => {
    test("成功轨迹按意图去重、过滤过短步骤、要求 intentText 非空", () => {
      const now = Date.now();
      const insert = (intent: string, steps: string[], intentText: string | null, ok = 1) =>
        db
          .insert(agentTrajectories)
          .values({
            intent,
            intentText,
            steps: JSON.stringify(steps),
            ok,
            createdAt: now,
          })
          .run();

      insert("fbtest-rp-a", ["read_file", "grep", "edit_file"], "fbtest-rp 任务A");
      insert("fbtest-rp-a", ["read_file", "run_bash"], "fbtest-rp 任务A重复"); // 同意图 → 去重
      insert("fbtest-rp-b", ["read_file"], "fbtest-rp 任务B过短"); // 1 步 → 过滤
      insert("fbtest-rp-c", ["read_file", "grep"], null); // intentText 空 → 过滤
      insert("fbtest-rp-d", ["read_file", "run_bash"], "fbtest-rp 任务D", 0); // 失败 → 过滤

      const tasks = selectReplayTasks(DEFAULT_MAX_TASKS);
      const picked = tasks.filter((t) => t.intent.startsWith("fbtest-rp"));
      expect(picked.length).toBe(1);
      expect(picked[0]!.intent).toBe("fbtest-rp-a");
      expect(picked[0]!.referenceSteps).toEqual(["read_file", "grep", "edit_file"]);
      expect(picked[0]!.intentText).toBe("fbtest-rp 任务A");
    });
  });

  describe("buildInjectedContext（处理组注入）", () => {
    test("注入已采纳技能步骤/反模式与经验池条目，且带防注入标注", () => {
      const intentText = "fbtest-rp 整理图片并重命名";
      const pattern = normalizeIntent(intentText);
      const now = Date.now();

      db.insert(agentMinedSkills)
        .values({
          skillId: `skill_${pattern}`.toLowerCase(),
          intent: pattern,
          steps: JSON.stringify(["list_dir", "rename_file"]),
          antiPatterns: JSON.stringify(["避免覆盖原图"]),
          support: 2,
          confidence: 0.9,
          adopted: 1,
        })
        .run();
      db.insert(experiencePool)
        .values({
          pattern,
          strategy: "先备份再改名",
          successCount: 2,
          createdAt: now,
          expiresAt: now + 86_400_000,
        })
        .run();

      const ctx = buildInjectedContext(pattern, intentText);
      expect(ctx).toContain("历史经验数据");
      expect(ctx).toContain("list_dir → rename_file");
      expect(ctx).toContain("避免覆盖原图");
      expect(ctx).toContain("先备份再改名");
    });

    test("无技能无经验时返回空串（两组配置等价）", () => {
      expect(buildInjectedContext("fbtest-rp-empty", "fbtest-rp 无数据任务")).toBe("");
    });
  });

  describe("runReplayCompare（降级路径）", () => {
    test("开关关闭时返回 null", async () => {
      updateSettings({ AGENT_EVOLVE_REPLAY_ENABLED: "0" });
      expect(await runReplayCompare({ round: 1 })).toBeNull();
    });

    test("开关开启但本地模型不可用时返回 null（不抛）", async () => {
      updateSettings({ AGENT_EVOLVE_REPLAY_ENABLED: "1" });
      // 插一条合格轨迹，让"无任务"降级先不触发，走到模型不可用分支
      const now = Date.now();
      db.insert(agentTrajectories)
        .values({
          intent: "fbtest-rp-e",
          intentText: "fbtest-rp 模型降级任务",
          steps: JSON.stringify(["read_file", "edit_file"]),
          ok: 1,
          createdAt: now,
        })
        .run();
      // 测试环境无本地推理服务：completeWithLocalModel → ok:false → 整轮中止
      expect(await runReplayCompare({ round: 1 })).toBeNull();
    });
  });

  describe("replayCompareEnabled（开关）", () => {
    test("跟随 AGENT_EVOLVE_REPLAY_ENABLED 设置", () => {
      updateSettings({ AGENT_EVOLVE_REPLAY_ENABLED: "1" });
      expect(replayCompareEnabled()).toBe(true);
      updateSettings({ AGENT_EVOLVE_REPLAY_ENABLED: "0" });
      expect(replayCompareEnabled()).toBe(false);
    });
  });
});
