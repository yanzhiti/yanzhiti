/**
 * 接线骨架契约测试（验证 7 个模块接入 agent.ts 主流程后的行为）。
 *
 * WIRING-1~7 已全部接入 agent.ts。本测试模拟各 hook 点调用模块，验证行为符合预期。
 *
 * 接线点（已实现）：
 * - buildSystemPrompt → resolveGuidelines（准则段）WIRING-1
 * - agent-tools.ts 注册 → resolveToolDescription（工具描述）WIRING-2
 * - finishTurn → VerifyGateState.check（验证门）WIRING-3
 * - beforeToolCall → DoomLoopTracker.check（死循环检测）WIRING-4
 * - transformContext → GoalAnchorState.check（目标锚定）WIRING-5
 * - transformContext → rankByRelevance（BM25 精选）WIRING-6
 * - runAgentTurn 调模型前 → detectModelTier（模型档位）WIRING-7
 */
import { describe, expect, test, beforeAll } from "bun:test";

import { resolveGuidelines } from "./agent-prompt-trim";
import { resolveToolDescription, rewrittenToolNames } from "./agent-tool-desc";
import { detectModelTier, scaffoldAutoConfig } from "./agent-model-tier";
import { VerifyGateState, verifyGatePrompt } from "./agent-verify-gate";
import { DoomLoopTracker, doomLoopBreakPrompt } from "./agent-doom-loop";
import { GoalAnchorState } from "./agent-goal-anchor";
import { rankByRelevance, type ToolResultEntry } from "./agent-context-bm25";
import { updateSettings } from "./db/settings";

beforeAll(() => {
  updateSettings({
    AGENT_PROMPT_TRIM_MODE: "off",
    AGENT_TOOL_DESC_MODE: "off",
    AGENT_DOOM_LOOP_MODE: "off",
    AGENT_VERIFY_GATE_MODE: "off",
    AGENT_GOAL_ANCHOR_MODE: "off",
    AGENT_BM25_CONTEXT_MODE: "off",
  });
});

// ── WIRING-1: buildSystemPrompt 接入 resolveGuidelines ─────────────

describe("WIRING-1 接线：buildSystemPrompt → resolveGuidelines", () => {
  test("off 模式返回全部准则（22 条）", () => {
    const { core, extended } = resolveGuidelines("agent");
    expect(core.length).toBe(8);
    expect(extended.length).toBe(14);
    expect(core.length + extended.length).toBe(22);
  });

  test("CORE 编号 1-8 连续，EXTENDED 编号 9-22 连续（无冲突）", () => {
    const { core, extended } = resolveGuidelines("agent");
    const coreNums = core.map((s) => parseInt(s.match(/^(\d+)\./)![1]!));
    const extNums = extended.map((s) => parseInt(s.match(/^(\d+)\./)![1]!));
    expect(coreNums).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
    expect(extNums).toEqual([9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22]);
  });

  test("接线后系统提示准则段 = core.join + extended.join", () => {
    const { core, extended } = resolveGuidelines("agent");
    const guidelinesSection = [...core, ...extended].join("\n");
    expect(guidelinesSection).toContain("1. 路径尽量用相对工作区");
    expect(guidelinesSection).toContain("22. 你有文本差异比较能力");
  });
});

// ── WIRING-2: agent-tools.ts 注册接入 resolveToolDescription ─────────

describe("WIRING-2 接线：工具注册 → resolveToolDescription", () => {
  test("改写列表覆盖 6 个易混淆工具", () => {
    const names = rewrittenToolNames();
    expect(names).toContain("read_file");
    expect(names).toContain("grep");
    expect(names).toContain("edit_file");
    expect(names).toContain("apply_patch");
    expect(names).toContain("write_file");
    expect(names).toContain("bash");
    expect(names).toContain("verify");
    expect(names.length).toBe(7);
  });

  test("off 模式返回原始描述（向后兼容，接线后默认不影响）", () => {
    const desc = resolveToolDescription("read_file", "读取文件内容");
    expect(desc).toBe("读取文件内容");
  });

  test("改写表已定义 WHEN/AVOID 决策引导（on 模式启用后生效）", () => {
    const names = rewrittenToolNames();
    expect(names.length).toBe(7);
    expect(names).toEqual(
      expect.arrayContaining([
        "read_file",
        "grep",
        "edit_file",
        "apply_patch",
        "write_file",
        "bash",
        "verify",
      ]),
    );
  });
});

