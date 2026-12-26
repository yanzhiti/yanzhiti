/**
 * 2c-①：软目标词表补充（梳理 / 分析 / 理解 / 调研等）的三类验收测试。
 *
 * 证据等级：纯构造（人为构造 todo 目标文本，非 app.log 重建）——但目标文本取自真实事故
 * 原始目标「梳理核心模块与数据流」（conv9_real_sequence.json，直接取证）与用户实测软目标
 * 逐字原文（dev db agent_events conv10 id=11871，loopKey todo_write:contents:115afc7b，
 * 直接取证；canonicalContent 复现 hash=115afc7b 与该事件一致）。验收的是词表匹配行为，
 * 与调用序列无关，构造数据足以覆盖。
 */
import { describe, expect, test } from "bun:test";
import { DoomLoopTracker, buildHandoffCard, loopCorrectionPrompt } from "./agent-doom-loop";
import { PENDING_DOOM_LOOP_WARN_THRESHOLD } from "./agent-scaffold-params";

function todosArg(contents: string[], status = "in_progress") {
  return {
    todos: contents.map((content) => ({ content, status, priority: "medium" })),
  };
}

/** 让给定目标反复 in_progress 直到 streak 命中 warn，返回 signal.softGoal。 */
function detectedSoftGoal(goal: string): string | null | undefined {
  const tracker = new DoomLoopTracker({ maxSteps: 100000 });
  for (let i = 0; i < PENDING_DOOM_LOOP_WARN_THRESHOLD; i++) {
    tracker.recordCall("todo_write", todosArg([goal]), false);
  }
  return tracker.check()?.softGoal;
}

describe("2c-① 软目标识别：事故目标 + 用户实测目标判为软目标", () => {
  test("事故原始目标「梳理核心模块与数据流」→ 命中软目标（补「梳理」前识别不到）", () => {
    expect(detectedSoftGoal("梳理核心模块与数据流")).toBe("梳理核心模块与数据流");
  });

  // 直接取证：dev db agent_events conv10 id=11871，loopKey todo_write:contents:115afc7b
  // （canonicalContent 复现 hash=115afc7b 与该事件一致；实测当时 softGoal=null，
  // 尾巴修复前代码未收「梳理」，正是 2c-① 要补的洞。）
  test("用户实测目标逐字原文「梳理 apps/studio 源码分层（bun/shared/mainview/cli）」→ 命中软目标", () => {
    const realGoal = "梳理 apps/studio 源码分层（bun/shared/mainview/cli）";
    // 契约：detectedSoftGoal 返回 softGoalInWindow 的 e.content（完整目标，经 canonicalContent
    // 归一化去标点/小写），不是「匹配到的片段」。故与事故 goal 一样用整句 toBe 统一断言强度；
    // 断言对象为归一化文本，不改函数返回值。
    // 期望值为归一化文本：canonicalContent 去标点（/ （））并小写 —— apps/studio→appsstudio、（）→空。
    expect(detectedSoftGoal(realGoal)).toBe("梳理 appsstudio 源码分层bunsharedmainviewcli");
  });

  test("用户点名的新动词逐个命中：梳理/分析/理解/厘清/搞清楚/弄明白（调研已在旧表）", () => {
    for (const goal of [
      "分析系统瓶颈",
      "理解 RPC 契约",
      "厘清数据流",
      "搞清楚启动流程",
      "弄明白配置机制",
      "调研向量库方案",
    ]) {
      // loopIdentityOf 的 canonicalContent 会小写化英文，故 softGoal 返回值可能是小写；
      // 中文动词部分不受影响，用它判断命中即可。
      const hit = detectedSoftGoal(goal);
      expect(hit, `目标「${goal}」应判软目标`).toBeTruthy();
      expect(hit!.toLowerCase()).toBe(goal.toLowerCase());
    }
  });
});

describe("2c-① 硬目标不误判（≥5 个）", () => {
  test("含明确完成判据的硬目标不进软目标词表", () => {
    const hardGoals = [
      "修复登录接口的 500 错误",
      "实现 WebView2 白屏自愈模块",
      "给 agent-tool-budget 补六条测试",
      "重构 db/settings.ts 的 DEFAULTS",
      "把默认工具上限改成 200",
      "将 llama-server 端口统一到 18080",
    ];
    expect(hardGoals.length).toBeGreaterThanOrEqual(5);
    for (const goal of hardGoals) {
      expect(detectedSoftGoal(goal), `硬目标「${goal}」不应被误判`).toBeFalsy();
    }
  });
});

describe("2c-① 交接卡建议文案联动", () => {
  test("软目标命中 → doomLoopBreakPrompt 首推 ask_user 问判据；交接卡 blocker 点名目标", () => {
    const goal = "梳理核心模块与数据流";
    const signal = {
      type: "repeated_no_progress" as const,
      reason: "连续成功 5 次无进展",
      action: "warn" as const,
      stage: "warn" as const,
      streak: 5,
      signature: "todo_write:{...}",
      softGoal: goal,
    };
    const prompt = loopCorrectionPrompt(signal);
    expect(prompt).toContain(goal);
    expect(prompt).toContain("ask_user");
    expect(prompt).not.toContain("标记完成");

    const card = buildHandoffCard({ ...signal, action: "stop", stage: "abort", streak: 9 });
    expect(card.blocker).toContain(goal);
    expect(card.blocker).toContain("没有明确完成标准");
    expect(card.suggestion).toContain("拆成带明确完成判据");
  });
});
