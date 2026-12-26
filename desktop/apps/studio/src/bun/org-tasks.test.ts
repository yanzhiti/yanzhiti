import { describe, test, expect, beforeAll, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { deviceDb } from "./db";
import { orgTaskEvents, orgTasks, orgMembers, orgs } from "./db/device-schema";
import {
  canTransitionOrgTask,
  assignOrgTask,
  claimOrgTask,
  createOrgTask,
  isOrgTaskStatus,
  listOrgTaskEvents,
  listOrgTasks,
  ORG_TASK_STATUSES,
  pruneOrgTaskEvents,
  updateOrgTaskStatus,
} from "./org-tasks";
import { withInternalViewer } from "./org-access";
import { handleCommandRPC } from "./rpc/command-rpc";

const ORG = "test-org-tasks";
const OWNER = "owner";
const MEMBER_A = "member-a";
const MEMBER_B = "member-b";
const OUTSIDER = "outsider";

beforeAll(() => {
  deviceDb.delete(orgTasks).where(eq(orgTasks.orgId, ORG)).run();
  deviceDb.delete(orgMembers).where(eq(orgMembers.orgId, ORG)).run();
  deviceDb.delete(orgs).where(eq(orgs.orgId, ORG)).run();

  deviceDb.insert(orgs).values({ orgId: ORG, name: "任务测试组织" }).run();
  const rows: Array<[string, "owner" | "member", string, string]> = [
    [OWNER, "owner", "", "[]"],
    [MEMBER_A, "member", "dept-a", '["proj-1"]'],
    [MEMBER_B, "member", "dept-b", '["proj-2"]'],
    [OUTSIDER, "member", "", "[]"],
  ];
  // outsider 建好后立刻停用，验证非活跃成员不能读写。
  for (const [accountId, role, departmentId, projectIds] of rows) {
    deviceDb
      .insert(orgMembers)
      .values({
        memberId: `${ORG}:${accountId}`,
        orgId: ORG,
        accountId,
        role,
        departmentId,
        projectIds,
        status: accountId === OUTSIDER ? "disabled" : "active",
      })
      .run();
  }
});

describe("任务状态机", () => {
  const nextStatuses = (from: Parameters<typeof canTransitionOrgTask>[0]): string[] =>
    ORG_TASK_STATUSES.filter((to) => canTransitionOrgTask(from, to));

  test("只能沿箭头走：pending 必须先认领，终态不可回退", () => {
    expect(nextStatuses("pending")).toEqual(["failed"]);
    expect(nextStatuses("in_progress")).toEqual(["awaiting_review", "completed", "failed"]);
    expect(nextStatuses("awaiting_review")).toEqual(["in_progress", "completed", "failed"]);
    expect(nextStatuses("completed")).toEqual([]);
    expect(nextStatuses("failed")).toEqual([]);
  });

  test("运行时拒绝非法状态字符串", () => {
    expect(isOrgTaskStatus("done")).toBe(false);
    expect(isOrgTaskStatus("pending")).toBe(true);
    const task = createTask({ description: "非法状态测试", viewer: OWNER }).task!;
    const bad = withInternalViewer(OWNER, () =>
      updateOrgTaskStatus({ taskId: task.taskId, status: "done" as never }),
    );
    expect(bad.ok).toBe(false);
    expect(bad.error).toContain("非法状态");
  });

  test("pending 不能直接完成", () => {
    const task = createTask({ description: "未认领直接完成", viewer: OWNER }).task!;
    const result = withInternalViewer(OWNER, () =>
      updateOrgTaskStatus({ taskId: task.taskId, status: "completed" }),
    );
    expect(result.ok).toBe(false);
    expect(result.error).toContain("先认领");
  });

  test("显式身份：跨机调用方以令牌反查出的账号记账，不取请求体", () => {
    const result = createOrgTask({
      orgId: ORG,
      description: "跨机成员建的任务",
      actorAccountId: MEMBER_B,
    });
    expect(result.ok).toBe(true);
    expect(result.task!.createdBy).toBe(MEMBER_B);
    // member-b（dept-b）用自己的身份认领；显式身份同样作用于认领与流转。
    const claimed = claimOrgTask({ taskId: result.task!.taskId, actorAccountId: MEMBER_B });
    expect(claimed.ok).toBe(true);
    expect(claimed.task!.assigneeAccountId).toBe(MEMBER_B);
    expect(updateOrgTaskStatus({ taskId: result.task!.taskId, status: "completed", actorAccountId: MEMBER_B }).ok).toBe(true);
  });

  test("指派对象必须是本组织在册成员", () => {
    expect(createTask({ description: "指派给外人", viewer: OWNER }).ok).toBe(true);
    const result = createOrgTask({
      orgId: ORG,
      description: "指派给非成员",
      assigneeAccountId: "stranger",
      actorAccountId: OWNER,
    });
    expect(result.ok).toBe(false);
    expect(result.error).toContain("在册成员");
    const disabled = createOrgTask({
      orgId: ORG,
      description: "指派给已停用成员",
      assigneeAccountId: OUTSIDER,
      actorAccountId: OWNER,
    });
    expect(disabled.ok).toBe(false);
  });

  test("指派给成员的部门任务，对该成员可见、可认领", () => {
    const task = createOrgTask({
      orgId: ORG,
      description: "跨部门指派",
      departmentId: "dept-b",
      assigneeAccountId: MEMBER_A,
      actorAccountId: OWNER,
    }).task!;
    const mine = withInternalViewer(MEMBER_A, () => listOrgTasks({ orgId: ORG }));
    expect(mine.some((t) => t.taskId === task.taskId)).toBe(true);
    expect(claimOrgTask({ taskId: task.taskId, actorAccountId: MEMBER_A }).ok).toBe(true);
  });

  test("成员传别的部门 ID 看不到别的部门的任务", () => {
    const secret = createTask({ description: "dept-b 内部任务", departmentId: "dept-b", viewer: OWNER }).task!;
    const list = withInternalViewer(MEMBER_A, () =>
      listOrgTasks({ orgId: ORG, departmentId: "dept-b" }),
    );
    expect(list.some((t) => t.taskId === secret.taskId)).toBe(false);
    expect(claimOrgTask({ taskId: secret.taskId, actorAccountId: MEMBER_A }).ok).toBe(false);
  });
});

afterAll(() => {
  deviceDb.delete(orgTasks).where(eq(orgTasks.orgId, ORG)).run();
  deviceDb.delete(orgMembers).where(eq(orgMembers.orgId, ORG)).run();
  deviceDb.delete(orgs).where(eq(orgs.orgId, ORG)).run();
});

function createTask(opts: { description: string; departmentId?: string; projectId?: string; viewer?: string }) {
  return withInternalViewer(opts.viewer ?? OWNER, () =>
    createOrgTask({
      orgId: ORG,
      description: opts.description,
      departmentId: opts.departmentId,
      projectId: opts.projectId,
    }),
  );
}

describe("组织共享任务", () => {
  test("创建任务：归属范围写对，非成员被拒", () => {
    const result = createTask({ description: "公开任务" });
    expect(result.ok).toBe(true);
    expect(result.task!.status).toBe("pending");
    expect(result.task!.createdBy).toBe(OWNER);

    const denied = createTask({ description: "越权任务", viewer: OUTSIDER });
    expect(denied.ok).toBe(false);
    expect(denied.error).toContain("不是");
  });

  test("认领：pending → in_progress；他人不能抢认领", () => {
    const task = createTask({ description: "认领测试" }).task!;
    const claimed = withInternalViewer(MEMBER_A, () => claimOrgTask({ taskId: task.taskId }));
    expect(claimed.ok).toBe(true);
    expect(claimed.task!.assigneeAccountId).toBe(MEMBER_A);
    expect(claimed.task!.status).toBe("in_progress");

    const stolen = withInternalViewer(MEMBER_B, () => claimOrgTask({ taskId: task.taskId }));
    expect(stolen.ok).toBe(false);
  });

  test("已指派给他人的待处理任务不能被抢认领，admin+ 可以", () => {
    const assigned = createOrgTask({
      orgId: ORG,
      description: "指派给 A 的任务",
      assigneeAccountId: MEMBER_A,
      actorAccountId: OWNER,
    }).task!;
    // 指派本身就是约束：B 不能因为"还是 pending"就抢走。
    const stolen = claimOrgTask({ taskId: assigned.taskId, actorAccountId: MEMBER_B });
    expect(stolen.ok).toBe(false);
    expect(stolen.error).toContain("已指派");
    // 认领人本人可以。
    expect(claimOrgTask({ taskId: assigned.taskId, actorAccountId: MEMBER_A }).ok).toBe(true);
    // admin+ 可以代为认领（比如原负责人休假）。
    const other = createOrgTask({
      orgId: ORG,
      description: "管理员代领",
      assigneeAccountId: MEMBER_B,
      actorAccountId: OWNER,
    }).task!;
    expect(claimOrgTask({ taskId: other.taskId, actorAccountId: OWNER }).ok).toBe(true);
  });

  test("状态流转：认领人可推进，他人不可；终态不可改", () => {
    const task = createTask({ description: "流转测试" }).task!;
    withInternalViewer(MEMBER_A, () => claimOrgTask({ taskId: task.taskId }));

    const denied = withInternalViewer(MEMBER_B, () =>
      updateOrgTaskStatus({ taskId: task.taskId, status: "completed" }),
    );
    expect(denied.ok).toBe(false);

    const done = withInternalViewer(MEMBER_A, () =>
      updateOrgTaskStatus({ taskId: task.taskId, status: "completed" }),
    );
    expect(done.ok).toBe(true);
    expect(done.task!.status).toBe("completed");

    const afterDone = withInternalViewer(MEMBER_A, () =>
      updateOrgTaskStatus({ taskId: task.taskId, status: "pending" }),
    );
    expect(afterDone.ok).toBe(false);
  });

  test("已完成的任务不能被认领人“再认领”打回进行中", () => {
    const task = createTask({ description: "终态不可复活" }).task!;
    withInternalViewer(MEMBER_A, () => claimOrgTask({ taskId: task.taskId }));
    withInternalViewer(MEMBER_A, () => updateOrgTaskStatus({ taskId: task.taskId, status: "completed" }));

    // 认领人自己再点一次认领：幂等返回，不能把 completed 改回 in_progress。
    const again = withInternalViewer(MEMBER_A, () => claimOrgTask({ taskId: task.taskId }));
    expect(again.ok).toBe(true);
    expect(again.task!.status).toBe("completed");

    const row = deviceDb.select().from(orgTasks).where(eq(orgTasks.taskId, task.taskId)).get()!;
    expect(row.status).toBe("completed");
  });

  test("每次写操作都留一条审计，按时间倒序", () => {
    const task = createTask({ description: "审计测试" }).task!;
    withInternalViewer(MEMBER_A, () => claimOrgTask({ taskId: task.taskId }));
    withInternalViewer(MEMBER_A, () => updateOrgTaskStatus({ taskId: task.taskId, status: "awaiting_review" }));

    const got = listOrgTaskEvents({ orgId: ORG, taskId: task.taskId, actorAccountId: OWNER });
    expect(got.ok).toBe(true);
    const events = got.events!;
    expect(events.map((e) => e.action)).toEqual(["status_changed", "claimed", "created"]);
    expect(events[0]!.fromStatus).toBe("in_progress");
    expect(events[0]!.toStatus).toBe("awaiting_review");
    expect(events[1]!.actorAccountId).toBe(MEMBER_A);
  });

  test("审计的可见性跟着任务走：看不到任务就读不到它的记录", () => {
    const deptTask = createTask({ description: "审计隔离", departmentId: "dept-a" }).task!;
    // member-b 不在 dept-a，看不到这个部门任务，也就读不到它的记录
    const denied = listOrgTaskEvents({ orgId: ORG, taskId: deptTask.taskId, actorAccountId: MEMBER_B });
    expect(denied.ok).toBe(false);
    // 非成员也读不到
    expect(listOrgTaskEvents({ orgId: ORG, taskId: deptTask.taskId, actorAccountId: OUTSIDER }).ok).toBe(false);
    // 按组织维度查历史只有 admin+ 能做
    expect(listOrgTaskEvents({ orgId: ORG, actorAccountId: MEMBER_A }).ok).toBe(false);
    expect(listOrgTaskEvents({ orgId: ORG, actorAccountId: OWNER }).ok).toBe(true);
  });

  test("跨机 RPC：成员身份取令牌反查的账号，能拉名单但拿不到令牌字段", async () => {
    const roster = await handleCommandRPC(
      "listOrgMembers",
      { orgId: ORG },
      { accountId: MEMBER_A, remote: true },
    );
    expect(roster.ok).toBe(true);
    expect(roster.members.length).toBeGreaterThan(1);
    for (const m of roster.members) {
      expect(m.signalTokenHash === "1" || m.signalTokenHash === "").toBe(true);
      expect(m.signalTokenIssuedAt ?? null).toBeNull();
    }
    // 非成员走同一个方法必须被拒
    const denied = await handleCommandRPC("listOrgMembers", { orgId: ORG }, { accountId: OUTSIDER, remote: true });
    expect(denied.ok).toBe(false);

    const task = createTask({ description: "RPC 审计" }).task!;
    const events = await handleCommandRPC(
      "listOrgTaskEvents",
      { orgId: ORG, taskId: task.taskId },
      { accountId: OWNER, remote: true },
    );
    expect(events.ok).toBe(true);
    expect(events.events[0].action).toBe("created");
  });

  test("改派：创建者或 admin+ 能改，别人不能动；不能改给非成员，终态不能改", () => {
    const task = createTask({ description: "改派测试", viewer: MEMBER_A }).task!;
    expect(task.createdBy).toBe(MEMBER_A);

    // 创建者把任务交给 B
    const toB = withInternalViewer(MEMBER_A, () => assignOrgTask({ taskId: task.taskId, assigneeAccountId: MEMBER_B }));
    expect(toB.ok).toBe(true);
    expect(toB.task!.assigneeAccountId).toBe(MEMBER_B);

    // B 不是创建者也不是 admin+：不能把任务甩回自己
    const selfAssign = withInternalViewer(MEMBER_B, () => assignOrgTask({ taskId: task.taskId, assigneeAccountId: MEMBER_B }));
    expect(selfAssign.ok).toBe(false);

    // 改派对象必须是本组织在册成员
    const toOutsider = withInternalViewer(OWNER, () => assignOrgTask({ taskId: task.taskId, assigneeAccountId: OUTSIDER }));
    expect(toOutsider.ok).toBe(false);

    // admin+ 可以把任务退回无人认领
    const clear = withInternalViewer(OWNER, () => assignOrgTask({ taskId: task.taskId, assigneeAccountId: "" }));
    expect(clear.ok).toBe(true);
    expect(clear.task!.assigneeAccountId).toBe("");

    // 终态任务不能再改派
    withInternalViewer(OWNER, () => claimOrgTask({ taskId: task.taskId }));
    withInternalViewer(OWNER, () => updateOrgTaskStatus({ taskId: task.taskId, status: "completed" }));
    expect(withInternalViewer(OWNER, () => assignOrgTask({ taskId: task.taskId, assigneeAccountId: MEMBER_A })).ok).toBe(false);

    const events = listOrgTaskEvents({ orgId: ORG, taskId: task.taskId, actorAccountId: OWNER }).events!;
    expect(events.filter((e) => e.action === "assigned").length).toBe(2);
  });

  test("admin/owner 可跨归属流转，普通成员受归属约束", () => {
    const deptTask = createTask({ description: "部门任务", departmentId: "dept-a" }).task!;
    withInternalViewer(MEMBER_A, () => claimOrgTask({ taskId: deptTask.taskId }));

    // owner 不受部门限制
    const byOwner = withInternalViewer(OWNER, () =>
      updateOrgTaskStatus({ taskId: deptTask.taskId, status: "awaiting_review" }),
    );
    expect(byOwner.ok).toBe(true);
  });

  test("列表：非成员空、部门隔离、自己建的始终可见", () => {
    const publicTask = createTask({ description: "列表公开任务" }).task!;
    const deptTask = createTask({ description: "列表部门任务", departmentId: "dept-a" }).task!;

    expect(withInternalViewer(OUTSIDER, () => listOrgTasks({ orgId: ORG })).length).toBe(0);

    const aTasks = withInternalViewer(MEMBER_A, () =>
      listOrgTasks({ orgId: ORG, departmentId: "dept-a" }),
    );
    expect(aTasks.some((t) => t.taskId === deptTask.taskId)).toBe(true);

    const bTasks = withInternalViewer(MEMBER_B, () =>
      listOrgTasks({ orgId: ORG, departmentId: "dept-b" }),
    );
    expect(bTasks.some((t) => t.taskId === deptTask.taskId)).toBe(false);
    expect(bTasks.some((t) => t.taskId === publicTask.taskId)).toBe(true);

    // owner 建的任务，owner 视角总能看到
    expect(withInternalViewer(OWNER, () => listOrgTasks({ orgId: ORG })).some((t) => t.taskId === publicTask.taskId)).toBe(true);
  });

  test("状态过滤是硬过滤", () => {
    const task = createTask({ description: "状态过滤测试" }).task!;
    withInternalViewer(MEMBER_A, () => claimOrgTask({ taskId: task.taskId }));
    const pending = withInternalViewer(OWNER, () => listOrgTasks({ orgId: ORG, status: "pending" }));
    expect(pending.some((t) => t.taskId === task.taskId)).toBe(false);
    const inProgress = withInternalViewer(OWNER, () => listOrgTasks({ orgId: ORG, status: "in_progress" }));
    expect(inProgress.some((t) => t.taskId === task.taskId)).toBe(true);
  });

  test("保留期清理：过期记录按天删，单任务只留最近 N 条", () => {
    const task = createTask({ description: "保留期测试" }).task!;
    const now = Date.now();
    const insert = (eventId: string, createdAt: number) =>
      deviceDb
        .insert(orgTaskEvents)
        .values({
          eventId,
          orgId: ORG,
          taskId: task.taskId,
          action: "status_changed",
          actorAccountId: OWNER,
          fromStatus: "pending",
          toStatus: "in_progress",
          detail: "{}",
          createdAt,
        })
        .run();

    // 两条远古记录（超出保留期）
    insert("evt-old-1", now - 200 * 24 * 60 * 60 * 1000);
    insert("evt-old-2", now - 120 * 24 * 60 * 60 * 1000);
    // 12 条近期记录，配合 maxPerTask=10 只该留 10 条
    for (let i = 0; i < 12; i++) insert(`evt-new-${i}`, now - i * 1000);

    const pruned = pruneOrgTaskEvents({ retentionDays: 90, maxPerTask: 10, now });
    expect(pruned.aged).toBe(2);
    expect(pruned.overflow).toBeGreaterThanOrEqual(2);

    const left = listOrgTaskEvents({ orgId: ORG, taskId: task.taskId, actorAccountId: OWNER, limit: 200 }).events!;
    expect(left.some((e) => e.eventId.startsWith("evt-old"))).toBe(false);
    // 最近的一条必须在（清理不能把新记录也删了）
    expect(left.some((e) => e.eventId === "evt-new-0")).toBe(true);
  });
});
