/**
 * SDD 派生任务（对齐码道「SDD 模式支持多任务」）：一份**已批准**的规格
 * 按其「任务清单」节派生 N 个并行执行会话。
 *
 * 形态：一个任务 = 一个独立会话（automations.ts 的先例）。各自的待办、
 * 审批、快照、上下文互不干扰；并行度由 `AGENT_MAX_PARALLEL_TASKS` 限流
 * （本地推理服务通常只扛得住一两个并行请求，见 kb-ingest.ts 的同类约束），
 * 超出的任务排队，前一个收尾自动接续。
 *
 * 状态机：queued → running → done / error。收尾双保险（onTurnEnd 回调 +
 * runAgentTurn 的失败返回），以 `status=running` 的条件更新做幂等 ——
 * 谁先到谁生效，第二次更新匹配不到行、自然作废。
 *
 * 重启恢复（reconcile）：进程重启时 running 必然已死 —— 保守标记为
 * error（"应用重启，任务中断"）而不是自动重放：执行轮有真实副作用，
 * 未经用户确认的重放比让用户手点一次"重试"更危险。queued 的没起跑过，
 * 保留待拉起。
 *
 * 依赖注入（createSession / runTurn）：单测不 import agent.ts 的重依赖，
 * 也斩断 agent.ts ↔ 本模块的潜在环 —— 默认实现走动态 import。
 */
import { and, asc, eq } from "drizzle-orm";

import { db } from "./db";
import { agentPlanTasks, conversations } from "./db/schema";
import { markPlanDerived, parsePlanTasks, getPlan } from "./agent-plans";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { deleteConversation } from "./chat";

export type PlanTaskStatus = "queued" | "running" | "done" | "error";

export type PlanTaskView = {
  id: number;
  planConversationId: number;
  conversationId: number;
  title: string;
  body: string;
  status: PlanTaskStatus;
  error: string | null;
  sortOrder: number;
  createdAt: number | null;
  updatedAt: number | null;
};

type Listener = (payload: { planConversationId: number }) => void;
const listeners = new Set<Listener>();

export function onPlanTasksChanged(cb: Listener): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

function notify(planConversationId: number): void {
  for (const cb of listeners) cb({ planConversationId });
}

/** 会话工厂：返回 { id, workspace } 即可（测试注入用同一形状）。 */
type SessionFactory = (input: {
  title?: string;
  workspace?: string | null;
}) => Promise<{ id: number; workspace: string }>;

type RunTurn = (opts: {
  conversationId: number;
  content: string;
  mode?: "chat" | "agent" | "plan" | "goal";
  onTurnEnd?: (messageId: number) => void;
}) => Promise<{ ok: boolean; error?: string }>;

const activeRuns = new Set<number>();
let reconciled = false;
/**
 * 接续用的 runner：finishTask 的队列接续拿不到当次调用的 deps ——
 * 绑定到"最近一次派生/启动传入的 runner"（真实场景恒为 runTurnViaAgent，
 * 测试注入的桩也能贯穿接续链）。见 resetPlanTasksRuntimeForTest。
 */
let currentRunTurn: RunTurn = runTurnViaAgent;

/** 测试辅助：复位模块级运行时（activeRuns / runner / reconcile 标记）。 */
export function resetPlanTasksRuntimeForTest(): void {
  activeRuns.clear();
  currentRunTurn = runTurnViaAgent;
  reconciled = false;
}

export function maxParallelTasks(): number {
  const raw = Number.parseInt(getSetting("AGENT_MAX_PARALLEL_TASKS") ?? "", 10);
  return Number.isFinite(raw) && raw >= 1 && raw <= 8 ? raw : 2;
}

async function createSessionViaAgent(input: {
  title?: string;
  workspace?: string | null;
}): Promise<{ id: number; workspace: string }> {
  // 动态 import：本模块被 rpc/index.ts 引用，agent.ts 不反向依赖这里，
  // 但静态 import 会让测试（agent-plan-tasks.test.ts）拉起 agent.ts 全链路。
  const agent = await import("./agent");
  const session = agent.createAgentSession({
    title: input.title,
    ...(input.workspace ? { workspace: input.workspace } : {}),
  });
  return { id: session.id, workspace: session.workspace };
}

async function runTurnViaAgent(opts: {
  conversationId: number;
  content: string;
  mode?: "chat" | "agent" | "plan" | "goal";
  onTurnEnd?: (messageId: number) => void;
}): Promise<{ ok: boolean; error?: string }> {
  const agent = await import("./agent");
  return agent.runAgentTurn(opts);
}