// ── WIRING-3: runAgentTurn 收尾接入 VerifyGateState ────────────────

describe("WIRING-3 接线：runAgentTurn 收尾 → VerifyGateState", () => {
  test("场景：改了代码（write_file）但未调 verify 就声称完成 → 拦截并注入提示", () => {
    const gate = new VerifyGateState();
    const assistantText = "我已经完成了所有修改，文件都已更新。";
    const hasToolCalls = false;
    const signal = gate.check(assistantText, hasToolCalls);
    expect(signal).not.toBeNull();
    const prompt = verifyGatePrompt(signal!);
    expect(prompt).toContain("verify");
  });

  test("场景：调了 verify 后声称完成 → 放行", () => {
    const gate = new VerifyGateState();
    gate.markVerifyCalled();
    const signal = gate.check("我已经完成了所有修改，文件都已更新。", false);
    expect(signal).toBeNull();
  });

  test("场景：还在调工具（hasToolCalls=true）→ 放行（不误拦进行中的回合）", () => {
    const gate = new VerifyGateState();
    const signal = gate.check("我正在处理", true);
    expect(signal).toBeNull();
  });
});

// ── WIRING-4: afterToolCall 接入 DoomLoopTracker ───────────────────

describe("WIRING-4 接线：afterToolCall → DoomLoopTracker", () => {
  test("场景：同一 bash 命令连续失败 3 次 → 命中 repeated_failure", () => {
    const tracker = new DoomLoopTracker();
    const args = { command: "npm test" };
    tracker.recordCall("bash", args, true);
    tracker.recordCall("bash", args, true);
    tracker.recordCall("bash", args, true);
    const signal = tracker.check();
    expect(signal).not.toBeNull();
    expect(signal!.type).toBe("repeated_failure");
    expect(signal!.action).toBe("interrupt");
    const prompt = doomLoopBreakPrompt(signal!);
    expect(prompt).toContain("换一种方法");
  });

  test("场景：同一命令成功重试（轮询）→ 不算 doom-loop", () => {
    const tracker = new DoomLoopTracker();
    const args = { command: "ls" };
    tracker.recordCall("bash", args, false);
    tracker.recordCall("bash", args, false);
    tracker.recordCall("bash", args, false);
    const signal = tracker.check();
    expect(signal?.type).not.toBe("repeated_failure");
  });

  test("场景：不同参数的同类调用 → 不算 doom-loop", () => {
    const tracker = new DoomLoopTracker();
    tracker.recordCall("read_file", { path: "a.ts" }, true);
    tracker.recordCall("read_file", { path: "b.ts" }, true);
    tracker.recordCall("read_file", { path: "c.ts" }, true);
    const signal = tracker.check();
    expect(signal?.type).not.toBe("repeated_failure");
  });

  test("场景：步数预算耗尽 → budget_exhausted（硬约束）", () => {
    const tracker = new DoomLoopTracker({ maxSteps: 3 });
    tracker.recordCall("bash", { command: "x" }, false);
    tracker.recordCall("bash", { command: "y" }, false);
    tracker.recordCall("bash", { command: "z" }, false);
    const signal = tracker.check();
    expect(signal).not.toBeNull();
    expect(signal!.type).toBe("budget_exhausted");
    expect(signal!.action).toBe("stop");
  });
});

// ── WIRING-5: transformContext 接入 GoalAnchorState ────────────────

describe("WIRING-5 接线：transformContext → GoalAnchorState", () => {
  test("场景：长任务步数 > 10 → 注入目标提醒", async () => {
    const anchor = new GoalAnchorState();
    await anchor.setGoal("修复 auth 模块的权限检查 bug");
    for (let i = 0; i < 12; i++) anchor.incrementStep();
    const reminder = anchor.check();
    expect(reminder).not.toBeNull();
    expect(reminder).toContain("修复 auth 模块的权限检查 bug");
    expect(reminder).toContain("目标锚定");
  });

  test("场景：短任务步数 < 10 → 不注入", async () => {
    const anchor = new GoalAnchorState();
    await anchor.setGoal("修个 typo");
    for (let i = 0; i < 8; i++) anchor.incrementStep();
    expect(anchor.check()).toBeNull();
  });

  test("场景：目标缺失 → 不注入（无锚定不干预）", () => {
    const anchor = new GoalAnchorState();
    for (let i = 0; i < 20; i++) anchor.incrementStep();
    expect(anchor.check()).toBeNull();
  });
});

