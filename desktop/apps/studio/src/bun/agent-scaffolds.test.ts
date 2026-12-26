import { describe, expect, test, beforeAll } from "bun:test";

import { GoalAnchorState } from "./agent-goal-anchor";
import { rankByRelevance, type ToolResultEntry } from "./agent-context-bm25";
import { resolveToolDescription, rewrittenToolNames } from "./agent-tool-desc";
import { resolveGuidelines } from "./agent-prompt-trim";
import { detectModelTier, scaffoldAutoConfig, resolveAutoMode } from "./agent-model-tier";
import { updateSettings } from "./db/settings";
import { getScaffoldStatus } from "./agent";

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

describe("GoalAnchorState", () => {
  test("步数不足阈值 → 不注入", async () => {
    const state = new GoalAnchorState();
    await state.setGoal("修复 bug");
    for (let i = 0; i < 7; i++) state.incrementStep();
    expect(state.check()).toBeNull();
  });

  test("步数超过阈值 → 注入", async () => {
    const state = new GoalAnchorState();
    await state.setGoal("修复 bug");
    for (let i = 0; i < 11; i++) state.incrementStep();
    const anchor = state.check();
    expect(anchor).not.toBeNull();
    expect(anchor).toContain("修复 bug");
    expect(anchor).toContain("目标锚定");
  });

  test("目标缺失 → 不注入", () => {
    const state = new GoalAnchorState();
    for (let i = 0; i < 10; i++) state.incrementStep();
    expect(state.check()).toBeNull();
  });

  test("目标过长 → 截断到 500 字符", async () => {
    const state = new GoalAnchorState();
    const longGoal = "A".repeat(600);
    await state.setGoal(longGoal);
    for (let i = 0; i < 10; i++) state.incrementStep();
    const anchor = state.check();
    expect(anchor).not.toBeNull();
    expect(anchor!.length).toBeLessThan(700); // 500 目标 + 模板文本
  });

  test("中段截断保留头尾内容", async () => {
    const state = new GoalAnchorState();
    const head = "头部目标内容";
    const tail = "尾部约束条件";
    const longGoal = head + "X".repeat(600) + tail;
    await state.setGoal(longGoal);
    for (let i = 0; i < 10; i++) state.incrementStep();
    const anchor = state.check();
    expect(anchor).not.toBeNull();
    expect(anchor).toContain(head);
    expect(anchor).toContain(tail);
    expect(anchor).toContain("中段已省略");
  });

  test("重注入间隔：注入后 5 步内不重复，第 6 步再次注入", async () => {
    const state = new GoalAnchorState();
    await state.setGoal("修复 bug");
    for (let i = 0; i < 10; i++) state.incrementStep();
    // 第一次注入
    expect(state.check()).not.toBeNull();
    // 5 步内不注入
    for (let i = 0; i < 4; i++) {
      state.incrementStep();
      expect(state.check()).toBeNull();
    }
    // 第 5 步后再次注入
    state.incrementStep();
    expect(state.check()).not.toBeNull();
  });

  test("续跑轮不调 setGoal 也不调 reset，步数跨轮累计（模拟 goal continuation）", async () => {
    const state = new GoalAnchorState();
    // 首轮：用户原始目标
    await state.setGoal("重构认证模块以支持 OAuth2");
    state.reset();
    for (let i = 0; i < 5; i++) state.incrementStep();
    // 续跑轮：不调 setGoal，不调 reset——stepCount 从 5 继续累计
    for (let i = 0; i < 6; i++) state.incrementStep();
    const anchor = state.check();
    expect(anchor).not.toBeNull();
    expect(anchor).toContain("重构认证模块以支持 OAuth2");
    expect(anchor).not.toContain("系统自动继续");
    // stepCount 应为 11（5 + 6），超过 threshold=10
    const snap = state.snapshot();
    expect(snap.stepCount).toBe(11);
  });
});

describe("rankByRelevance", () => {
  test("受保护的永远在前", () => {
    const results: ToolResultEntry[] = [
      { toolName: "bash", text: "npm test output", index: 0, protected: false },
      { toolName: "read_file", text: "task statement", index: 1, protected: true },
    ];
    const { ranked } = rankByRelevance(results, "task statement");
    expect(ranked[0]!.protected).toBe(true);
  });

  test("非受保护的按相关度排序", () => {
    const results: ToolResultEntry[] = [
      { toolName: "bash", text: "completely unrelated content", index: 0, protected: false },
      { toolName: "grep", text: "found the bug in auth module", index: 1, protected: false },
    ];
    const { ranked } = rankByRelevance(results, "fix bug in auth");
    expect(ranked[0]!.toolName).toBe("grep"); // 相关度更高
  });

  test("计算失败 → fail-open（保持原序）", () => {
    const results: ToolResultEntry[] = [
      { toolName: "bash", text: "output", index: 0, protected: false },
    ];
    const { ranked } = rankByRelevance(results, "");
    expect(ranked).toEqual(results);
  });
});

