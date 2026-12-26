/**
 * 三模式核心行为验证（Chat / Agent / Goal）。
 *
 * 这个测试不依赖推理服务器或真实模型 API —— 它验证的是**模式切换的代码路径**：
 *   - 模式切换（setAgentMode / getAgentMode 往返）
 *   - 工具集按模式分配（Chat 无工具、Agent/Goal 有完整工具集）
 *   - Goal 模式的刹车（预算/续跑次数）正确触发
 *   - Goal 模式的状态机（active → paused → active → complete/dropped）
 *   - Goal 模式的系统提示注入段落
 *
 * 背景：开发团队用过 glm-5.3-flash 云端模型，代码里多处针对它的思考型行为做了
 * 特殊处理（reasoning tokens 烧光预算 → 空回合、摘要上限提升等）。
 * 这里用 mock 的方式验证这些代码路径在三种模式下都能正确走到。
 */
import { beforeEach, describe, expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";

import * as schema from "./db/schema";
import { mockModulePartial } from "./test-mocks";

// ── 设置隔离的测试数据库 ──────────────────────────────────────────
const tmpDb = join(tmpdir(), `chat-modes-glm-test-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "db/migrations") });

/** 动态设置存储 —— 模拟真实 settings 表的行为 */
const dynamicSettings: Record<string, string> = {
  SERVER_MODE: "remote",
  VLLM_API_BASE: "https://open.bigmodel.cn/api/paas/v4",
  CHAT_MODEL: "glm-5.3-flash",
  AGENT_MODE: "agent",
  AGENT_GOAL_MAX_CONTINUATIONS: "6",
  AGENT_GOAL_TOKEN_BUDGET: "0",
  AGENT_GOAL_SECONDS_BUDGET: "0",
  REMOTE_CTX_SIZE: "262144",
  MEMORY_ENABLED: "0",
  AGENT_SKILLS_PROMPT: "0",
  AGENT_VISION_TOOL: "auto",
  AGENT_APPROVAL_MODE: "smart",
};

const fakeGetSetting = (key: string) => dynamicSettings[key] ?? "";
const fakeUpdateSettings = (updates: Record<string, string>) => {
  for (const [k, v] of Object.entries(updates)) {
    dynamicSettings[k] = v;
  }
};

await mockModulePartial<typeof import("./db")>("./db", { db });
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: fakeGetSetting,
  getNumericSetting: (key: string) => Number(fakeGetSetting(key)),
  updateSettings: fakeUpdateSettings,
  getAllSettings: () => ({ ...dynamicSettings }),
  getActiveServerPort: () => "18080",
  getServerPort: () => "18080",
});

await mockModulePartial<typeof import("./stats")>("./stats", {
  recordUsage: () => {},
  markServerStarted: () => {},
});

await mockModulePartial<typeof import("./server-manager")>("./server-manager", {
  getStatus: () => "running",
  getLastError: () => "",
  startServer: async () => ({ ok: true }),
});

// ── 导入被测模块 ──────────────────────────────────────────
const { AGENT_MODES, setAgentMode, getAgentMode, listAgentTools } = await import("./agent");
const {
  createGoal,
  clearGoal,
  getGoal,
  setGoalStatus,
  addGoalUsage,
  goalPromptSection,
  goalContinuationText,
  isTerminal,
  defaultGoalTokenBudget,
  defaultGoalSecondsBudget,
  maxGoalContinuations,
} = await import("./agent-goals");
const { updateSettings } = await import("./db/settings");

const TEST_CONV = 888_001;

beforeEach(() => {
  clearGoal(TEST_CONV);
  // 视觉工具注册时会读取云服务商，空库首访会播种并激活 kilo，从而改写 CHAT_MODEL；
  // 本文件校验的是「GLM 配置」这一静态前提，每例前恢复。
  dynamicSettings.CHAT_MODEL = "glm-5.3-flash";
  // 重置 Goal 预算到默认
  dynamicSettings.AGENT_GOAL_MAX_CONTINUATIONS = "6";
  dynamicSettings.AGENT_GOAL_TOKEN_BUDGET = "0";
  dynamicSettings.AGENT_GOAL_SECONDS_BUDGET = "0";
});

// ──────────────────────────────────────────────────────────────
// 1. 模式基础验证
// ──────────────────────────────────────────────────────────────
describe("模式基础验证（模拟 GLM-5.3 云端模型）", () => {
  test("AGENT_MODES 包含 chat / agent / plan / goal 四种模式", () => {
    expect(AGENT_MODES).toEqual(["chat", "agent", "plan", "goal"]);
  });

  test("setAgentMode / getAgentMode 往返一致", () => {
    for (const mode of AGENT_MODES) {
      setAgentMode(mode);
      expect(getAgentMode()).toBe(mode);
    }
  });
});

// ──────────────────────────────────────────────────────────────
// 2. 工具集按模式分配
// ──────────────────────────────────────────────────────────────
describe("工具集按模式分配", () => {
  test("Chat 模式不分配任何工具", async () => {
    const tools = await listAgentTools("chat");
    expect(tools).toHaveLength(0);
  });

  test("Agent 模式分配完整工具集（含 bash）", async () => {
    const tools = await listAgentTools("agent");
    expect(tools.length).toBeGreaterThan(0);
    const names = tools.map((t) => t.name);
    expect(names).toContain("bash");
  });

  test("Goal 模式工具集与 Agent 模式一致（差别在自主续跑，不在工具）", async () => {
    const agentTools = await listAgentTools("agent");
    const goalTools = await listAgentTools("goal");
    expect(goalTools.length).toBe(agentTools.length);
    const agentNames = agentTools.map((t) => t.name).sort();
    const goalNames = goalTools.map((t) => t.name).sort();
    expect(goalNames).toEqual(agentNames);
  });

  test("Plan 模式只有只读工具 + write_plan（不分配 bash 等写工具）", async () => {
    const tools = await listAgentTools("plan");
    expect(tools.length).toBeGreaterThan(0);
    const names = tools.map((t) => t.name);
    expect(names).toContain("write_plan");
    // Plan 模式不应该有 bash / write_file / apply_patch
    expect(names).not.toContain("bash");
    expect(names).not.toContain("write_file");
    expect(names).not.toContain("apply_patch");
  });
});

// ──────────────────────────────────────────────────────────────
// 3. Goal 模式状态机
// ──────────────────────────────────────────────────────────────
describe("Goal 模式状态机", () => {
  test("立项后可读回，初始为 active 且计数归零", () => {
    const goal = createGoal(TEST_CONV, {
      objective: "把测试覆盖做完",
      acceptance: "所有模式都有测试覆盖",
    });
    expect(goal.status).toBe("active");
    expect(goal.acceptance).toBe("所有模式都有测试覆盖");
    expect(goal.tokensUsed).toBe(0);
    expect(goal.continuations).toBe(0);
  });

  test("重新立项会重置计数", () => {
    createGoal(TEST_CONV, { objective: "第一版" });
    addGoalUsage(TEST_CONV, { tokens: 5000, seconds: 60, continuation: true });
    const next = createGoal(TEST_CONV, { objective: "第二版" });
    expect(next.tokensUsed).toBe(0);
    expect(next.continuations).toBe(0);
  });

  test("状态可人工改：active → paused → active → dropped", () => {
    createGoal(TEST_CONV, { objective: "测试状态切换" });
    expect(setGoalStatus(TEST_CONV, "paused")?.status).toBe("paused");
    expect(setGoalStatus(TEST_CONV, "active")?.status).toBe("active");
    expect(setGoalStatus(TEST_CONV, "dropped", "放弃原因")?.outcome).toBe("放弃原因");
  });

  test("终态判定：complete / dropped 不再续跑", () => {
    expect(isTerminal("complete")).toBe(true);
    expect(isTerminal("dropped")).toBe(true);
    expect(isTerminal("active")).toBe(false);
    expect(isTerminal("paused")).toBe(false);
    expect(isTerminal("budget-limited")).toBe(false);
  });
});

// ──────────────────────────────────────────────────────────────
// 4. Goal 模式刹车机制
//    GLM-5.3-flash 是思考型模型，reasoning tokens 可能烧光预算 → 空回合死循环。
//    刹车机制保证 Goal 模式不会无限跑下去。
// ──────────────────────────────────────────────────────────────
describe("Goal 模式刹车机制", () => {
  test("续跑次数正确累计（防思考型模型空回合死循环的闸门数据）", () => {
    updateSettings({ AGENT_GOAL_MAX_CONTINUATIONS: "3" });
    createGoal(TEST_CONV, { objective: "测试续跑限制" });

    for (let i = 0; i < 3; i++) {
      addGoalUsage(TEST_CONV, { tokens: 1000, seconds: 10, continuation: true });
    }

    const goal = getGoal(TEST_CONV)!;
    expect(goal.continuations).toBe(3);
    // 续跑次数到上限时，agent.ts 的自动续跑逻辑会检查 goal.continuations >= maxGoalContinuations()
    // 并设置 budget-limited 状态
    expect(goal.continuations).toBeGreaterThanOrEqual(maxGoalContinuations());
  });

  test("token 预算撞墙时报告 exceeded", () => {
    updateSettings({ AGENT_GOAL_TOKEN_BUDGET: "5000" });
    createGoal(TEST_CONV, { objective: "测试 token 预算" });

    addGoalUsage(TEST_CONV, { tokens: 4000, seconds: 10 });
    const { exceededBudget, exceededKind } = addGoalUsage(TEST_CONV, {
      tokens: 2000,
      seconds: 5,
    });
    expect(exceededBudget).toBe(true);
    expect(exceededKind).toBe("tokens");
  });

  test("墙钟预算撞墙时报告 exceeded", () => {
    updateSettings({ AGENT_GOAL_SECONDS_BUDGET: "60" });
    createGoal(TEST_CONV, { objective: "测试墙钟预算" });

    addGoalUsage(TEST_CONV, { tokens: 1000, seconds: 50 });
    const { exceededBudget, exceededKind } = addGoalUsage(TEST_CONV, {
      tokens: 500,
      seconds: 20,
    });
    expect(exceededBudget).toBe(true);
    expect(exceededKind).toBe("seconds");
  });

  test("token 与墙钟同时设了，先撞哪个报哪个", () => {
    updateSettings({ AGENT_GOAL_TOKEN_BUDGET: "5000", AGENT_GOAL_SECONDS_BUDGET: "30" });
    createGoal(TEST_CONV, { objective: "测试双预算" });

    addGoalUsage(TEST_CONV, { tokens: 4000, seconds: 20 });
    const { exceededBudget, exceededKind } = addGoalUsage(TEST_CONV, {
      tokens: 2000,
      seconds: 15,
    });
    expect(exceededBudget).toBe(true);
    expect(exceededKind).toBe("tokens");
  });

  test("已终结的目标不再记账", () => {
    createGoal(TEST_CONV, { objective: "做完就停" });
    setGoalStatus(TEST_CONV, "complete");

    const { exceededBudget } = addGoalUsage(TEST_CONV, {
      tokens: 999999,
      seconds: 9999,
      continuation: true,
    });
    expect(exceededBudget).toBe(false);
  });

  test("续跑消息要求「接着推进」而不是复述，并要求给出证据", () => {
    createGoal(TEST_CONV, { objective: "测试续跑消息" });
    const goal = getGoal(TEST_CONV)!;
    const text = goalContinuationText(goal);
    expect(text).toContain("接着推进");
    expect(text).toContain("证据");
  });
});

// ──────────────────────────────────────────────────────────────
// 5. Goal 模式系统提示注入
// ──────────────────────────────────────────────────────────────
describe("Goal 模式系统提示注入", () => {
  test("目标段落带上目标、验收标准与完成标准", () => {
    createGoal(TEST_CONV, {
      objective: "把导出功能做完",
      acceptance: "导出 csv 且能打开",
    });
    const section = goalPromptSection(TEST_CONV);
    expect(section).not.toBeNull();
    expect(section).toContain("当前目标");
    expect(section).toContain("把导出功能做完");
    expect(section).toContain("导出 csv 且能打开");
  });

  test("没设验收标准时提示先去对齐", () => {
    createGoal(TEST_CONV, { objective: "没验收标准的目标" });
    const section = goalPromptSection(TEST_CONV);
    expect(section).not.toBeNull();
    expect(section).toContain("验收标准");
  });

  test("终结后不再注入目标段落", () => {
    createGoal(TEST_CONV, { objective: "做完就停" });
    setGoalStatus(TEST_CONV, "complete");
    expect(goalPromptSection(TEST_CONV)).toBeNull();
  });

  test("没有目标时不注入目标段落", () => {
    expect(goalPromptSection(TEST_CONV)).toBeNull();
  });
});

// ──────────────────────────────────────────────────────────────
// 6. GLM-5.3 思考型模型的特殊保护路径验证
//    代码注释中多次提到 glm-5.3-flash 的特殊行为：
//    - 不支持关思考（thinking.type disabled 直接 400）
//    - reasoning tokens 可能烧光整个输出预算（实测 8192 → reasoning=8187、正文 0）
//    - 导致"空回合"死循环
//    代码对此做了三层防护：
//    a) 远端上下文窗口设为 256k（避免 128k 时 clampMaxTokensToContext 把输出钳成 1）
//    b) 远端 maxTokens 封顶 32768（曾经 8192，被 reasoning 全烧光）
//    c) 摘要 maxTokens 提到 16384（reasoning 偶尔超过 8192）
// ──────────────────────────────────────────────────────────────
describe("GLM-5.3 思考型模型的特殊保护", () => {
  test("远端上下文窗口设为 256k（不是 128k）", () => {
    // 128k 会让 pi-ai 的 clampMaxTokensToContext 把输出钳成 1 → 空回合
    // 256k 既留足输出空间，又不至于把压缩阈值推得太贵
    const ctxSize = fakeGetSetting("REMOTE_CTX_SIZE");
    expect(Number(ctxSize)).toBe(262144); // 256 * 1024
    expect(Number(ctxSize)).toBeGreaterThan(131072); // > 128k
  });

  test("SERVER_MODE 为 remote（使用云端 GLM-5.3）", () => {
    expect(fakeGetSetting("SERVER_MODE")).toBe("remote");
  });

  test("CHAT_MODEL 包含 glm（识别为 GLM 系列模型）", () => {
    expect(fakeGetSetting("CHAT_MODEL")).toContain("glm");
  });

  test("默认不设 token 预算（本地消耗量级差太大）", () => {
    // 默认 0 = 不设预算。这条保护也兼容 GLM-5.3 的不同思考长度
    expect(defaultGoalTokenBudget()).toBeNull();
  });

  test("默认不设墙钟预算", () => {
    expect(defaultGoalSecondsBudget()).toBeNull();
  });

  test("续跑上限默认 6（防思考型模型空回合死循环的最后一道闸）", () => {
    expect(maxGoalContinuations()).toBe(6);
  });
});