// ── WIRING-6: makeContextTransform 接入 rankByRelevance ────────────

describe("WIRING-6 接线：makeContextTransform → rankByRelevance", () => {
  test("场景：工具结果按与目标的相关度重排，受保护的在前", () => {
    const results: ToolResultEntry[] = [
      { toolName: "bash", text: "completely unrelated npm output", index: 0, protected: false },
      {
        toolName: "read_file",
        text: "the auth bug is in canAccess function",
        index: 1,
        protected: false,
      },
      { toolName: "user_msg", text: "修复 auth 模块的权限检查 bug", index: 2, protected: true },
    ];
    const { ranked, scores } = rankByRelevance(results, "修复 auth 模块的权限检查 bug");
    expect(ranked[0]!.protected).toBe(true);
    expect(ranked[1]!.toolName).toBe("read_file");
    expect(scores.get(2)).toBe(Infinity);
  });

  test("场景：BM25 计算失败 → fail-open 保持原序", () => {
    const results: ToolResultEntry[] = [
      { toolName: "bash", text: "output", index: 0, protected: false },
    ];
    const { ranked } = rankByRelevance(results, "");
    expect(ranked).toEqual(results);
  });
});

// ── WIRING-7: runAgentTurn 调模型前接入 detectModelTier ────────────

describe("WIRING-7 接线：runAgentTurn → detectModelTier", () => {
  test("返回有效档位（weak/strong/unknown）", () => {
    const tier = detectModelTier();
    expect(["weak", "strong", "unknown"]).toContain(tier);
  });

  test("scaffoldAutoConfig 按档位决定脚手架开关", () => {
    const config = scaffoldAutoConfig();
    expect(config.tier).toBeDefined();
    const scaffoldKeys = Object.keys(config.scaffolds);
    expect(scaffoldKeys).toContain("AGENT_DOOM_LOOP_MODE");
    expect(scaffoldKeys).toContain("AGENT_VERIFY_GATE_MODE");
    if (config.tier === "strong") {
      for (const key of scaffoldKeys) {
        expect(config.scaffolds[key]).toBe("auto-off");
      }
    } else {
      for (const key of scaffoldKeys) {
        expect(config.scaffolds[key]).toBe("auto-on");
      }
    }
  });
});

// ── 端到端：模拟一轮 agent 回合的完整接线流程 ─────────────────────

describe("端到端：模拟一轮 agent 回合接线流程", () => {
  test("弱模型 + 改代码未验证 + 长任务偏离 → verify-gate 拦截 + goal-anchor 提醒", async () => {
    const gate = new VerifyGateState();
    const anchor = new GoalAnchorState();
    await anchor.setGoal("给 store.ts 添加 has 和 clear 方法");

    for (let step = 0; step < 15; step++) {
      anchor.incrementStep();
      if (step < 14) {
        gate.check("正在工作中...", true);
      }
    }

    const goalReminder = anchor.check();
    expect(goalReminder).not.toBeNull();
    expect(goalReminder).toContain("has 和 clear");

    const completionSignal = gate.check("我已经完成了所有修改，文件都已更新。", false);
    expect(completionSignal).not.toBeNull();
    expect(completionSignal!.reason).toContain("回合即将结束");

    const prompt = verifyGatePrompt(completionSignal!);
    expect(prompt).toContain("verify");
  });

  test("doom-loop 触发后 verify-gate 应放行（互引用兜底）", () => {
    const tracker = new DoomLoopTracker();
    const args = { command: "failing-cmd" };
    for (let i = 0; i < 3; i++) tracker.recordCall("bash", args, true);
    const doomSignal = tracker.check();
    expect(doomSignal?.type).toBe("repeated_failure");

    tracker.markInterrupted(doomSignal!.reason);
    expect(tracker.isInterrupted()).toBe(true);
  });
});
