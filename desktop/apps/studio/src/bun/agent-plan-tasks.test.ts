import { afterEach, beforeEach, describe, expect, test } from "bun:test";

import { parsePlanTasks, savePlan, approvePlan, getPlan } from "./agent-plans";
import {
  buildTaskContent,
  deriveTasksFromPlan,
  listPlanTasks,
  maxParallelTasks,
  reconcilePlanTasks,
  resetPlanTasksRuntimeForTest,
  retryPlanTask,
  startQueuedTasks,
} from "./agent-plan-tasks";
import { updateSettings } from "./db/settings";
import { db } from "./db";
import { agentPlanTasks } from "./db/schema";

/**
 * SDD 规格派生：解析 / 派生落库 / 并行限流 / 收尾接续 / 重启恢复。
 *
 * 会话工厂与执行轮全部注入桩 —— 不 import agent.ts（它的模块级状态与重依赖
 * 不属于这些用例的被测对象）。test-preload 已把数据目录指到临时目录。
 */

let planConversationId: number;
let sessionSeq = 100;
const createdSessions: { id: number; title?: string; workspace?: string | null }[] = [];

const fakeCreateSession = async (input: { title?: string; workspace?: string | null }) => {
  const session = { id: ++sessionSeq, title: input.title, workspace: input.workspace ?? "/ws" };
  createdSessions.push(session);
  return { id: session.id, workspace: session.workspace };
};

const SAMPLE_PLAN = [
  "# 重构登录模块",
  "",
  "## 需求",
  "把登录从回调改成 Promise 风格，并补齐错误码。",
  "",
  "## 技术方案",
  "- 改 src/auth/login.ts：导出 async login()。",
  "- 改 src/auth/session.ts：错误码常量收拢。",
  "",
  "## 任务清单",
  "- [ ] 重写 login.ts 的核心流程",
  "  保持对外接口签名不变，内部改为 async。",
  "- [ ] 收拢 session.ts 的错误码",
  "- [x] 已经完成的示例任务",
  "",
  "## 验收标准",
  "- bun test src/auth 全绿。",
  "- lint 无新告警。",
].join("\n");

beforeEach(() => {
  updateSettings({ AGENT_MAX_PARALLEL_TASKS: "2" });
  resetPlanTasksRuntimeForTest();
  planConversationId = 500 + Math.floor(Math.random() * 1000);
  createdSessions.length = 0;
  savePlan(planConversationId, { content: SAMPLE_PLAN });
});

afterEach(async () => {
  // 派生在后台异步推进（derive 里 void startQueuedTasks）：先让队列消化完
  // 再清表 —— 否则上一用例的遗留任务会被下一用例的队列拉起，串扰断言。
  await new Promise((resolve) => setTimeout(resolve, 20));
  db.delete(agentPlanTasks).run();
  resetPlanTasksRuntimeForTest();
});

describe("parsePlanTasks（纯函数）", () => {
  test("解析任务清单节的复选框，含已完成与缩进说明", () => {
    const tasks = parsePlanTasks(SAMPLE_PLAN);
    expect(tasks).toHaveLength(3);
    expect(tasks[0]!.title).toBe("重写 login.ts 的核心流程");
    expect(tasks[0]!.body).toContain("保持对外接口签名不变");
    expect(tasks[1]!.title).toBe("收拢 session.ts 的错误码");
    expect(tasks[2]!.title).toBe("已经完成的示例任务");
  });

  test("没有任务清单节 / 没有复选框 → 空数组", () => {
    expect(parsePlanTasks("# 只有需求\n\n## 需求\n一句话")).toEqual([]);
    expect(parsePlanTasks("## 任务清单\n这里没有列表")).toEqual([]);
  });

  test("任务清单节在下一个 ## 标题处终止", () => {
    const tasks = parsePlanTasks("## 任务清单\n- [ ] a\n\n## 验收标准\n- 不是任务");
    expect(tasks).toHaveLength(1);
  });

  test("Tasks / 任务列表 等变体标题也认", () => {
    expect(parsePlanTasks("## Tasks\n- [ ] x")).toHaveLength(1);
    expect(parsePlanTasks("### 任务列表\n- [ ] y")).toHaveLength(1);
  });
});

