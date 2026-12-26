import { describe, test, expect, beforeAll, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { deviceDb } from "./db";
import {
  orgMembers,
  orgs,
  orgTasks,
  orgUnits,
  type OrgMemberRow,
} from "./db/device-schema";
import {
  addOrgMember,
  assertOrgAccess,
  createOrg,
  createOrgUnit,
  ensureOrgForLegacyData,
  filterVisible,
  isOrgRegistered,
  listMyOrgs,
  listOrgMembers,
  listOrgUnits,
  removeOrgMember,
  leaveOrg,
  setOrgMemberStatus,
  validateOrgId,
  withInternalViewer,
} from "./org-access";
import { onOrgIdentityRevoked } from "./org-revoke-events";
import { ORG_SIGNAL_TOKEN_TTL_MS } from "../shared/org-signal-token-ttl";
import { claimOrgTask, createOrgTask, listOrgTaskEvents } from "./org-tasks";

const ORG = "test-org-access";
const LEGACY_ORG = "test-org-access-legacy";
const OWNER = "owner-account";
const ADMIN = "admin-account";
const MEMBER_A = "member-a";
const MEMBER_B = "member-b";
const OUTSIDER = "outsider-account";

/** 直接写库建成员，绕过被测函数（夹具不能用被测逻辑）。 */
function insertMember(accountId: string, role: OrgMemberRow["role"], dept = "", projects: string[] = []): void {
  deviceDb
    .insert(orgMembers)
    .values({
      memberId: `${ORG}:${accountId}`,
      orgId: ORG,
      accountId,
      role,
      departmentId: dept,
      projectIds: JSON.stringify(projects),
    })
    .onConflictDoUpdate({
      target: orgMembers.memberId,
      set: { role, departmentId: dept, projectIds: JSON.stringify(projects), status: "active" },
    })
    .run();
}

beforeAll(() => {
  deviceDb.delete(orgMembers).where(eq(orgMembers.orgId, ORG)).run();
  deviceDb.delete(orgUnits).where(eq(orgUnits.orgId, ORG)).run();
  deviceDb.delete(orgs).where(eq(orgs.orgId, ORG)).run();
  deviceDb.delete(orgMembers).where(eq(orgMembers.orgId, LEGACY_ORG)).run();
  deviceDb.delete(orgs).where(eq(orgs.orgId, LEGACY_ORG)).run();

  deviceDb.insert(orgs).values({ orgId: ORG, name: "权限测试组织", source: "local" }).run();
  insertMember(OWNER, "owner");
  insertMember(ADMIN, "admin", "dept-a");
  insertMember(MEMBER_A, "member", "dept-a", ["proj-1"]);
  insertMember(MEMBER_B, "member", "dept-b", ["proj-2"]);
});

afterAll(() => {
  deviceDb.delete(orgMembers).where(eq(orgMembers.orgId, ORG)).run();
  deviceDb.delete(orgUnits).where(eq(orgUnits.orgId, ORG)).run();
  deviceDb.delete(orgs).where(eq(orgs.orgId, ORG)).run();
  deviceDb.delete(orgMembers).where(eq(orgMembers.orgId, LEGACY_ORG)).run();
  deviceDb.delete(orgs).where(eq(orgs.orgId, LEGACY_ORG)).run();
});

describe("组织角色门禁（fail-closed）", () => {
  test("未登记组织一律拒绝", () => {
    const check = assertOrgAccess({ orgId: "never-registered", action: "org:read", accountId: OWNER });
    expect(check.ok).toBe(false);
    expect(check.error).toContain("未登记");
  });

  test("非成员一律拒绝", () => {
    const check = assertOrgAccess({ orgId: ORG, action: "org:read", accountId: OUTSIDER });
    expect(check.ok).toBe(false);
    expect(check.error).toContain("不是");
  });

  test("角色层级：owner > admin > member", () => {
    expect(assertOrgAccess({ orgId: ORG, action: "org:owner", accountId: OWNER }).ok).toBe(true);
    expect(assertOrgAccess({ orgId: ORG, action: "org:owner", accountId: ADMIN }).ok).toBe(false);
    expect(assertOrgAccess({ orgId: ORG, action: "org:manage", accountId: ADMIN }).ok).toBe(true);
    expect(assertOrgAccess({ orgId: ORG, action: "org:manage", accountId: MEMBER_A }).ok).toBe(false);
    expect(assertOrgAccess({ orgId: ORG, action: "org:write", accountId: MEMBER_A }).ok).toBe(true);
  });

  test("member 的部门/项目归属不匹配时拒绝（owner/admin 不受限）", () => {
    const deptScope = { orgId: ORG, action: "org:write" as const, scope: "department" as const, departmentId: "dept-b" };
    expect(assertOrgAccess({ ...deptScope, accountId: MEMBER_A }).ok).toBe(false);
    expect(assertOrgAccess({ ...deptScope, accountId: ADMIN }).ok).toBe(true);

    const projScope = { orgId: ORG, action: "org:write" as const, scope: "project" as const, projectId: "proj-2" };
    expect(assertOrgAccess({ ...projScope, accountId: MEMBER_A }).ok).toBe(false);
    expect(assertOrgAccess({ ...projScope, accountId: OWNER }).ok).toBe(true);
  });

  test("没有项目归属的成员不能写任何项目（读路径本来就看不到）", () => {
    // MEMBER_B 的 projectIds 为空：空集合不能被当成"属于所有项目"。
    insertMember(MEMBER_B, "member", "dept-b", []);
    const projScope = { orgId: ORG, action: "org:write" as const, scope: "project" as const, projectId: "proj-1" };
    const denied = assertOrgAccess({ ...projScope, accountId: MEMBER_B });
    expect(denied.ok).toBe(false);
    expect(denied.error).toContain("项目归属");
    // 写路径与读路径结论必须一致，否则会出现"能写不能读"的幽灵行。
    const visible = filterVisible(
      [{ projectId: "proj-1", createdBy: "someone" }],
      { orgId: ORG, accountId: MEMBER_B },
      () => "project",
      (r) => r.createdBy,
      (r) => ({ projectId: r.projectId }),
    );
    expect(visible.length).toBe(0);
  });

  test("停用成员立即失去权限", () => {
    insertMember(MEMBER_B, "member", "dept-b", []);
    expect(setOrgMemberStatus({ orgId: ORG, accountId: MEMBER_B, status: "disabled", actorAccountId: OWNER }).ok).toBe(true);
    expect(assertOrgAccess({ orgId: ORG, action: "org:read", accountId: MEMBER_B }).ok).toBe(false);
    expect(setOrgMemberStatus({ orgId: ORG, accountId: MEMBER_B, status: "active", actorAccountId: OWNER }).ok).toBe(true);
  });

  test("不能停用自己", () => {
    const result = setOrgMemberStatus({ orgId: ORG, accountId: OWNER, status: "disabled", actorAccountId: OWNER });
    expect(result.ok).toBe(false);
    expect(result.error).toContain("自己");
  });
});

describe("组织管理 API", () => {
  test("createOrg 幂等：重复创建报错而不是改角色", () => {
    const result = createOrg({ orgId: ORG, name: "改名尝试", accountId: OWNER });
    expect(result.ok).toBe(false);
    expect(result.error).toContain("已存在");
  });

  test("admin 不能授予 owner 角色", () => {
    const result = addOrgMember({
      orgId: ORG,
      accountId: "new-owner",
      role: "owner",
      actorAccountId: ADMIN,
    });
    expect(result.ok).toBe(false);
    expect(result.error).toContain("owner");
  });

  test("owner 能加成员并能列出", () => {
    const added = addOrgMember({
      orgId: ORG,
      accountId: "new-member",
      role: "member",
      departmentId: "dept-a",
      actorAccountId: OWNER,
    });
    expect(added.ok).toBe(true);
    const listed = listOrgMembers(ORG, OWNER);
    expect(listed.ok).toBe(true);
    expect(listed.members!.some((m) => m.accountId === "new-member")).toBe(true);
  });

  test("普通成员能看到名单，但看不到令牌字段", () => {
    const listed = listOrgMembers(ORG, MEMBER_A);
    expect(listed.ok).toBe(true);
    // 名单对成员可见（协作要知道队友是谁），不止自己一行。
    expect(listed.members!.length).toBeGreaterThan(1);
    expect(listed.members!.some((m) => m.accountId === MEMBER_A)).toBe(true);
    // 令牌哈希与签发时间仍然只对 admin+ 下发。
    for (const m of listed.members!) {
      expect(m.signalTokenHash === "1" || m.signalTokenHash === "").toBe(true);
      expect(m.signalTokenIssuedAt ?? null).toBeNull();
    }
    const asOwner = listOrgMembers(ORG, OWNER);
    expect(asOwner.members!.every((m) => m.signalTokenHash !== "1" || typeof m.signalTokenIssuedAt === "number")).toBe(true);
  });

  test("编辑已停用成员的归属不会把它重新启用", () => {
    addOrgMember({ orgId: ORG, accountId: "tobe-disabled", role: "member", departmentId: "dept-a", actorAccountId: OWNER });
    expect(setOrgMemberStatus({ orgId: ORG, accountId: "tobe-disabled", status: "disabled", actorAccountId: OWNER }).ok).toBe(true);
    // 界面里"保存归属"和"添加成员"走同一个接口：不能借这次保存把人放回来。
    const edited = addOrgMember({
      orgId: ORG,
      accountId: "tobe-disabled",
      role: "member",
      departmentId: "dept-b",
      actorAccountId: OWNER,
    });
    expect(edited.ok).toBe(true);
    const row = deviceDb
      .select()
      .from(orgMembers)
      .where(eq(orgMembers.memberId, `${ORG}:tobe-disabled`))
      .get()!;
    expect(row.departmentId).toBe("dept-b");
    expect(row.status).toBe("disabled");
    // 恢复必须显式来。
    expect(setOrgMemberStatus({ orgId: ORG, accountId: "tobe-disabled", status: "active", actorAccountId: OWNER }).ok).toBe(true);
  });

  test("创建/列出归属单元需要 manage 权限", () => {
    expect(createOrgUnit({ orgId: ORG, type: "project", name: "proj-1", parentId: "dept-a", actorAccountId: MEMBER_A }).ok).toBe(false);
    const created = createOrgUnit({ orgId: ORG, type: "project", name: "proj-1", parentId: "dept-a", actorAccountId: OWNER });
    expect(created.ok).toBe(true);
    expect(withInternalViewer(OWNER, () => listOrgUnits(ORG)).units!.length).toBeGreaterThan(0);
  });

  test("listMyOrgs 只返回已加入组织", () => {
    const orgs = listMyOrgs(OWNER);
    expect(orgs.some((o) => o.orgId === ORG)).toBe(true);
    expect(listMyOrgs(OUTSIDER).some((o) => o.orgId === ORG)).toBe(false);
  });
});

describe("可见性过滤", () => {
  const rows = [
    { id: 1, scope: "public" as const, owner: OWNER, dept: "", project: "", assignee: "" },
    { id: 2, scope: "department" as const, owner: OWNER, dept: "dept-a", project: "", assignee: "" },
    { id: 3, scope: "department" as const, owner: OWNER, dept: "dept-b", project: "", assignee: "" },
    { id: 4, scope: "project" as const, owner: OWNER, dept: "", project: "proj-1", assignee: "" },
    { id: 5, scope: "project" as const, owner: OWNER, dept: "", project: "proj-2", assignee: "" },
    { id: 6, scope: "department" as const, owner: OWNER, dept: "dept-b", project: "", assignee: MEMBER_A },
  ];
  const visibleIds = (
    viewer: string,
    filter: { departmentId?: string; projectId?: string } = {},
  ): number[] =>
    withInternalViewer(
      viewer,
      () =>
        filterVisible(
          rows,
          { orgId: ORG, ...filter },
          (r) => r.scope,
          (r) => r.owner,
          (r) => ({ departmentId: r.dept, projectId: r.project }),
          (r) => r.assignee || undefined,
        ).map((r) => r.id),
    );

  test("身份来自 withInternalViewer，而不是数据行里的 sharedBy", () => {
    // 按部门筛选时，挂在别的部门下的行（行 6，虽指派给自己）也被裁掉；没有部门的行（1、4）保留。
    expect(visibleIds(MEMBER_A, { departmentId: "dept-a" })).toEqual([1, 2, 4]);
  });

  test("不传过滤条件：成员看到公共内容和自己部门 / 项目范围内的内容", () => {
    // member-a：dept-a + proj-1。行 3（dept-b）、行 5（proj-2）不可见；
    // 行 6 虽属 dept-b，但指派给了 member-a，必须可见——否则任务池里看不到自己的任务。
    expect(visibleIds(MEMBER_A)).toEqual([1, 2, 4, 6]);
  });

  test("请求里传别的部门 / 项目 ID 不能扩大可见范围", () => {
    // 这正是原先的绕过：可见性比对的是"请求里的部门"，传 dept-b 就能看 dept-b。
    // 行 3（dept-b）不可见；行 4 是自己项目范围内的、行 6 指派给自己，二者本来就该可见。
    expect(visibleIds(MEMBER_A, { departmentId: "dept-b" })).toEqual([1, 4, 6]);
    // 按项目筛选同理：行 5（proj-2）不可见，没有项目归属的行保留。
    expect(visibleIds(MEMBER_A, { projectId: "proj-2" })).toEqual([1, 2, 6]);
    expect(visibleIds(MEMBER_B, { departmentId: "dept-a" })).toEqual([1]);
  });

  test("过滤条件只缩小：admin 按部门筛选时其它部门被裁掉，公共内容保留", () => {
    // 行 4、5 没有部门（只挂项目），按部门筛选时保留。
    expect(visibleIds(ADMIN, { departmentId: "dept-b" })).toEqual([1, 3, 4, 5, 6]);
  });

  test("没有部门的成员不等于属于任何部门", () => {
    insertMember("nodept-account", "member", "", []);
    try {
      const check = assertOrgAccess({
        orgId: ORG,
        accountId: "nodept-account",
        action: "org:write",
        scope: "department",
        departmentId: "dept-a",
      });
      expect(check.ok).toBe(false);
      expect(check.error).toContain("部门");
      expect(visibleIds("nodept-account")).toEqual([1]);
    } finally {
      deviceDb.delete(orgMembers).where(eq(orgMembers.accountId, "nodept-account")).run();
    }
  });

  test("非成员看不到任何组织数据", () => {
    const outsiderRows = [{ id: 1, scope: "public" as const, owner: OWNER, dept: "" }];
    const visible = withInternalViewer(OUTSIDER, () =>
      filterVisible(outsiderRows, { orgId: ORG }, (r) => r.scope, (r) => r.owner),
    );
    expect(visible.length).toBe(0);
  });
});

describe("成员管理的绕过入口", () => {
  test("admin 重新添加 owner 不能把 owner 降级", () => {
    const result = addOrgMember({ orgId: ORG, accountId: OWNER, role: "member", actorAccountId: ADMIN });
    expect(result.ok).toBe(false);
    expect(result.error).toContain("owner");
    expect(assertOrgAccess({ orgId: ORG, action: "org:owner", accountId: OWNER }).ok).toBe(true);
  });

  test("admin 也不能通过停用 / 恢复改动 owner", () => {
    expect(setOrgMemberStatus({ orgId: ORG, accountId: OWNER, status: "disabled", actorAccountId: ADMIN }).ok).toBe(false);
    expect(assertOrgAccess({ orgId: ORG, action: "org:owner", accountId: OWNER }).ok).toBe(true);
  });

  test("admin 可以调整同级以下成员，且不能授予 owner", () => {
    // admin 调整 member：允许。改另一个 admin：同级，允许（不是提权）。
    expect(addOrgMember({ orgId: ORG, accountId: MEMBER_A, role: "member", actorAccountId: ADMIN }).ok).toBe(true);
    expect(addOrgMember({ orgId: ORG, accountId: "fresh-admin", role: "admin", actorAccountId: ADMIN }).ok).toBe(true);
    expect(addOrgMember({ orgId: ORG, accountId: "fresh-admin", role: "owner", actorAccountId: ADMIN }).ok).toBe(false);
  });

  test("只改角色时保留原有部门 / 项目归属", () => {
    // member-a 原本是 dept-a + proj-1；界面"改角色"只会传 accountId 与 role。
    const result = addOrgMember({ orgId: ORG, accountId: MEMBER_A, role: "member", actorAccountId: OWNER });
    expect(result.ok).toBe(true);
    const row = deviceDb.select().from(orgMembers).where(eq(orgMembers.memberId, `${ORG}:${MEMBER_A}`)).get()!;
    expect(row.departmentId).toBe("dept-a");
    expect(JSON.parse(row.projectIds)).toEqual(["proj-1"]);
  });

  test("显式传入归属时才覆盖", () => {
    addOrgMember({ orgId: ORG, accountId: MEMBER_A, role: "member", departmentId: "dept-x", actorAccountId: OWNER });
    const row = deviceDb.select().from(orgMembers).where(eq(orgMembers.memberId, `${ORG}:${MEMBER_A}`)).get()!;
    expect(row.departmentId).toBe("dept-x");
    // 还原，避免影响同文件里依赖 dept-a 的用例。
    insertMember(MEMBER_A, "member", "dept-a", ["proj-1"]);
  });

  test("最后一个 owner 不能被降级", () => {
    const solo = "test-org-access-solo";
    try {
      expect(createOrg({ orgId: solo, accountId: "solo-owner" }).ok).toBe(true);
      const demote = addOrgMember({ orgId: solo, accountId: "solo-owner", role: "member", actorAccountId: "solo-owner" });
      expect(demote.ok).toBe(false);
      expect(demote.error).toContain("最后一个 owner");
      expect(assertOrgAccess({ orgId: solo, action: "org:owner", accountId: "solo-owner" }).ok).toBe(true);
      // 有第二个 owner 之后才允许降级。
      expect(addOrgMember({ orgId: solo, accountId: "solo-owner-2", role: "owner", actorAccountId: "solo-owner" }).ok).toBe(true);
      expect(addOrgMember({ orgId: solo, accountId: "solo-owner", role: "member", actorAccountId: "solo-owner" }).ok).toBe(true);
      expect(assertOrgAccess({ orgId: solo, action: "org:owner", accountId: "solo-owner" }).ok).toBe(false);
    } finally {
      deviceDb.delete(orgMembers).where(eq(orgMembers.orgId, solo)).run();
      deviceDb.delete(orgs).where(eq(orgs.orgId, solo)).run();
    }
  });

  test("停用后成员不能再登录组织，恢复后权限回来", () => {
    insertMember("toggle-account", "member", "dept-a", []);
    expect(setOrgMemberStatus({ orgId: ORG, accountId: "toggle-account", status: "disabled", actorAccountId: OWNER }).ok).toBe(true);
    // 已停用的成员必须还能被找到，否则永远恢复不了。
    expect(setOrgMemberStatus({ orgId: ORG, accountId: "toggle-account", status: "active", actorAccountId: OWNER }).ok).toBe(true);
    expect(assertOrgAccess({ orgId: ORG, action: "org:read", accountId: "toggle-account" }).ok).toBe(true);
  });

  test("停用成员会清掉令牌并通知长连接断开", () => {
    insertMember("kick-target", "member", "dept-a", []);
    deviceDb.update(orgMembers).set({ signalTokenHash: "deadbeef", signalTokenIssuedAt: Date.now() })
      .where(eq(orgMembers.accountId, "kick-target")).run();
    const seen: string[] = [];
    const off = onOrgIdentityRevoked((_orgId, accountId, reason) => {
      if (accountId === "kick-target") seen.push(reason);
    });
    try {
      expect(setOrgMemberStatus({ orgId: ORG, accountId: "kick-target", status: "disabled", actorAccountId: OWNER }).ok).toBe(true);
      expect(seen).toEqual(["member_disabled"]);
      const row = deviceDb.select().from(orgMembers).where(eq(orgMembers.accountId, "kick-target")).get()!;
      expect(row.signalTokenHash).toBe("");
    } finally {
      off();
      deviceDb.delete(orgMembers).where(eq(orgMembers.accountId, "kick-target")).run();
    }
  });

  test("移除成员：成员关系消失、令牌失效、连接被踢；最后一个 owner 不能移除", () => {
    insertMember("to-remove", "member", "dept-a", []);
    const seen: string[] = [];
    const off = onOrgIdentityRevoked((_orgId, accountId, reason) => {
      if (accountId === "to-remove") seen.push(reason);
    });
    try {
      // 普通成员不能移除任何人
      expect(removeOrgMember({ orgId: ORG, accountId: "to-remove", actorAccountId: MEMBER_A }).ok).toBe(false);
      expect(removeOrgMember({ orgId: ORG, accountId: "to-remove", actorAccountId: OWNER }).ok).toBe(true);
      expect(seen).toEqual(["member_removed"]);
      expect(
        deviceDb.select().from(orgMembers).where(eq(orgMembers.accountId, "to-remove")).all().length,
      ).toBe(0);
      // 移除后连读权限都没了
      expect(assertOrgAccess({ orgId: ORG, action: "org:read", accountId: "to-remove" }).ok).toBe(false);
      // 不能移除自己
      expect(removeOrgMember({ orgId: ORG, accountId: OWNER, actorAccountId: OWNER }).ok).toBe(false);
      // 最后一个 owner 不能被移除
      const solo = "test-org-access-solo-remove";
      expect(createOrg({ orgId: solo, accountId: "solo-owner" }).ok).toBe(true);
      expect(removeOrgMember({ orgId: solo, accountId: "solo-owner", actorAccountId: "solo-owner" }).ok).toBe(false);
      deviceDb.delete(orgMembers).where(eq(orgMembers.orgId, solo)).run();
      deviceDb.delete(orgs).where(eq(orgs.orgId, solo)).run();
    } finally {
      off();
      deviceDb.delete(orgMembers).where(eq(orgMembers.accountId, "to-remove")).run();
    }
  });

  test("退出组织：普通成员能退，最后一个 owner 不能退", () => {
    insertMember("to-leave", "member", "dept-a", []);
    expect(leaveOrg({ orgId: ORG, accountId: "to-leave" }).ok).toBe(true);
    expect(
      deviceDb.select().from(orgMembers).where(eq(orgMembers.accountId, "to-leave")).all().length,
    ).toBe(0);
    // 已经不是成员了，再退一次要报错而不是静默成功
    expect(leaveOrg({ orgId: ORG, accountId: "to-leave" }).ok).toBe(false);
    // 最后一个 owner 退出会把组织留在无人可管的状态
    const solo = "test-org-access-solo-leave";
    expect(createOrg({ orgId: solo, accountId: "solo-owner" }).ok).toBe(true);
    expect(leaveOrg({ orgId: solo, accountId: "solo-owner" }).ok).toBe(false);
    deviceDb.delete(orgMembers).where(eq(orgMembers.orgId, solo)).run();
    deviceDb.delete(orgs).where(eq(orgs.orgId, solo)).run();
  });

  test("名单带令牌到期时间：只给 admin+，到期会被界面提前提醒", () => {
    const issuedAt = Date.now() - 29 * 24 * 60 * 60 * 1000;
    deviceDb
      .update(orgMembers)
      .set({ signalTokenHash: "hash-for-expiry", signalTokenIssuedAt: issuedAt })
      .where(eq(orgMembers.accountId, MEMBER_B))
      .run();
    try {
      const asOwner = listOrgMembers(ORG, OWNER).members!.find((m) => m.accountId === MEMBER_B)!;
      // 到期时间由主进程算，界面不去猜 TTL；剩 1 天，界面据此标红。
      expect(asOwner.signalTokenExpiresAt).toBe(issuedAt + ORG_SIGNAL_TOKEN_TTL_MS);
      const asMember = listOrgMembers(ORG, MEMBER_A).members!.find((m) => m.accountId === MEMBER_B)!;
      expect(asMember.signalTokenExpiresAt).toBeNull();
    } finally {
      deviceDb
        .update(orgMembers)
        .set({ signalTokenHash: "", signalTokenIssuedAt: null })
        .where(eq(orgMembers.accountId, MEMBER_B))
        .run();
    }
  });

  test("移除成员会把他没做完的任务退回任务池，不会留下谁也动不了的孤儿任务", () => {
    insertMember("orphan-owner", "member", "dept-a", []);
    const created = createOrgTask({
      orgId: ORG,
      description: "孤儿任务",
      assigneeAccountId: "orphan-owner",
      actorAccountId: OWNER,
    });
    expect(created.ok).toBe(true);
    const taskId = created.task!.taskId;
    expect(claimOrgTask({ taskId, actorAccountId: "orphan-owner" }).ok).toBe(true);

    try {
      expect(removeOrgMember({ orgId: ORG, accountId: "orphan-owner", actorAccountId: OWNER }).ok).toBe(true);
      const row = deviceDb.select().from(orgTasks).where(eq(orgTasks.taskId, taskId)).get()!;
      // 回到待处理且无人认领：其他人现在可以正常认领
      expect(row.status).toBe("pending");
      expect(row.assigneeAccountId).toBe("");
      expect(claimOrgTask({ taskId, actorAccountId: MEMBER_A }).ok).toBe(true);

      const events = listOrgTaskEvents({ orgId: ORG, taskId, actorAccountId: OWNER });
      expect(events.events!.some((e) => e.action === "assigned")).toBe(true);
    } finally {
      deviceDb.delete(orgTasks).where(eq(orgTasks.taskId, taskId)).run();
      deviceDb.delete(orgMembers).where(eq(orgMembers.accountId, "orphan-owner")).run();
    }
  });

  test("成员列表不外泄令牌哈希", () => {
    const rows = deviceDb.select().from(orgMembers).where(eq(orgMembers.orgId, ORG)).all();
    expect(rows.some((r) => r.signalTokenHash)).toBe(false);
    deviceDb.update(orgMembers).set({ signalTokenHash: "secret-hash-value" })
      .where(eq(orgMembers.accountId, MEMBER_B)).run();
    try {
      const listed = listOrgMembers(ORG, OWNER);
      const target = listed.members!.find((m) => m.accountId === MEMBER_B)!;
      expect(target.signalTokenHash).toBe("1");
    } finally {
      deviceDb.update(orgMembers).set({ signalTokenHash: "" }).where(eq(orgMembers.accountId, MEMBER_B)).run();
    }
  });
});

describe("组织 ID 格式", () => {
  test("含冒号 / 空白 / 非法开头的 ID 被拒绝", () => {
    for (const bad of ["a:b", "with space", "-lead", "x".repeat(65), ""]) {
      expect(createOrg({ orgId: bad, accountId: OWNER }).ok).toBe(false);
      expect(isOrgRegistered(bad)).toBe(false);
    }
  });

  test("合法 ID：字母数字与 _ . -", () => {
    expect(validateOrgId("Team_2026.shenzhen-a")).toBeNull();
  });
});

describe("存量组织自动认领", () => {
  test("为没有 orgs 记录的 orgId 补建并把贡献者登记为 owner", () => {
    expect(isOrgRegistered(LEGACY_ORG)).toBe(false);
    const result = ensureOrgForLegacyData({ orgId: LEGACY_ORG, contributorAccountIds: ["legacy-user", "legacy-user"] });
    expect(result.ok).toBe(true);
    expect(isOrgRegistered(LEGACY_ORG)).toBe(true);
    const members = deviceDb.select().from(orgMembers).where(eq(orgMembers.orgId, LEGACY_ORG)).all();
    expect(members.length).toBe(1);
    expect(members[0]!.role).toBe("owner");
    // 幂等
    expect(ensureOrgForLegacyData({ orgId: LEGACY_ORG, contributorAccountIds: ["other"] }).ok).toBe(true);
    expect(deviceDb.select().from(orgMembers).where(eq(orgMembers.orgId, LEGACY_ORG)).all().length).toBe(1);
  });
});
