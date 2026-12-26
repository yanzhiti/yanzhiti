/**
 * 技能提炼单测：意图归一化、步骤去噪、反模式提炼。
 *
 * 纯函数部分不碰数据库（与 agent-compaction / agent-history 的测试同一约定）；
 * 涉及库的用例在 `beforeEach` 里清表，避免相互污染。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import { db } from "./db";
import { agentMinedSkills, agentTrajectories } from "./db/schema";
import {
  CONFIDENCE_CAP,
  MIN_CONFIDENCE,
  MIN_SUPPORT,
  adoptSkill,
  backfillAntiPatterns,
  distillSteps,
  extractAntiPatterns,
  listMinedSkills,
  miningSummary,
  normalizeIntent,
  recordTrajectory,
} from "./agent-skill-mining";

beforeEach(() => {
  db.delete(agentTrajectories).run();
  db.delete(agentMinedSkills).run();
});

describe("normalizeIntent：意图归一化", () => {
  test("同类措辞映射到同一个标签（否则永远攒不够支撑条数）", () => {
    expect(normalizeIntent("帮我搜索一下这个函数")).toBe("search");
    expect(normalizeIntent("查一下这个函数在哪")).toBe("search");
    expect(normalizeIntent("grep 一下日志")).toBe("search");
  });

  test("不同意图映射到不同标签", () => {
    expect(normalizeIntent("总结一下这篇文档")).toBe("summarize");
    expect(normalizeIntent("排查一下为什么启动失败")).toBe("diagnose");
    expect(normalizeIntent("把这段翻译成英文")).toBe("translate");
    expect(normalizeIntent("重构这个模块")).toBe("modify");
  });

  test("具体意图不会被泛化的 search 吃掉（中文没有词边界）", () => {
    // "排查一下" 里含 "查一下"：顺序反了就会被判成 search。
    expect(normalizeIntent("排查一下")).toBe("diagnose");
    expect(normalizeIntent("查一下")).toBe("search");
  });

  test("没命中也要稳定：同一句话每次得到同一个标签", () => {
    const a = normalizeIntent("一些完全没见过的话");
    const b = normalizeIntent("一些完全没见过的话");
    expect(a).toBe(b);
    expect(a.startsWith("intent_")).toBe(true);
  });
});

describe("distillSteps：步骤去噪", () => {
  test("只保留在 >=60% 轨迹里出现的步骤", () => {
    const traces = [
      ["读文件", "改代码", "跑测试"],
      ["读文件", "改代码", "跑测试"],
      ["读文件", "改代码", "跑测试"],
      ["读文件", "改代码"],
    ];
    // "跑测试" 只出现在 3/4 = 75% ≥ 60%，保留；这里四个步骤都达标。
    const { steps, confidence } = distillSteps(traces);
    expect(steps).toContain("读文件");
    expect(confidence).toBeGreaterThan(0);
  });

  test("偶发的步骤被当噪声剔除（只出现 1/3 < 60%）", () => {
    const traces = [
      ["读文件", "改代码"],
      ["读文件", "改代码"],
      ["读文件", "改代码", "临时起意写了个脚本"],
    ];
    const { steps } = distillSteps(traces);
    expect(steps).toContain("读文件");
    expect(steps).not.toContain("临时起意写了个脚本");
  });

  test("同一条轨迹里重复的步骤只算一次（长轨迹不能压过所有其他轨迹）", () => {
    const traces = [["A", "A", "A", "A"], ["A"]];
    const { steps, confidence } = distillSteps(traces);
    expect(steps).toEqual(["A"]);
    // "A" 出现在 2/2 条轨迹里 → 置信度满格（受封顶约束）。
    expect(confidence).toBe(CONFIDENCE_CAP);
  });

  test("没有有效轨迹时不产出步骤", () => {
    expect(distillSteps([]).steps).toEqual([]);
    expect(distillSteps([[], []]).confidence).toBe(0);
  });
});

describe("extractAntiPatterns：从失败提炼避坑提示", () => {
  test("有报错就记成因，并把最后一步概括成「避免首先执行」", () => {
    const patterns = extractAntiPatterns({
      steps: ["读文件", "删库"],
      error: "EACCES: permission denied\n第二行",
    });
    expect(patterns.some((item) => item.includes("EACCES"))).toBe(true);
    expect(patterns.some((item) => item.includes("避免首先执行：删库"))).toBe(true);
  });

  test("报错只取首行（长堆栈不必整段搬进技能）", () => {
    const patterns = extractAntiPatterns({ error: "第一行\n第二行\n第三行" });
    expect(patterns).toHaveLength(1);
    expect(patterns[0]).toContain("第一行");
    expect(patterns[0]).not.toContain("第二行");
  });

  test("没有信息就不编造", () => {
    expect(extractAntiPatterns({})).toEqual([]);
  });
});

describe("recordTrajectory / tryDistill：攒够支撑才产出技能", () => {
  test("支撑不足（<MIN_SUPPORT）不产出技能", () => {
    for (let i = 0; i < MIN_SUPPORT - 1; i += 1) {
      recordTrajectory({ intentText: "帮我搜索这个函数", steps: ["grep", "读文件"], ok: true });
    }
    expect(listMinedSkills()).toHaveLength(0);
  });

  test("攒够支撑且步骤一致 → 产出一条候选技能", () => {
    for (let i = 0; i < MIN_SUPPORT; i += 1) {
      recordTrajectory({ intentText: "帮我搜索这个函数", steps: ["grep", "读文件"], ok: true });
    }
    const skills = listMinedSkills();
    expect(skills).toHaveLength(1);
    expect(skills[0]!.skillId).toBe("skill_search");
    expect(skills[0]!.support).toBeGreaterThanOrEqual(MIN_SUPPORT);
    expect(skills[0]!.confidence).toBeGreaterThanOrEqual(MIN_CONFIDENCE);
    expect(skills[0]!.adopted).toBe(false);
  });

  test("失败轨迹不产出技能，但会沉淀成反模式", () => {
    for (let i = 0; i < MIN_SUPPORT; i += 1) {
      recordTrajectory({ intentText: "帮我搜索这个函数", steps: ["grep", "读文件"], ok: true });
    }
    recordTrajectory({
      intentText: "帮我搜索这个函数",
      steps: ["删库"],
      ok: false,
      error: "EACCES: permission denied",
    });
    const skills = listMinedSkills();
    expect(skills).toHaveLength(1);
    expect(skills[0]!.antiPatterns.length).toBeGreaterThan(0);
  });

  test("技能不存在时回填反模式是无操作（没有技能可避坑）", () => {
    expect(backfillAntiPatterns("search", ["失败成因：x"])).toBe(false);
  });
});

describe("adoptSkill：采纳是显式动作", () => {
  test("不存在的技能采纳失败", () => {
    expect(adoptSkill("skill_nope").ok).toBe(false);
  });

  test("置信度低于门槛不让采纳（宁可不生效，也不把噪声写进技能库）", () => {
    db.insert(agentMinedSkills)
      .values({
        skillId: "skill_weak",
        intent: "weak",
        steps: JSON.stringify(["a"]),
        confidence: 0.1,
        support: 3,
      })
      .run();
    const result = adoptSkill("skill_weak");
    expect(result.ok).toBe(false);
    expect(result.reason).toContain("置信度");
  });

  test("达标技能采纳后标记为已生效，重复采纳被拒", () => {
    // 用真实提炼流程攒出一条达标技能，再采纳。
    for (let i = 0; i < MIN_SUPPORT; i += 1) {
      recordTrajectory({
        intentText: "总结一下这篇文档",
        steps: ["读文件", "分段", "归纳"],
        ok: true,
      });
    }
    const skills = listMinedSkills();
    expect(skills).toHaveLength(1);
    const id = skills[0]!.skillId;
    expect(adoptSkill(id).ok).toBe(true);
    expect(listMinedSkills().find((item) => item.skillId === id)?.adopted).toBe(true);
    expect(adoptSkill(id).ok).toBe(false);
  });
});

describe("miningSummary：现状统计", () => {
  test("空库时全 0，有轨迹后能数出来", () => {
    expect(miningSummary()).toEqual({ skills: 0, open: 0, traces: 0 });
    recordTrajectory({ intentText: "跑一下测试", steps: ["跑测试"], ok: true });
    expect(miningSummary().traces).toBe(1);
  });
});