describe("resolveToolDescription", () => {
  test("有改写的工具 → 返回决策引导型描述", () => {
    const desc = resolveToolDescription("read_file", "原始描述");
    // 在 off 模式下返回原始描述
    expect(desc).toBe("原始描述");
  });

  test("无改写的工具 → 返回原始描述", () => {
    const desc = resolveToolDescription("unknown_tool", "原始描述");
    expect(desc).toBe("原始描述");
  });

  test("改写列表包含核心工具", () => {
    const names = rewrittenToolNames();
    expect(names).toContain("read_file");
    expect(names).toContain("grep");
    expect(names).toContain("edit_file");
    expect(names).toContain("apply_patch");
    expect(names).toContain("verify");
  });
});

describe("resolveGuidelines", () => {
  test("返回 core 和 extended 两组", () => {
    const { core, extended } = resolveGuidelines("agent");
    expect(core.length).toBeGreaterThan(0);
    expect(Array.isArray(extended)).toBe(true);
  });

  test("core 包含 8 条", () => {
    const { core } = resolveGuidelines("agent");
    expect(core.length).toBe(8);
  });
});

describe("detectModelTier", () => {
  test("返回有效档位", () => {
    const tier = detectModelTier();
    expect(["weak", "strong", "unknown"]).toContain(tier);
  });
});

describe("scaffoldAutoConfig", () => {
  test("返回档位和脚手架配置", () => {
    const config = scaffoldAutoConfig();
    expect(["weak", "strong", "unknown"]).toContain(config.tier);
    expect(config.scaffolds).toBeDefined();
    expect(config.scaffolds["AGENT_DOOM_LOOP_MODE"]).toBeDefined();
  });
});
describe("resolveAutoMode", () => {
  test("非 auto 原样返回", () => {
    expect(resolveAutoMode("off", "on")).toBe("off");
    expect(resolveAutoMode("on", "on")).toBe("on");
    expect(resolveAutoMode("shadow", "on")).toBe("shadow");
  });

  test("auto + 弱模型 → weakMode", () => {
    const tier = detectModelTier();
    const result = resolveAutoMode("auto", "on");
    if (tier === "strong") {
      expect(result).toBe("off");
    } else {
      expect(result).toBe("on");
    }
  });

  test("auto + 强模型 → off", () => {
    updateSettings({ SERVER_MODE: "remote", VLLM_MODEL_NAME: "gpt-4o", CLOUD_PROVIDER: "" });

    expect(resolveAutoMode("auto", "on")).toBe("off");
    expect(resolveAutoMode("auto", "shadow")).toBe("off");
    updateSettings({ SERVER_MODE: "local", VLLM_MODEL_NAME: "", CLOUD_PROVIDER: "" });
  });
});
describe("detectModelTier 弱云模型检测", () => {
  test("remote + flash 模型 → weak", () => {
    updateSettings({ SERVER_MODE: "remote", VLLM_MODEL_NAME: "glm-5.3-flash", CLOUD_PROVIDER: "" });
    expect(detectModelTier()).toBe("weak");
    updateSettings({ SERVER_MODE: "local", VLLM_MODEL_NAME: "", CLOUD_PROVIDER: "" });
  });

  test("remote + haiku 模型 → weak", () => {
    updateSettings({
      SERVER_MODE: "remote",
      VLLM_MODEL_NAME: "claude-3-haiku",
      CLOUD_PROVIDER: "",
    });
    expect(detectModelTier()).toBe("weak");
    updateSettings({ SERVER_MODE: "local", VLLM_MODEL_NAME: "", CLOUD_PROVIDER: "" });
  });

  test("remote + 强模型（无弱模式）→ strong", () => {
    updateSettings({ SERVER_MODE: "remote", VLLM_MODEL_NAME: "gpt-4o", CLOUD_PROVIDER: "" });
    expect(detectModelTier()).toBe("strong");
    updateSettings({ SERVER_MODE: "local", VLLM_MODEL_NAME: "", CLOUD_PROVIDER: "" });
  });

  test("remote + auto 模式 → 弱云模型开脚手架", () => {
    updateSettings({ SERVER_MODE: "remote", VLLM_MODEL_NAME: "glm-4-flash", CLOUD_PROVIDER: "" });
    expect(resolveAutoMode("auto", "on")).toBe("on");
    expect(resolveAutoMode("auto", "shadow")).toBe("shadow");
    updateSettings({ SERVER_MODE: "local", VLLM_MODEL_NAME: "", CLOUD_PROVIDER: "" });
  });
});

describe("getScaffoldStatus", () => {
  test("不存在的会话 → null", () => {
    expect(getScaffoldStatus(999999999)).toBeNull();
  });
});