/** 派生会话执行轮的任务说明：自己的任务 + 完整规格 + 收尾要求。 */
export function buildTaskContent(plan: {
  title: string;
  body: string;
  planContent: string;
}): string {
  return [
    "你是从一份**已批准的规格**派生出的并行执行任务之一，只负责其中一片。",
    "",
    "## 你的任务",
    plan.title,
    ...(plan.body.trim() ? ["", plan.body.trim()] : []),
    "",
    "## 完整规格（供对照，不要偏离）",
    "",
    plan.planContent,
    "",
    "要求：",
    "1. 严格按规格执行你负责的这一片，不要顺手扩大范围；",
    "2. 规格里没写、但执行中发现必须改的地方，先在回复里说明再改；",
    "3. 完成后按规格「验收标准」节自查你负责的部分，并在回复末尾报告：",
    "   完成了什么 / 验收结果 / 遇到的问题。",
  ].join("\n");
}

function toView(row: typeof agentPlanTasks.$inferSelect): PlanTaskView {
  const status =
    row.status === "running" || row.status === "done" || row.status === "error"
      ? row.status
      : "queued";
  return {
    id: row.id,
    planConversationId: row.planConversationId,
    conversationId: row.conversationId,
    title: row.title,
    body: row.body ?? "",
    status,
    error: row.error ?? null,
    sortOrder: row.sortOrder ?? 0,
    createdAt: row.createdAt ?? null,
    updatedAt: row.updatedAt ?? null,
  };
}

export function listPlanTasks(planConversationId: number): PlanTaskView[] {
  const rows = db
    .select()
    .from(agentPlanTasks)
    .where(eq(agentPlanTasks.planConversationId, planConversationId))
    .orderBy(asc(agentPlanTasks.sortOrder), asc(agentPlanTasks.id))
    .all();
  return rows.map(toView);
}

/** 进程重启恢复：running 必死（保守标 error），queued 保留待拉起。 */
export function reconcilePlanTasks(): void {
  if (reconciled) return;
  reconciled = true;
  try {
    // 先数再改（drizzle 的 .run() 在类型层不返回 changes）。
    const interrupted = db
      .select({ id: agentPlanTasks.id, planConversationId: agentPlanTasks.planConversationId })
      .from(agentPlanTasks)
      .where(eq(agentPlanTasks.status, "running"))
      .all();
    if (interrupted.length > 0) {
      db.update(agentPlanTasks)
        .set({ status: "error", error: "应用重启，任务中断", updatedAt: Date.now() })
        .where(eq(agentPlanTasks.status, "running"))
        .run();
      for (const row of interrupted) notify(row.planConversationId);
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.plan_tasks.interrupted",
        message: `重启恢复：${interrupted.length} 个派生任务标记为中断`,
      });
    }
  } catch (error) {
    // 恢复失败只记日志：队列功能退化为"不再自动接续"，不拖垮调用方。
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.plan_tasks.reconcile_failed",
      message: error instanceof Error ? error.message : String(error),
    });
  }
}

/** 收尾一个任务（幂等）：状态落库 + 接续队列。 */
function finishTask(taskId: number, error?: string | null): void {
  if (!activeRuns.has(taskId)) return;
  activeRuns.delete(taskId);
  try {
    db.update(agentPlanTasks)
      .set({ status: error ? "error" : "done", error: error ?? null, updatedAt: Date.now() })
      .where(and(eq(agentPlanTasks.id, taskId), eq(agentPlanTasks.status, "running")))
      .run();
  } catch (dbError) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.plan_tasks.finish_failed",
      message: dbError instanceof Error ? dbError.message : String(dbError),
    });
  }
  const row = db.select().from(agentPlanTasks).where(eq(agentPlanTasks.id, taskId)).get();
  if (row) notify(row.planConversationId);
  void startQueuedTasks().catch(() => {});
}

/** 拉起排队中的任务，直到并行上限。 */
export async function startQueuedTasks(deps: { runTurn?: RunTurn } = {}): Promise<void> {
  reconcilePlanTasks();
  if (deps.runTurn) currentRunTurn = deps.runTurn;
  const limit = maxParallelTasks();
  if (activeRuns.size >= limit) return;
  const queued = db
    .select()
    .from(agentPlanTasks)
    .where(eq(agentPlanTasks.status, "queued"))
    .orderBy(asc(agentPlanTasks.sortOrder), asc(agentPlanTasks.id))
    .all();
  const run = deps.runTurn ?? currentRunTurn;
  for (const task of queued) {
    if (activeRuns.size >= limit) break;
    if (activeRuns.has(task.id)) continue;
    activeRuns.add(task.id);
    db.update(agentPlanTasks)
      .set({ status: "running", error: null, updatedAt: Date.now() })
      .where(eq(agentPlanTasks.id, task.id))
      .run();
    notify(task.planConversationId);
    const plan = getPlan(task.planConversationId);
    const content = buildTaskContent({
      title: task.title,
      body: task.body ?? "",
      planContent: plan?.content ?? "",
    });
    try {
      const result = await run({
        conversationId: task.conversationId,
        content,
        mode: "agent",
        onTurnEnd: () => finishTask(task.id),
      });
      // 成败都兜底收尾：onTurnEnd 是正常提前路径，这里覆盖"桩/实现没回调
      // onTurnEnd"的情况；finishTask 幂等（activeRuns + status=running 条件更新），
      // 先到者生效。
      finishTask(task.id, result.ok ? null : (result.error ?? "执行失败"));
    } catch (error) {
      finishTask(task.id, error instanceof Error ? error.message : String(error));
    }
  }
}

