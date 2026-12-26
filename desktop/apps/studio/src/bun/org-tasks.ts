/**
 * 组织共享任务池：任务创建 / 认领 / 状态流转 / 团队可见，本机账号与跨机成员共用。
 *
 * 与账号库 `swarm_tasks` 的分工：
 * - swarm_tasks：端侧群体协商的本地编排，单账号私有；
 * - org_tasks（本模块）：组织级共享任务，所有读写经 org-access 角色门禁。
 *
 * 身份：默认取本机 session；跨机调用方（command-server）传入经令牌校验的 `actorAccountId`。
 * 令牌身份由服务端反查得出、不是请求体里的字符串，所以这里接受显式身份不等于信任前端。
 *
 * 状态机（只能沿箭头走，终态不可回退）：
 *   pending → in_progress → awaiting_review → completed
 *      │            │                │
 *      └────────────┴─── failed ◄───┘
 * 规则（fail-closed）：
 * - 建任务必须 org:write 且归属范围匹配；
 * - 认领只能认领 pending 或自己已认领的任务；
 * - 流转只能由认领人或 admin+ 操作；
 * - 列表按成员记录过滤：member 看自己建的 / 指派给自己的 / public 的 / 自己部门项目范围内的。
 */
import { and, desc, eq, lt, sql } from "drizzle-orm";
import { deviceDb } from "./db";
import { orgTaskEvents, orgTasks, type OrgTaskEventRow, type OrgTaskRow } from "./db/device-schema";
import {
  canTransitionOrgTask,
  isOrgTaskStatus,
  isOrgTaskTerminal,
  nextOrgTaskStatuses,
  ORG_TASK_STATUSES,
} from "../shared/org-task-flow";
import {
  assertOrgAccess,
  filterVisible,
  resolveViewerAccountId,
} from "./org-access";
import { logEvent } from "./app-log";

export type OrgTaskStatus = OrgTaskRow["status"];

// 状态机的唯一来源是 shared/org-task-flow（界面与主进程共用同一张迁移表），这里只是转出口。
export {
  canTransitionOrgTask,
  isOrgTaskStatus,
  nextOrgTaskStatuses,
  ORG_TASK_STATUSES,
};

export interface CreateOrgTaskRequest {
  orgId: string;
  description: string;
  subtasks?: string[];
  teamContext?: Record<string, unknown>;
  departmentId?: string;
  projectId?: string;
  conversationId?: number;
  assigneeAccountId?: string;
  /** 显式身份：仅供已校验身份的调用方（跨机 RPC）使用。 */
  actorAccountId?: string;
}

export interface OrgTaskResult {
  ok: boolean;
  task?: OrgTaskRow;
  error?: string;
}

type TaskUnit = { departmentId?: string; projectId?: string };

export type OrgTaskAction = OrgTaskEventRow["action"];

/**
 * 写一条任务审计。审计失败不能把业务写操作带崩：任务已经落库了，
 * 这里只记 warn 日志，让"改成功但没留痕"变成可观测问题而不是用户报错。
 */
/**
 * 同一个任务常在一毫秒内被连写三条（建 / 认领 / 流转），只按 created_at 排序
 * 会出现"先发生的排后面"。这里给写入时间戳做进程内单调递增，保证先后可还原。
 */
let lastEventAtMs = 0;

function nextEventTimestamp(): number {
  lastEventAtMs = Math.max(Date.now(), lastEventAtMs + 1);
  return lastEventAtMs;
}