describe("规格版本与状态", () => {
  test("重写规格：版本 +1、状态回 draft、批准作废；批准后 status=approved", () => {
    const v1 = getPlan(planConversationId)!;
    expect(v1.version).toBe(1);
    expect(v1.status).toBe("draft");

    approvePlan(planConversationId);
    expect(getPlan(planConversationId)!.status).toBe("approved");
    expect(getPlan(planConversationId)!.approvedAt).not.toBeNull();

    savePlan(planConversationId, { content: SAMPLE_PLAN + "\n补充一段" });
    const v2 = getPlan(planConversationId)!;
    expect(v2.version).toBe(2);
    expect(v2.status).toBe("draft");
    expect(v2.approvedAt).toBeNull();
  });
});

describe("deriveTasksFromPlan", () => {
  test("未批准不能派生", async () => {
    const result = await deriveTasksFromPlan(planConversationId, {
      createSession: fakeCreateSession,
    });
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.error).toContain("批准");
  });

  test("批准后自动解析任务清单派生，规格标记 derived", async () => {
    approvePlan(planConversationId);
    const result = await deriveTasksFromPlan(planConversationId, {
      createSession: fakeCreateSession,
      // runTurn 桩：立即成功，让派生收尾走完。
      runTurn: async () => ({ ok: true }),
    });
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.created).toBe(3);
    expect(result.conversationIds).toHaveLength(3);
    expect(getPlan(planConversationId)!.status).toBe("derived");
    // 派生是后台推进：让队列消化完再断言状态。
    await new Promise((resolve) => setTimeout(resolve, 20));

    const tasks = listPlanTasks(planConversationId);
    expect(tasks).toHaveLength(3);
    expect(tasks.every((task) => task.status === "done" || task.status === "queued")).toBe(true);
    // 会话标题带 [规格任务] 前缀与截断。
    expect(createdSessions[0]!.title).toContain("[规格任务]");
    expect(createdSessions[0]!.title).toContain("重写 login.ts");
  });

  test("显式传入任务子集时只派生子集", async () => {
    approvePlan(planConversationId);
    const result = await deriveTasksFromPlan(planConversationId, {
      createSession: fakeCreateSession,
      runTurn: async () => ({ ok: true }),
      tasks: [{ title: "只做这一件事" }],
    });
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.created).toBe(1);
    expect(listPlanTasks(planConversationId)).toHaveLength(1);
  });

  test("没有任务清单的规格给明确报错", async () => {
    const bare = 700 + Math.floor(Math.random() * 1000);
    savePlan(bare, { content: "## 需求\n没有任务清单" });
    approvePlan(bare);
    const result = await deriveTasksFromPlan(bare, { createSession: fakeCreateSession });
    expect(result.ok).toBe(false);
    if (result.ok) return;
    expect(result.error).toContain("任务清单");
  });
});

describe("并行限流与接续", () => {
  test("maxParallelTasks 读设置并钳位", () => {
    expect(maxParallelTasks()).toBe(2);
    updateSettings({ AGENT_MAX_PARALLEL_TASKS: "4" });
    expect(maxParallelTasks()).toBe(4);
    updateSettings({ AGENT_MAX_PARALLEL_TASKS: "99" });
    expect(maxParallelTasks()).toBe(2);
    updateSettings({ AGENT_MAX_PARALLEL_TASKS: "abc" });
    expect(maxParallelTasks()).toBe(2);
  });

  test("同时只跑 maxParallel 个，前一个收尾自动接续", async () => {
    approvePlan(planConversationId);
    updateSettings({ AGENT_MAX_PARALLEL_TASKS: "1" });
    let running = 0;
    let peak = 0;
    let started = 0;
    const runTurn = async (opts: { onTurnEnd?: (id: number) => void }) => {
      started++;
      running++;
      peak = Math.max(peak, running);
      // 微延迟让并发窗口真实存在。
      await new Promise((resolve) => setTimeout(resolve, 5));
      running--;
      opts.onTurnEnd?.(0);
      return { ok: true };
    };
    const result = await deriveTasksFromPlan(planConversationId, {
      createSession: fakeCreateSession,
      runTurn,
    });
    expect(result.ok).toBe(true);
    // derive 触发的第一轮 await 完成后，其余任务在 finishTask 里被 void 异步接续。
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(started).toBe(3);
    expect(peak).toBe(1);
    expect(listPlanTasks(planConversationId).every((task) => task.status === "done")).toBe(true);
  });

  test("runTurn 失败：任务标 error 并接续队列", async () => {
    approvePlan(planConversationId);
    updateSettings({ AGENT_MAX_PARALLEL_TASKS: "8" });
    const result = await deriveTasksFromPlan(planConversationId, {
      createSession: fakeCreateSession,
      runTurn: async () => ({ ok: false, error: "模型没起" }),
    });
    expect(result.ok).toBe(true);
    // 派生在后台推进：等队列消化完（3 个任务全部跑完失败收尾）再断言。
    await new Promise((resolve) => setTimeout(resolve, 30));
    const tasks = listPlanTasks(planConversationId);
    expect(tasks).toHaveLength(3);
    expect(tasks.every((task) => task.status === "error" && task.error === "模型没起")).toBe(true);
  });

  test("onTurnEnd 与失败返回双保险：状态幂等不覆盖", async () => {
    approvePlan(planConversationId);
    await deriveTasksFromPlan(planConversationId, {
      createSession: fakeCreateSession,
      runTurn: async (opts) => {
        opts.onTurnEnd?.(0); // 先按成功收尾（done）
        return { ok: false, error: "迟到的失败" }; // 再走失败收尾
      },
    });
    // 第二次收尾匹配不到 running 行：状态保持 done。
    const tasks = listPlanTasks(planConversationId);
    expect(tasks.every((task) => task.status === "done")).toBe(true);
  });
});

