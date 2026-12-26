/**
 * 查证项修复：自动续跑路径误调 doomLoop.reset() 导致会话级 streak 被清零。
 *
 * 证据等级：确定性推导（读 agent.ts 接线）+ 构造状态机行为。
 * - 设计意图见 STAGE1-DESIGN.md §3 / agent-doom-loop.ts onTurnBoundary() 注释：
 *   streak 会话级、跨 turn 不归零；turn 边界只走 onTurnBoundary()。
 * - 病根：agent.ts:5093 在 runAgentTurn 开头无条件 reset()，而续跑 maybeContinueGoal
 *   也是通过 runAgentTurn({goalContinuation:true}) 进入 → 每轮续跑把 streak 清零。
 * - 修复：续跑走 onTurnBoundary()（保 streak），只有真·新用户消息才 reset()。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { DoomLoopTracker } from "./agent-doom-loop";

const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf-8");

describe("查证项修复：agent.ts 续跑不再 reset doom 状态", () => {
  test("续跑分支调 onTurnBoundary()，新用户消息分支才 reset()", () => {
    expect(agentSrc).toContain("if (opts.goalContinuation) {\n    session.doomLoop.onTurnBoundary();\n  } else {\n    session.doomLoop.reset();\n  }");
  });

  test("runAgentTurn 开头不再无条件 doomLoop.reset()", () => {
    // reset 必须出现在 else 分支里，而不是裸调在 turn 开头
    expect(agentSrc).not.toContain("};\n  session.doomLoop.reset();\n  session.verifyGate.reset();");
  });
});

describe("查证项修复：状态机行为（onTurnBoundary 保 streak / reset 清零）", () => {
  test("续跑 onTurnBoundary 后 streak 保留，累计到 9 仍 abort", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 100000 });
    for (let i = 0; i < 6; i++) tracker.observe("todo_write", "nts:same", null, false);
    expect(tracker.currentStreak()).toBe(6);
    tracker.onTurnBoundary(); // 模拟自动续跑
    expect(tracker.currentStreak()).toBe(6); // 关键：不被清零
    let aborted = false;
    for (let i = 0; i < 3; i++) {
      tracker.observe("todo_write", "nts:same", null, false);
      if (tracker.check()?.stage === "abort") aborted = true;
    }
    expect(aborted).toBe(true); // 跨续跑累计到 9，闸门仍生效
  });

  test("新用户消息 reset 后 streak 清零（手动继续语义不变）", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 100000 });
    for (let i = 0; i < 8; i++) tracker.observe("todo_write", "nts:same", null, false);
    expect(tracker.currentStreak()).toBe(8);
    tracker.reset(); // 新用户消息
    expect(tracker.currentStreak()).toBe(0);
  });
});