/**
 * 从已批准规格派生并行任务。
 *
 * tasks 不传时自动解析规格「任务清单」节；传了就以传入的为准（前端
 * 可以让用户勾选子集）。每个任务新建一个 Agent 会话（workspace 继承
 * 规格会话）并落库为 queued，随后立刻尝试拉起（受并行上限约束）。
 */
export async function deriveTasksFromPlan(
  planConversationId: number,
  opts: {
    tasks?: { title: string; body?: string }[];
    createSession?: SessionFactory;
    runTurn?: RunTurn;
  } = {},
): Promise<
  { ok: true; created: number; conversationIds: number[] } | { ok: false; error: string }
> {
  const plan = getPlan(planConversationId);
  if (!plan) return { ok: false, error: "这个会话还没有规格（先在 Plan 模式里写一份）。" };
  if (!plan.approvedAt) {
    return { ok: false, error: "规格还没批准 —— 先点「批准并执行」，再派生并行任务。" };
  }

  const tasks =
    opts.tasks && opts.tasks.length
      ? opts.tasks.map((task) => ({ title: task.title.trim(), body: (task.body ?? "").trim() }))
      : parsePlanTasks(plan.content);
  if (!tasks.length) {
    return {
      ok: false,
      error: "规格里没有可派生的「任务清单」（需要 `## 任务清单` 节 + `- [ ]` 复选框列表）。",
    };
  }
  if (tasks.some((task) => !task.title)) {
    return { ok: false, error: "任务清单里有空标题的条目，无法派生。" };
  }

  // workspace 继承规格会话：派生任务操作同一片代码。
  const conversation = db
    .select()
    .from(conversations)
    .where(eq(conversations.id, planConversationId))
    .get();
  const workspace = conversation?.workspace ?? null;

  const createSession = opts.createSession ?? createSessionViaAgent;
  const existing = listPlanTasks(planConversationId);
  const baseOrder = existing.length ? Math.max(...existing.map((task) => task.sortOrder)) + 1 : 0;

  const conversationIds: number[] = [];
  let sortOrder = baseOrder;
  try {
    for (const task of tasks) {
      const session = await createSession({
        title: `[规格任务] ${task.title}`.slice(0, 80),
        workspace,
      });
      db.insert(agentPlanTasks)
        .values({
          planConversationId,
          conversationId: session.id,
          title: task.title,
          body: task.body,
          status: "queued",
          sortOrder: sortOrder++,
        })
        .run();
      conversationIds.push(session.id);
    }
  } catch (e) {
    // 循环中途失败：清理已创建的孤儿会话与 plan_tasks 记录，避免会话列表污染
    // 与不完整任务列表。createSession 的副作用无法回滚，只能正向删除补偿。
    for (const id of conversationIds) {
      try {
        db.delete(agentPlanTasks).where(eq(agentPlanTasks.conversationId, id)).run();
        deleteConversation(id);
      } catch {
        // 清理失败不掩盖原始错误
      }
    }
    logEvent({
      level: "error",
      source: "agent",
      event: "agent.plan_tasks.derive_failed",
      message: `规格任务派生中途失败（已创建 ${conversationIds.length}/${tasks.length} 个后抛错）：${String(e)}`,
      detail: {
        planConversationId,
        created: conversationIds.length,
        total: tasks.length,
        error: String(e),
      },
    });
    return {
      ok: false,
      error: `派生任务中途失败（已回滚 ${conversationIds.length} 个孤儿会话）：${String(e)}`,
    };
  }

  markPlanDerived(planConversationId);
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.plan_tasks.derived",
    message: `规格 v${plan.version} 派生 ${conversationIds.length} 个并行任务`,
  });
  notify(planConversationId);
  void startQueuedTasks({ runTurn: opts.runTurn }).catch(() => {});
  return { ok: true, created: conversationIds.length, conversationIds };
}

/** 手动重试一个失败/中断的任务：在其会话里再发一轮执行。 */
export async function retryPlanTask(
  taskId: number,
  deps: { runTurn?: RunTurn } = {},
): Promise<{ ok: boolean; error?: string }> {
  const row = db.select().from(agentPlanTasks).where(eq(agentPlanTasks.id, taskId)).get();
  if (!row) return { ok: false, error: "任务不存在。" };
  if (row.status === "running" || activeRuns.has(row.id)) {
    return { ok: false, error: "任务正在运行中。" };
  }
  db.update(agentPlanTasks)
    .set({ status: "queued", error: null, updatedAt: Date.now() })
    .where(eq(agentPlanTasks.id, taskId))
    .run();
  notify(row.planConversationId);
  await startQueuedTasks(deps);
  return { ok: true };
}