describe("重启恢复与重试", () => {
  test("reconcile 把 running 标记为中断（不自动重放），queued 保留", async () => {
    approvePlan(planConversationId);
    // runTurn 挂起不返回：任务停在 running。
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const result = await deriveTasksFromPlan(planConversationId, {
      createSession: fakeCreateSession,
      runTurn: async () => {
        await gate;
        return { ok: true };
      },
    });
    expect(result.ok).toBe(true);
    // 等后台队列把任务拉起（挂起在 gate 上，状态=running）。
    await new Promise((resolve) => setTimeout(resolve, 20));
    const before = listPlanTasks(planConversationId);
    expect(before.filter((task) => task.status === "running").length).toBeGreaterThan(0);

    // 模拟"重启"：derive 触发的队列已把 reconcile 标记置位，这里先复位再触发
    // （真实链路里 reconciled=false 只存在于进程刚启动时）。
    resetPlanTasksRuntimeForTest();
    reconcilePlanTasks();
    const after = listPlanTasks(planConversationId);
    expect(
      after.filter((task) => task.status === "error" && task.error?.includes("重启")).length,
    ).toBeGreaterThan(0);
    release();

    // 幂等：第二次 reconcile 不再动状态。
    reconcilePlanTasks();
    expect(
      listPlanTasks(planConversationId).filter((task) => task.status === "error"),
    ).toHaveLength(after.filter((task) => task.status === "error").length);
  });

  test("retryPlanTask 把失败任务重新排队并执行", async () => {
    approvePlan(planConversationId);
    await deriveTasksFromPlan(planConversationId, {
      createSession: fakeCreateSession,
      runTurn: async () => ({ ok: false, error: "第一次失败" }),
    });
    const failed = listPlanTasks(planConversationId).find((task) => task.status === "error")!;
    const retried = await retryPlanTask(failed.id, {
      runTurn: async () => ({ ok: true }),
    });
    expect(retried.ok).toBe(true);
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(listPlanTasks(planConversationId).find((task) => task.id === failed.id)!.status).toBe(
      "done",
    );
  });

  test("不存在的任务重试报错", async () => {
    const result = await retryPlanTask(999999);
    expect(result.ok).toBe(false);
  });
});

describe("buildTaskContent", () => {
  test("包含任务标题、补充说明与完整规格", () => {
    const content = buildTaskContent({
      title: "改 login.ts",
      body: "接口签名不变",
      planContent: "## 验收标准\n测试全绿",
    });
    expect(content).toContain("改 login.ts");
    expect(content).toContain("接口签名不变");
    expect(content).toContain("## 验收标准");
    expect(content).toContain("并行执行任务之一");
  });
});

describe("startQueuedTasks 兜底", () => {
  test("空队列时安全返回（含 reconcile 首跑）", async () => {
    await startQueuedTasks({ runTurn: async () => ({ ok: true }) });
    expect(listPlanTasks(planConversationId)).toHaveLength(0);
  });
});