function recordTaskEvent(input: {
  orgId: string;
  taskId: string;
  action: OrgTaskAction;
  actorAccountId: string;
  fromStatus?: string;
  toStatus?: string;
  detail?: Record<string, unknown>;
}): void {
  const createdAt = nextEventTimestamp();
  try {
    deviceDb
      .insert(orgTaskEvents)
      .values({
        eventId: `evt-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`,
        orgId: input.orgId,
        taskId: input.taskId,
        action: input.action,
        actorAccountId: input.actorAccountId,
        fromStatus: input.fromStatus ?? "",
        toStatus: input.toStatus ?? "",
        detail: JSON.stringify(input.detail ?? {}),
        createdAt,
      })
      .run();
  } catch (e) {
    logEvent({
      level: "warn",
      source: "org",
      event: "org.task.event_failed",
      message: `任务 ${input.taskId} 的审计写入失败：${e instanceof Error ? e.message : String(e)}`,
      detail: { taskId: input.taskId, action: input.action },
    });
  }
}

function scopeOf(task: TaskUnit): "public" | "department" | "project" {
  return task.projectId ? "project" : task.departmentId ? "department" : "public";
}

export function createOrgTask(req: CreateOrgTaskRequest): OrgTaskResult {
  const accountId = req.actorAccountId ?? resolveViewerAccountId();
  const scope = scopeOf(req);
  const access = assertOrgAccess({
    orgId: req.orgId,
    action: "org:write",
    accountId,
    scope,
    departmentId: req.departmentId,
    projectId: req.projectId,
  });
  if (!access.ok) return { ok: false, error: access.error };
  const description = req.description.trim();
  if (!description) return { ok: false, error: "任务描述不能为空" };

  // 指派对象必须是本组织的在册成员，否则任务建出来谁也认领不了（或指给了别的组织的人）。
  const assignee = req.assigneeAccountId?.trim() ?? "";
  if (assignee && !getActiveMember(req.orgId, assignee)) {
    return { ok: false, error: `账号 ${assignee} 不是组织 ${req.orgId} 的在册成员，不能指派` };
  }

  const taskId = `task-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  try {
    deviceDb
      .insert(orgTasks)
      .values({
        taskId,
        orgId: req.orgId,
        description,
        subtasks: JSON.stringify(req.subtasks ?? []),
        teamContext: JSON.stringify(req.teamContext ?? {}),
        status: "pending",
        createdBy: accountId,
        assigneeAccountId: assignee,
        departmentId: req.departmentId ?? "",
        projectId: req.projectId ?? "",
        conversationId: req.conversationId ?? null,
      })
      .run();
    logEvent({
      level: "info",
      source: "org",
      event: "org.task.created",
      message: `组织 ${req.orgId} 新建任务：${description.slice(0, 60)}`,
      detail: { taskId, orgId: req.orgId, createdBy: accountId },
    });
    recordTaskEvent({
      orgId: req.orgId,
      taskId,
      action: "created",
      actorAccountId: accountId,
      toStatus: "pending",
      detail: { assigneeAccountId: assignee, departmentId: req.departmentId ?? "", projectId: req.projectId ?? "" },
    });
    return { ok: true, task: deviceDb.select().from(orgTasks).where(eq(orgTasks.taskId, taskId)).get() };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

function getActiveMember(orgId: string, accountId: string): boolean {
  const access = assertOrgAccess({ orgId, accountId, action: "org:read" });
  return access.ok;
}

/** 按 ID 取任务并校验操作者对它所属组织的读写权限。 */
function loadTaskForActor(
  taskId: string,
  accountId: string,
): { ok: true; task: OrgTaskRow; privileged: boolean } | { ok: false; error: string } {
  const task = deviceDb.select().from(orgTasks).where(eq(orgTasks.taskId, taskId)).get();
  if (!task) return { ok: false, error: "任务不存在" };
  // 不带请求里的归属：member 是否能看到这个任务由成员记录决定（filterVisible 同一套规则）。
  const access = assertOrgAccess({ orgId: task.orgId, action: "org:write", accountId });
  if (!access.ok) return { ok: false, error: access.error ?? "无权访问" };
  const privileged = access.member!.role !== "member";
  if (!privileged) {
    const [visible] = filterVisible(
      [task],
      { orgId: task.orgId, accountId },
      () => scopeOf(task),
      (t) => t.createdBy,
      (t) => ({ departmentId: t.departmentId, projectId: t.projectId }),
      (t) => t.assigneeAccountId || undefined,
    );
    if (!visible) return { ok: false, error: "任务不在你的归属范围内" };
  }
  return { ok: true, task, privileged };
}

/** 认领任务：pending 可认领；已认领的只有本人能重复设置（幂等）。 */
export function claimOrgTask(input: {
  taskId: string;
  actorAccountId?: string;
}): OrgTaskResult {
  const accountId = input.actorAccountId ?? resolveViewerAccountId();
  const loaded = loadTaskForActor(input.taskId, accountId);
  if (!loaded.ok) return loaded;
  const { task, privileged } = loaded;
  // 认领只发生在 pending：越过 pending 之后状态只能靠 updateOrgTaskStatus 沿状态机走，
  // 否则认领人"再认领一次"就能把 awaiting_review / completed 打回 in_progress（终态还能复活）。
  if (task.status !== "pending") {
    if (task.assigneeAccountId === accountId) return { ok: true, task }; // 幂等：本来就是我的，不动状态
    return { ok: false, error: `任务处于 ${task.status}，无法认领` };
  }
  // 已指派给他人的待处理任务不能被别人抢走：指派是有意义的，只有本人或 admin+ 能认领。
  if (!privileged && task.assigneeAccountId && task.assigneeAccountId !== accountId) {
    return { ok: false, error: `任务已指派给 ${task.assigneeAccountId}，不能认领` };
  }
  // 条件更新：两个人同时点认领，只有一个人能改到行；另一个人拿到 0 变化后重读、报冲突。
  const claimed = deviceDb
    .update(orgTasks)
    .set({ assigneeAccountId: accountId, status: "in_progress", updatedAt: Date.now() })
    .where(
      and(
        eq(orgTasks.taskId, task.taskId),
        eq(orgTasks.status, "pending"),
        eq(orgTasks.assigneeAccountId, task.assigneeAccountId ?? ""),
      ),
    )
    .returning({ taskId: orgTasks.taskId })
    .all();
  if (claimed.length === 0) {
    return { ok: false, error: "任务刚被其他人认领或改过状态，请刷新后再试" };
  }
  logEvent({
    level: "info",
    source: "org",
    event: "org.task.claimed",
    message: `任务 ${task.taskId} 被 ${accountId} 认领`,
    detail: { taskId: task.taskId, orgId: task.orgId, accountId },
  });
  recordTaskEvent({
    orgId: task.orgId,
    taskId: task.taskId,
    action: "claimed",
    actorAccountId: accountId,
    fromStatus: "pending",
    toStatus: "in_progress",
    detail: { previousAssignee: task.assigneeAccountId || "" },
  });
  return { ok: true, task: deviceDb.select().from(orgTasks).where(eq(orgTasks.taskId, task.taskId)).get() };
}

/**
 * 改派任务：把任务交给另一个在册成员，或退回无人认领。
 *
 * 权限：任务创建者本人，或 admin+。普通成员不能改别人的任务——
 * 否则"改派"就成了绕过归属限制、把任务甩给别人的手段。
 * 条件更新按读到的认领人做 CAS：这中间有人认领了就报冲突，而不是把别人的认领覆盖掉。
 */
export function assignOrgTask(input: {
  taskId: string;
  assigneeAccountId?: string;
  actorAccountId?: string;
}): OrgTaskResult {
  const accountId = input.actorAccountId ?? resolveViewerAccountId();
  const loaded = loadTaskForActor(input.taskId, accountId);
  if (!loaded.ok) return loaded;
  const { task, privileged } = loaded;
  if (!privileged && task.createdBy !== accountId) {
    return { ok: false, error: "只有任务创建者或管理员能改派" };
  }
  if (isOrgTaskTerminal(task.status)) {
    return { ok: false, error: `任务已处于终态 ${task.status}，不能改派` };
  }
  const next = (input.assigneeAccountId ?? "").trim();
  if (next && !getActiveMember(task.orgId, next)) {
    return { ok: false, error: `账号 ${next} 不是组织 ${task.orgId} 的在册成员，不能改派` };
  }
  const changed = deviceDb
    .update(orgTasks)
    .set({ assigneeAccountId: next, updatedAt: Date.now() })
    .where(
      and(
        eq(orgTasks.taskId, task.taskId),
        eq(orgTasks.assigneeAccountId, task.assigneeAccountId ?? ""),
      ),
    )
    .returning({ taskId: orgTasks.taskId })
    .all();
  if (changed.length === 0) {
    return { ok: false, error: "任务刚被其他人认领或改派，请刷新后再试" };
  }
  recordTaskEvent({
    orgId: task.orgId,
    taskId: task.taskId,
    action: "assigned",
    actorAccountId: accountId,
    fromStatus: task.status,
    toStatus: task.status,
    detail: { previousAssignee: task.assigneeAccountId || "", assigneeAccountId: next },
  });
  logEvent({
    level: "info",
    source: "org",
    event: "org.task.assigned",
    message: `任务 ${task.taskId} 改派：${task.assigneeAccountId || "(无人)"} → ${next || "(无人)"}`,
    detail: { taskId: task.taskId, orgId: task.orgId, accountId },
  });
  return { ok: true, task: deviceDb.select().from(orgTasks).where(eq(orgTasks.taskId, task.taskId)).get() };
}

/** 流转状态：认领人或 admin+ 可操作，且只能沿状态机走。completed / failed 为终态。 */
export function updateOrgTaskStatus(input: {
  taskId: string;
  status: OrgTaskStatus;
  actorAccountId?: string;
  teamContext?: Record<string, unknown>;
}): OrgTaskResult {
  if (!isOrgTaskStatus(input.status)) {
    return { ok: false, error: `非法状态：${String(input.status)}（可选 ${ORG_TASK_STATUSES.join(" / ")}）` };
  }
  const accountId = input.actorAccountId ?? resolveViewerAccountId();
  const loaded = loadTaskForActor(input.taskId, accountId);
  if (!loaded.ok) return loaded;
  const { task, privileged } = loaded;
  if (!privileged && task.assigneeAccountId !== accountId) {
    return { ok: false, error: "只有认领人或管理员能变更任务状态" };
  }
  if (isOrgTaskTerminal(task.status)) {
    return { ok: false, error: `任务已处于终态 ${task.status}` };
  }
  if (!canTransitionOrgTask(task.status, input.status)) {
    return {
      ok: false,
      error: `任务不能从 ${task.status} 直接变为 ${input.status}（可选：${nextOrgTaskStatuses(task.status).join(" / ") || "无"}；待处理任务需先认领）`,
    };
  }
  let mergedContext = task.teamContext;
  if (input.teamContext) {
    try {
      const previous = JSON.parse(task.teamContext || "{}") as Record<string, unknown>;
      mergedContext = JSON.stringify({ ...previous, ...input.teamContext });
    } catch {
      mergedContext = JSON.stringify(input.teamContext);
    }
  }
  // 条件更新按"读到的旧状态"做 CAS：两个人同时推进同一任务时，后者拿到 0 变化后报冲突，
  // 而不是把前者的结果静默覆盖掉（实时协作里这是最容易丢更新的一处）。
  const changed = deviceDb
    .update(orgTasks)
    .set({
      status: input.status,
      teamContext: mergedContext,
      updatedAt: Date.now(),
    })
    .where(and(eq(orgTasks.taskId, task.taskId), eq(orgTasks.status, task.status)))
    .returning({ taskId: orgTasks.taskId })
    .all();
  if (changed.length === 0) {
    const fresh = deviceDb.select().from(orgTasks).where(eq(orgTasks.taskId, task.taskId)).get();
    return {
      ok: false,
      error: `任务状态刚被更新为 ${fresh?.status ?? "未知"}，请刷新后再操作`,
      task: fresh,
    };
  }
  logEvent({
    level: "info",
    source: "org",
    event: "org.task.status_changed",
    message: `任务 ${task.taskId}：${task.status} → ${input.status}`,
    detail: { taskId: task.taskId, orgId: task.orgId, accountId },
  });
  recordTaskEvent({
    orgId: task.orgId,
    taskId: task.taskId,
    action: "status_changed",
    actorAccountId: accountId,
    fromStatus: task.status,
    toStatus: input.status,
    detail: { teamContextChanged: Boolean(input.teamContext) },
  });
  return { ok: true, task: deviceDb.select().from(orgTasks).where(eq(orgTasks.taskId, task.taskId)).get() };
}

/** 列出组织任务：非成员返回空，member 按成员记录过滤；status / 归属只做缩小。 */
export function listOrgTasks(input: {
  orgId: string;
  status?: OrgTaskStatus;
  departmentId?: string;
  projectId?: string;
  actorAccountId?: string;
}): OrgTaskRow[] {
  const accountId = input.actorAccountId ?? resolveViewerAccountId();
  const rows = deviceDb.select().from(orgTasks).where(eq(orgTasks.orgId, input.orgId)).all();
  const visible = filterVisible(
    rows,
    {
      orgId: input.orgId,
      departmentId: input.departmentId,
      projectId: input.projectId,
      accountId,
    },
    scopeOf,
    (r) => r.createdBy,
    (r) => ({ departmentId: r.departmentId, projectId: r.projectId }),
    (r) => r.assigneeAccountId || undefined,
  );
  return visible
    .filter((r) => {
      // 状态是硬过滤；归属范围过滤在 filterVisible 里已做，这里不再用"自己的任务"绕过状态。
      if (input.status && r.status !== input.status) return false;
      return true;
    })
    .sort((a, b) => (b.updatedAt ?? 0) - (a.updatedAt ?? 0));
}

/**
 * 任务变更记录：审计的主体是"这个人能不能看这个任务"，
 * 所以可见性复用 loadTaskForActor，不另写一套过滤规则（否则迟早和读路径分叉）。
 * orgId 维度只能由 admin+ 查，member 必须指定具体 taskId。
 */
export function listOrgTaskEvents(input: {
  orgId: string;
  taskId?: string;
  limit?: number;
  actorAccountId?: string;
}): { ok: boolean; events?: OrgTaskEventRow[]; error?: string } {
  const accountId = input.actorAccountId ?? resolveViewerAccountId();
  const limit = Math.min(Math.max(input.limit ?? 50, 1), 200);
  const taskId = input.taskId?.trim() ?? "";
  if (taskId) {
    const loaded = loadTaskForActor(taskId, accountId);
    if (!loaded.ok) return { ok: false, error: loaded.error };
    const events = deviceDb
      .select()
      .from(orgTaskEvents)
      .where(eq(orgTaskEvents.taskId, taskId))
      .orderBy(desc(orgTaskEvents.createdAt), desc(sql`rowid`))
      .limit(limit)
      .all();
    return { ok: true, events };
  }
  const access = assertOrgAccess({ orgId: input.orgId, action: "org:read", accountId });
  if (!access.ok) return { ok: false, error: access.error };
  if (access.member!.role === "member") {
    return { ok: false, error: "普通成员只能查自己可见任务的记录，请指定 taskId" };
  }
  const events = deviceDb
    .select()
    .from(orgTaskEvents)
    .where(eq(orgTaskEvents.orgId, input.orgId))
    .orderBy(desc(orgTaskEvents.createdAt), desc(sql`rowid`))
    .limit(limit)
    .all();
  return { ok: true, events };
}

/**
 * 审计保留期：默认留 90 天，每个任务最多留最近 200 条。
 *
 * 只增不删的表迟早会把设备库撑大（任务流转每推进一次就一条，跨机成员频繁认领时更快）。
 * 两个维度一起用：按时间清掉没人再看的旧记录，按任务清掉"刷屏"的历史，
 * 保证列表里永远能看到最近发生了什么，而不是被一条高产任务的流水挤满。
 */
export const ORG_TASK_EVENTS_RETENTION_DAYS = 90;
export const ORG_TASK_EVENTS_MAX_PER_TASK = 200;

/** 清理任务审计。返回删掉的条数，便于日志与测试断言。 */
export function pruneOrgTaskEvents(
  input: { retentionDays?: number; maxPerTask?: number; now?: number } = {},
): { aged: number; overflow: number } {
  const retentionDays = Math.max(1, Math.floor(input.retentionDays ?? ORG_TASK_EVENTS_RETENTION_DAYS));
  const maxPerTask = Math.max(10, Math.floor(input.maxPerTask ?? ORG_TASK_EVENTS_MAX_PER_TASK));
  const now = input.now ?? Date.now();
  const cutoff = now - retentionDays * 24 * 60 * 60 * 1000;

  // drizzle 的 .run() 在 bun-sqlite 下返回 void，拿不到 changes：
  // 用"删前后各数一次"来统计，避免依赖驱动返回值。
  const countAll = (): number =>
    Number(deviceDb.select({ n: sql<number>`count(*)` }).from(orgTaskEvents).get()?.n ?? 0);

  const before = countAll();
  try {
    deviceDb.delete(orgTaskEvents).where(lt(orgTaskEvents.createdAt, cutoff)).run();
  } catch (e) {
    logEvent({
      level: "warn",
      source: "org",
      event: "org.task.events_prune_failed",
      message: `按时间清理任务审计失败：${e instanceof Error ? e.message : String(e)}`,
    });
  }
  const afterAged = countAll();
  const agedCount = Math.max(0, before - afterAged);

  try {
    // 窗口函数按任务分组取最近 N 条，其余删掉（rowid 兜住同毫秒写入的顺序）。
    deviceDb.run(sql`
      DELETE FROM org_task_events
      WHERE event_id IN (
        SELECT event_id FROM (
          SELECT event_id, ROW_NUMBER() OVER (
            PARTITION BY task_id ORDER BY created_at DESC, rowid DESC
          ) AS rn
          FROM org_task_events
        )
        WHERE rn > ${maxPerTask}
      )
    `);
  } catch (e) {
    logEvent({
      level: "warn",
      source: "org",
      event: "org.task.events_prune_failed",
      message: `按任务清理任务审计失败：${e instanceof Error ? e.message : String(e)}`,
    });
  }
  const afterOverflow = countAll();
  const overflowCount = Math.max(0, afterAged - afterOverflow);

  if (agedCount + overflowCount > 0) {
    logEvent({
      level: "info",
      source: "org",
      event: "org.task.events_pruned",
      message: `任务审计清理：过期 ${agedCount} 条，超量 ${overflowCount} 条（保留 ${retentionDays} 天 / 每任务 ${maxPerTask} 条）`,
    });
  }
  return { aged: agedCount, overflow: overflowCount };
}

/** 按 conversationId 取关联任务（Agent 执行时把任务结果写回）。 */
export function listOrgTasksByConversation(conversationId: number): OrgTaskRow[] {
  const accountId = resolveViewerAccountId();
  const rows = deviceDb
    .select()
    .from(orgTasks)
    .where(eq(orgTasks.conversationId, conversationId))
    .all();
  return rows.filter((r) => {
    const check = assertOrgAccess({ orgId: r.orgId, action: "org:read", accountId });
    return check.ok && (r.createdBy === accountId || r.assigneeAccountId === accountId || check.member!.role !== "member");
  });
}
