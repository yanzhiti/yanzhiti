/**
 * 组织成员与角色校验：所有组织级能力的统一门禁。
 *
 * 设计原则（改这里之前先读）：
 * 1. **集中判定**：任何 org 读写都必须经 `assertOrgAccess` / `visibleScope`，不允许各模块
 *    自己写"如果 visibility === public 就放行"——那是原来空壳的根因（身份靠前端传字符串）。
 * 2. **身份来自本机 session**：`accountId` 默认取当前登录账号，不信任调用方传的
 *    `viewerAccountId`（前端可伪造）。只有显式传 `accountId` 的内部调用才用它。
 * 3. **三层归属**：org → department → project。角色是组织级，归属约束是范围级：
 *    - owner：组织内一切操作（含成员管理、组织设置）；
 *    - admin：组织内内容读写 + 成员管理，但不能改 owner / 删组织；
 *    - member：只能读写自己部门/项目范围内的内容。
 * 4. **范围不匹配 = 拒绝**（fail-closed）：`department` 范围要求成员属于该部门；
 *    `project` 范围要求项目在成员的项目列表内（空列表 = 不限）。读路径的可见范围只取成员记录，
 *    请求里的 departmentId / projectId 只能缩小可见集合、不能扩大。
 * 5. **legacy 自动认领**：存量 orgId（orgs 表无记录）由 `ensureLegacyOrg` 在迁移/首次访问时
 *    补建组织，并把历史 sharedBy/submittedBy 账号登记为 owner，老数据不丢。
 *
 * 云端接入时，`externalMemberId` 可绑定远端身份；当前单机闭环下只认本机 accountId。
 */
import { and, eq } from "drizzle-orm";
import { deviceDb, getActiveAccountId } from "./db";
import {
  orgMembers,
  orgs,
  orgUnits,
  orgSharedMemories,
  orgSkills,
  orgTaskEvents,
  orgTasks,
  type OrgMemberRow,
  type OrgRow,
} from "./db/device-schema";
import { getGuestAccountId } from "./paths";
import { ORG_SIGNAL_TOKEN_TTL_MS } from "../shared/org-signal-token-ttl";
import { logEvent } from "./app-log";
import { emitOrgIdentityRevoked } from "./org-revoke-events";

/** 组织角色：owner > admin > member。与 device-schema 的 columns 类型保持一致。 */
export type OrgRole = "owner" | "admin" | "member";

/**
 * 组织 ID 格式。禁冒号是硬约束：跨机房间名是 `org:<orgId>:<room>`，orgId 里出现冒号就无法解析；
 * 其余限制（字母数字开头、不含空白、≤64）保证它能安全出现在 memberId 与日志里。
 */
const ORG_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;

/** 校验组织 ID；合法返回 null，否则返回给用户看的原因。 */
export function validateOrgId(orgId: string): string | null {
  const value = orgId.trim();
  if (!value) return "组织 ID 不能为空";
  if (value.includes(":")) return "组织 ID 不能包含冒号（跨机房间名用冒号分隔）";
  if (!ORG_ID_PATTERN.test(value)) {
    return "组织 ID 只能是字母、数字、_ . -，且以字母或数字开头，最长 64 个字符";
  }
  return null;
}

/** 组织内被保护的动作，按最小角色要求分组。 */
export type OrgAction =
  | "org:read"
  | "org:write"
  | "org:manage"
  | "org:owner";

export type OrgScope = "public" | "department" | "project" | "private";

export interface AccessScope {
  orgId: string;
  departmentId?: string;
  projectId?: string;
  scope?: OrgScope;
}

export interface AccessResult {
  ok: boolean;
  error?: string;
  /** 命中的成员记录（校验通过时非空）。 */
  member?: OrgMemberRow;
  /** 是否是 legacy 自动认领的组织（用于 UI 提示"建议显式建组织"）。 */
  legacy?: boolean;
}

const ROLE_RANK: Record<OrgRole, number> = { member: 1, admin: 2, owner: 3 };

/** 身份来源：当前账号， guest 兜底。绝不接收前端传的 viewerAccountId 作为身份。 */
export function currentAccountId(): string {
  return getActiveAccountId() ?? getGuestAccountId();
}

/**
 * 测试/内部专用的身份覆盖入口。
 *
 * 设计约束：RPC 层**禁止**调用本函数——前端传来的 viewerAccountId 可伪造，一旦接回就
 * 等于把角色校验整个拆掉。只在 bun 侧单测里用它构造"另一个成员"的视角；
 * 真实多账号场景请走 `switchAccount`（它会排空在途请求并广播切换）。
 */
export function withInternalViewer<T>(viewerAccountId: string, fn: () => T): T {
  const previous = internalViewerOverride;
  internalViewerOverride = viewerAccountId;
  try {
    return fn();
  } finally {
    internalViewerOverride = previous;
  }
}

let internalViewerOverride: string | null = null;

/** internal-only：仅供 `withInternalViewer` 使用，RPC 不得调用。 */
export function resolveViewerAccountId(): string {
  return internalViewerOverride ?? currentAccountId();
}

function parseProjectIds(raw: string): string[] {
  try {
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === "string") : [];
  } catch {
    return [];
  }
}

/**
 * 取成员记录。未登记组织 / 非成员 / 成员 disabled 都返回 null。
 * 不在这里做 legacy 自动补建——补建是显式的 `ensureOrgForLegacyData`，避免读操作悄悄写库。
 */
export function getMember(orgId: string, accountId = currentAccountId()): OrgMemberRow | null {
  if (!orgId || !accountId) return null;
  return (
    deviceDb
      .select()
      .from(orgMembers)
      .where(
        and(
          eq(orgMembers.orgId, orgId),
          eq(orgMembers.accountId, accountId),
          eq(orgMembers.status, "active"),
        ),
      )
      .get() ?? null
  );
}

/** 组织是否已登记。 */
export function isOrgRegistered(orgId: string): boolean {
  if (!orgId) return false;
  return Boolean(deviceDb.select().from(orgs).where(eq(orgs.orgId, orgId)).get());
}

/** 列出账号加入的所有组织（供 UI 选择 orgId，替代前端把 accountId 当 orgId）。 */
export function listMyOrgs(accountId = currentAccountId()): OrgRow[] {
  const rows = deviceDb
    .select({ org: orgs })
    .from(orgs)
    .innerJoin(orgMembers, eq(orgMembers.orgId, orgs.orgId))
    .where(and(eq(orgMembers.accountId, accountId), eq(orgMembers.status, "active")))
    .all();
  return rows.map((r) => r.org);
}

/**
 * 统一门禁：校验 accountId 对 orgId 的 action 权限，并按 scope 校验部门/项目归属。
 *
 * - 未登记组织：拒绝（`ORG_NOT_REGISTERED`），提示先补建；存量数据由迁移补建。
 * - 非成员 / 禁用成员：拒绝（`NOT_ORG_MEMBER`）。
 * - 角色不足：拒绝（`INSUFFICIENT_ROLE`）。
 * - 范围不匹配：拒绝（`SCOPE_MISMATCH`）。
 */
export function assertOrgAccess(
  access: AccessScope & { action: OrgAction; accountId?: string },
): AccessResult {
  const accountId = access.accountId ?? resolveViewerAccountId();
  const org = deviceDb.select().from(orgs).where(eq(orgs.orgId, access.orgId)).get();
  if (!org) {
    return { ok: false, error: `组织 ${access.orgId} 未登记` };
  }
  const member = getMember(access.orgId, accountId);
  if (!member) {
    return { ok: false, error: `账号 ${accountId} 不是组织 ${access.orgId} 的成员` };
  }

  const required: Record<OrgAction, OrgRole> = {
    "org:read": "member",
    "org:write": "member",
    "org:manage": "admin",
    "org:owner": "owner",
  };
  const requiredRole = required[access.action];
  if (ROLE_RANK[member.role] < ROLE_RANK[requiredRole]) {
    return { ok: false, error: `需要 ${requiredRole} 及以上角色` };
  }

  // owner / admin 不受部门/项目归属限制；member 必须落在自己归属范围内。
  if (member.role === "member") {
    if (access.scope === "department" && access.departmentId) {
      // 没有部门的成员同样拒绝：原先 `member.departmentId &&` 让空部门等于"属于任何部门"。
      if ((member.departmentId ?? "") !== access.departmentId) {
        return { ok: false, error: "部门归属不匹配" };
      }
    }
    if (access.scope === "project" && access.projectId) {
      const allowed = parseProjectIds(member.projectIds);
      // 与 filterVisible 对齐：没有项目归属不等于"可以写任何项目"（空部门同理已经被拒）。
      // 原先的 `allowed.length > 0 &&` 让空项目列表变成"人人可写"，但读路径又会把这些行过滤掉。
      if (!allowed.includes(access.projectId)) {
        return { ok: false, error: "项目归属不匹配" };
      }
    }
  }

  return { ok: true, member, legacy: org.source === "legacy" };
}

/**
 * 过滤"当前账号可见"的组织数据行。把所有模块里重复的可见性判断收敛到这里。
 *
 * 可见范围**只由成员记录决定**，请求里的 departmentId / projectId 仅作为过滤条件：
 * - owner / admin：全部可见；
 * - member：自己提交的、指派给自己的、public 的，以及落在**自己**部门 / 项目范围内的；
 * - 之后再按 access.departmentId / projectId 在可见集合内缩小。
 * 过滤条件永远不能扩大可见范围 —— 调用方传别的部门 ID，只会得到空结果。
 *
 * @param rows 带 orgId/departmentId/projectId/scope/ownerAccountId 的行
 * @param scopeOf 从行里取出 OrgScope（各模块字段类型不同，用适配函数统一）
 * @param assigneeOf 可选：取行的被指派人（任务池用；指派给成员的任务即使范围不符也可见）
 */
export function filterVisible<T>(
  rows: T[],
  access: {
    orgId: string;
    departmentId?: string;
    projectId?: string;
    accountId?: string;
  },
  scopeOf: (row: T) => OrgScope,
  ownerOf: (row: T) => string,
  unitOf?: (row: T) => { departmentId?: string; projectId?: string },
  assigneeOf?: (row: T) => string | undefined,
): T[] {
  const accountId = access.accountId ?? resolveViewerAccountId();
  // 读路径不带 scope：归属判定下面按成员记录逐行做，不信任请求里的部门/项目。
  const check = assertOrgAccess({ orgId: access.orgId, accountId, action: "org:read" });
  if (!check.ok) return [];
  const me = check.member!;
  const privileged = me.role !== "member";
  const myDept = me.departmentId ?? "";
  const myProjects = new Set(parseProjectIds(me.projectIds));

  return rows.filter((row) => {
    const unit = unitOf?.(row) ?? {};
    const rowDept = unit.departmentId ?? "";
    const rowProject = unit.projectId ?? "";
    // 过滤条件只缩小不扩大：按请求的部门 / 项目裁掉"属于其它部门 / 项目"的行；
    // 没有归属的行（public）保留，与"按部门筛选时公共内容仍然可见"的既有行为一致。
    if (access.departmentId && rowDept && rowDept !== access.departmentId) return false;
    if (access.projectId && rowProject && rowProject !== access.projectId) return false;
    if (privileged || ownerOf(row) === accountId || assigneeOf?.(row) === accountId) return true;
    const scope = scopeOf(row);
    if (scope === "public") return true;
    if (scope === "department") return Boolean(myDept) && rowDept === myDept;
    if (scope === "project") return Boolean(rowProject) && myProjects.has(rowProject);
    return false;
  });
}

/** 组织内处于 active 状态的 owner 数量（"最后一个 owner"保护用）。 */
function countActiveOwners(orgId: string): number {
  return deviceDb
    .select()
    .from(orgMembers)
    .where(
      and(
        eq(orgMembers.orgId, orgId),
        eq(orgMembers.role, "owner"),
        eq(orgMembers.status, "active"),
      ),
    )
    .all().length;
}

/** 创建组织并把创建者登记为 owner。已存在时返回错误（不静默改写角色）。 */
export function createOrg(input: {
  orgId: string;
  name?: string;
  accountId?: string;
  source?: "local" | "legacy";
}): { ok: boolean; error?: string } {
  const accountId = input.accountId ?? currentAccountId();
  const orgId = input.orgId.trim();
  if (!orgId) return { ok: false, error: "orgId 不能为空" };
  const invalid = validateOrgId(orgId);
  if (invalid) return { ok: false, error: invalid };
  if (isOrgRegistered(orgId)) return { ok: false, error: `组织 ${orgId} 已存在` };
  try {
    // 组织与 owner 必须同生同灭：分两条语句写，第二条失败会留下一个没有任何成员的组织，
    // 之后谁也过不了门禁，只能进数据库手工修。
    deviceDb.transaction((tx) => {
      tx.insert(orgs)
        .values({
          orgId,
          name: input.name ?? orgId,
          source: input.source ?? "local",
          createdBy: accountId,
        })
        .run();
      tx.insert(orgMembers)
        .values({
          memberId: `${orgId}:${accountId}`,
          orgId,
          accountId,
          role: "owner",
        })
        .run();
    });
    logEvent({
      level: "info",
      source: "org",
      event: "org.created",
      message: `创建组织 ${orgId}，owner=${accountId}`,
      detail: { orgId, accountId, source: input.source ?? "local" },
    });
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * 存量数据自动认领：为 orgs 表缺失的 orgId 补建 legacy 组织，并把历史贡献者登记为 owner。
 * 供迁移脚本与启动自检调用；幂等。
 */
export function ensureOrgForLegacyData(input: {
  orgId: string;
  contributorAccountIds: string[];
}): { ok: boolean; error?: string } {
  const orgId = input.orgId.trim();
  if (!orgId) return { ok: false, error: "orgId 不能为空" };
  if (isOrgRegistered(orgId)) return { ok: true };
  // 存量 orgId 可能带冒号：仍补建组织让本机读写能过门禁，但跨机签发令牌时会被
  // validateOrgId 拦下（房间名无法解析），不会把非法 ID 带到局域网。
  const contributors = [...new Set(input.contributorAccountIds.filter(Boolean))];
  try {
    deviceDb.transaction((tx) => {
      tx.insert(orgs)
        .values({
          orgId,
          name: orgId,
          source: "legacy",
          createdBy: contributors[0] ?? "",
        })
        .run();
      for (const accountId of contributors) {
        tx.insert(orgMembers)
          .values({
            memberId: `${orgId}:${accountId}`,
            orgId,
            accountId,
            role: "owner",
          })
          .onConflictDoNothing()
          .run();
      }
    });
    logEvent({
      level: "info",
      source: "org",
      event: "org.legacy_adopted",
      message: `存量组织 ${orgId} 自动认领，owner=${contributors.join(",") || "(无)"}`,
      detail: { orgId, contributors },
    });
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * 邀请 / 添加 / 变更成员：仅 admin+ 可调用。
 *
 * 规则（对已存在的成员同样生效，否则"重新添加一次"就是绕过入口）：
 * - 不能授予高于自己的角色（admin 不能造出 owner）；
 * - 不能改动角色高于自己的成员（admin 不能把 owner 降成 member）；
 * - 不能降级最后一个 active 的 owner（组织会从此无人可管理）；
 * - 未传 departmentId / projectIds 时保留原有归属，不再清空。
 */
export function addOrgMember(input: {
  orgId: string;
  accountId: string;
  role?: OrgRole;
  departmentId?: string;
  projectIds?: string[];
  externalMemberId?: string;
  actorAccountId?: string;
}): { ok: boolean; error?: string } {
  const actor = input.actorAccountId ?? currentAccountId();
  const check = assertOrgAccess({ orgId: input.orgId, action: "org:manage", accountId: actor });
  if (!check.ok) return { ok: false, error: check.error };
  const actorRank = ROLE_RANK[check.member!.role];
  const role = input.role ?? "member";
  if (ROLE_RANK[role] > actorRank) {
    return { ok: false, error: "不能授予高于自己的角色：只有 owner 能授予 owner 角色" };
  }
  const accountId = input.accountId.trim();
  if (!accountId) return { ok: false, error: "accountId 不能为空" };
  const existing = deviceDb
    .select()
    .from(orgMembers)
    .where(and(eq(orgMembers.orgId, input.orgId), eq(orgMembers.accountId, accountId)))
    .get();
  if (existing && ROLE_RANK[existing.role] > actorRank) {
    return { ok: false, error: "不能改动角色高于自己的成员：只有 owner 能变更 owner" };
  }
  const nextRole = input.role ?? existing?.role ?? "member";
  const wasActiveOwner = existing?.status === "active" && existing.role === "owner";
  if (wasActiveOwner && nextRole !== "owner" && countActiveOwners(input.orgId) <= 1) {
    return { ok: false, error: "不能降级最后一个 owner：请先把 owner 转给其他成员" };
  }
  try {
    deviceDb
      .insert(orgMembers)
      .values({
        memberId: `${input.orgId}:${accountId}`,
        orgId: input.orgId,
        accountId,
        externalMemberId: input.externalMemberId ?? "",
        role: nextRole,
        departmentId: input.departmentId ?? "",
        projectIds: JSON.stringify(input.projectIds ?? []),
        status: "active",
      })
      .onConflictDoUpdate({
        target: orgMembers.memberId,
        set: {
          role: nextRole,
          departmentId: input.departmentId ?? existing?.departmentId ?? "",
          projectIds: JSON.stringify(input.projectIds ?? parseProjectIds(existing?.projectIds ?? "[]")),
          // 改归属 / 改角色不能顺带把人重新启用：恢复要显式调 setOrgMemberStatus。
          // 否则"编辑一个已停用成员"就等于绕过停用。
          status: existing?.status ?? "active",
          externalMemberId: input.externalMemberId ?? existing?.externalMemberId ?? "",
        },
      })
      .run();
    // 降级后对方已建立的跨机连接仍带着旧角色，必须立刻断开让它用新身份重连。
    if (existing && existing.status === "active" && ROLE_RANK[existing.role] > ROLE_RANK[nextRole]) {
      emitOrgIdentityRevoked(input.orgId, accountId, "role_downgraded");
    }
    logEvent({
      level: "info",
      source: "org",
      event: "org.member.added",
      message: `组织 ${input.orgId} 添加成员 ${accountId}（${nextRole}）`,
      detail: { orgId: input.orgId, accountId, role: nextRole, actor },
    });
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * 名单行 + 令牌到期时间。
 *
 * 到期时间由改这里算、而不是让界面自己去推 TTL：TTL 是服务端常量，
 * 界面拿不到，各算一遍迟早对不上；而且"什么时候过期"只有签发方最清楚。
 */
export type OrgMemberView = OrgMemberRow & { signalTokenExpiresAt: number | null };

/**
 * 列出成员名单。
 *
 * 名单对整个组织的在册成员可见（2026-12-01 定的口径：协作要知道队友是谁），
 * 但令牌相关信息只对 admin+ 下发：
 * - 令牌哈希一律不出主进程，用 "1" / "" 占位；
 * - 签发时间与到期时间对普通成员置空（成员只需要知道自己是不是成员）。
 */
export function listOrgMembers(
  orgId: string,
  accountId = currentAccountId(),
): { ok: boolean; members?: OrgMemberView[]; error?: string } {
  const check = assertOrgAccess({ orgId, action: "org:read", accountId });
  if (!check.ok) return { ok: false, error: check.error };
  const rows = deviceDb.select().from(orgMembers).where(eq(orgMembers.orgId, orgId)).all();
  const privileged = check.member!.role !== "member";
  const safe = rows.map(({ signalTokenHash: hash, signalTokenIssuedAt: issuedAt, ...rest }) => ({
    ...rest,
    signalTokenHash: hash ? "1" : "",
    signalTokenIssuedAt: privileged ? issuedAt ?? null : null,
    signalTokenExpiresAt:
      privileged && hash && issuedAt ? issuedAt + ORG_SIGNAL_TOKEN_TTL_MS : null,
  }));
  return { ok: true, members: safe };
}

/**
 * 停用 / 恢复成员：owner 不能改自己（防止把自己锁在外面），也不能停用最后一个 owner。
 * 停用 owner / 恢复已停用的 owner 只有 owner 能做。
 */
export function setOrgMemberStatus(input: {
  orgId: string;
  accountId: string;
  status: "active" | "disabled";
  actorAccountId?: string;
}): { ok: boolean; error?: string } {
  const actor = input.actorAccountId ?? currentAccountId();
  const check = assertOrgAccess({ orgId: input.orgId, action: "org:manage", accountId: actor });
  if (!check.ok) return { ok: false, error: check.error };
  if (input.accountId === actor) return { ok: false, error: "不能停用自己" };
  // 不能用 getMember 查目标：它只返回 active 成员，已停用的成员就再也恢复不了。
  const target = deviceDb
    .select()
    .from(orgMembers)
    .where(
      and(
        eq(orgMembers.orgId, input.orgId),
        eq(orgMembers.accountId, input.accountId),
      ),
    )
    .get();
  if (!target) return { ok: false, error: "成员不存在" };
  if (target.role === "owner" && check.member!.role !== "owner") {
    return { ok: false, error: "只有 owner 能变更 owner 的状态" };
  }
  if (
    input.status === "disabled" &&
    target.role === "owner" &&
    target.status === "active" &&
    countActiveOwners(input.orgId) <= 1
  ) {
    return { ok: false, error: "不能停用最后一个 owner：请先把 owner 转给其他成员" };
  }
  deviceDb
    .update(orgMembers)
    .set({ status: input.status })
    .where(eq(orgMembers.memberId, target.memberId))
    .run();
  if (input.status === "disabled") {
    // 已停用成员的令牌随之作废，已建立的跨机连接也要立刻断开。
    deviceDb
      .update(orgMembers)
      .set({ signalTokenHash: "", signalTokenIssuedAt: null })
      .where(eq(orgMembers.memberId, target.memberId))
      .run();
    emitOrgIdentityRevoked(input.orgId, input.accountId, "member_disabled");
  }
  logEvent({
    level: "info",
    source: "org",
    event: "org.member.status_changed",
    message: `组织 ${input.orgId} 成员 ${input.accountId} 状态改为 ${input.status}`,
    detail: { orgId: input.orgId, accountId: input.accountId, actor },
  });
  return { ok: true };
}

/**
 * 成员离开组织后，把他名下没做完的任务退回任务池。
 *
 * 不处理的话这些任务会变成"孤儿"：认领防抢会以"已指派给 xxx"拒绝其他人，
 * 而 xxx 已经不是成员、连任务列表都看不到 —— 任务池里就永远挂着一行谁也动不了。
 *
 * 退回规则：
 * - `in_progress` 退回 `pending`，重新可以被认领；
 * - `awaiting_review` 只清认领人、保留状态（活已经干完了，只等 admin+ 验收）；
 * - 终态不动（历史归属是事实，不该被改写）。
 */
function releaseOpenTasksOf(
  orgId: string,
  accountId: string,
  reason: "member_removed" | "member_left",
): number {
  const open = deviceDb
    .select()
    .from(orgTasks)
    .where(and(eq(orgTasks.orgId, orgId), eq(orgTasks.assigneeAccountId, accountId)))
    .all();
  let released = 0;
  for (const task of open) {
    if (task.status === "completed" || task.status === "failed") continue;
    const nextStatus = task.status === "in_progress" ? "pending" : task.status;
    // 条件更新：这中间如果有人已经改过任务（比如 admin 代为推进），不要覆盖他的结果。
    const changed = deviceDb
      .update(orgTasks)
      .set({ assigneeAccountId: "", status: nextStatus, updatedAt: Date.now() })
      .where(and(eq(orgTasks.taskId, task.taskId), eq(orgTasks.assigneeAccountId, accountId)))
      .returning({ taskId: orgTasks.taskId })
      .all();
    if (changed.length === 0) continue;
    released += 1;
    deviceDb
      .insert(orgTaskEvents)
      .values({
        eventId: `evt-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`,
        orgId,
        taskId: task.taskId,
        action: "assigned",
        actorAccountId: accountId,
        fromStatus: task.status,
        toStatus: nextStatus,
        detail: JSON.stringify({ reason, previousAssignee: accountId }),
      })
      .run();
  }
  return released;
}

/**
 * 移除成员：把成员记录整行删掉，不等同于停用。
 *
 * 停用是"先关起来"，需要时还能恢复、历史归属还在；移除是"这个人不再属于组织"，
 * 权限、令牌、成员关系一起消失。所以：
 * - 不能移除自己（要退出去用 leaveOrg，语义不同）；
 * - 不能移除角色高于自己的成员；
 * - 不能移除最后一个 active owner（组织会无人可管）。
 */
export function removeOrgMember(input: {
  orgId: string;
  accountId: string;
  actorAccountId?: string;
}): { ok: boolean; error?: string } {
  const actor = input.actorAccountId ?? currentAccountId();
  const check = assertOrgAccess({ orgId: input.orgId, action: "org:manage", accountId: actor });
  if (!check.ok) return { ok: false, error: check.error };
  if (input.accountId === actor) {
    return { ok: false, error: "不能移除自己：要退出组织请用「退出组织」" };
  }
  const target = deviceDb
    .select()
    .from(orgMembers)
    .where(and(eq(orgMembers.orgId, input.orgId), eq(orgMembers.accountId, input.accountId)))
    .get();
  if (!target) return { ok: false, error: "成员不存在" };
  if (ROLE_RANK[target.role] > ROLE_RANK[check.member!.role]) {
    return { ok: false, error: "不能移除角色高于自己的成员：只有 owner 能移除 owner" };
  }
  if (target.role === "owner" && target.status === "active" && countActiveOwners(input.orgId) <= 1) {
    return { ok: false, error: "不能移除最后一个 owner：请先把 owner 转给其他成员" };
  }
  deviceDb.delete(orgMembers).where(eq(orgMembers.memberId, target.memberId)).run();
  const released = releaseOpenTasksOf(input.orgId, input.accountId, "member_removed");
  // 成员关系没了，令牌与已建立的跨机连接必须一起失效，否则对方还能按旧身份操作。
  emitOrgIdentityRevoked(input.orgId, input.accountId, "member_removed");
  logEvent({
    level: "info",
    source: "org",
    event: "org.member.removed",
    message: `组织 ${input.orgId} 移除成员 ${input.accountId}（${target.role}）${released ? `，退回 ${released} 个任务` : ""}`,
    detail: { orgId: input.orgId, accountId: input.accountId, role: target.role, actor, released },
  });
  return { ok: true };
}

/**
 * 退出组织：成员自己走。最后一个 active owner 不能退出（组织会无人可管），
 * 需要先把 owner 转给别人。退出的人同样是"身份消失"，要注销令牌、踢掉连接。
 */
export function leaveOrg(input: {
  orgId: string;
  accountId?: string;
}): { ok: boolean; error?: string } {
  const accountId = input.accountId ?? currentAccountId();
  const target = deviceDb
    .select()
    .from(orgMembers)
    .where(and(eq(orgMembers.orgId, input.orgId), eq(orgMembers.accountId, accountId)))
    .get();
  if (!target) return { ok: false, error: "你不是这个组织的成员" };
  if (target.role === "owner" && target.status === "active" && countActiveOwners(input.orgId) <= 1) {
    return { ok: false, error: "你是最后一个 owner，不能退出：请先把 owner 转给其他成员" };
  }
  deviceDb.delete(orgMembers).where(eq(orgMembers.memberId, target.memberId)).run();
  const released = releaseOpenTasksOf(input.orgId, accountId, "member_left");
  emitOrgIdentityRevoked(input.orgId, accountId, "member_left");
  logEvent({
    level: "info",
    source: "org",
    event: "org.member.left",
    message: `成员 ${accountId} 退出组织 ${input.orgId}${released ? `，退回 ${released} 个任务` : ""}`,
    detail: { orgId: input.orgId, accountId, role: target.role, released },
  });
  return { ok: true };
}

/** 创建部门 / 项目归属单元：仅 admin+。 */
export function createOrgUnit(input: {
  orgId: string;
  type: "department" | "project";
  name: string;
  parentId?: string;
  actorAccountId?: string;
}): { ok: boolean; error?: string; unitId?: string } {
  const actor = input.actorAccountId ?? currentAccountId();
  const check = assertOrgAccess({ orgId: input.orgId, action: "org:manage", accountId: actor });
  if (!check.ok) return { ok: false, error: check.error };
  const name = input.name.trim();
  if (!name) return { ok: false, error: "名称不能为空" };
  const unitId = `${input.orgId}:${input.type}:${name}`;
  deviceDb
    .insert(orgUnits)
    .values({
      unitId,
      orgId: input.orgId,
      type: input.type,
      parentId: input.parentId ?? "",
      name,
    })
    .onConflictDoNothing()
    .run();
  return { ok: true, unitId };
}

/** 列出归属单元：仅组织成员可见。 */
export function listOrgUnits(orgId: string): { ok: boolean; units?: unknown[]; error?: string } {
  const check = assertOrgAccess({ orgId, action: "org:read" });
  if (!check.ok) return { ok: false, error: check.error };
  return { ok: true, units: deviceDb.select().from(orgUnits).where(eq(orgUnits.orgId, orgId)).all() };
}

/**
 * 启动自检：扫描所有存量 orgId（来自 orgs 之外的四张组织表），为缺失的组织记录补建并认领。
 * 放在这里而不是迁移 SQL 里，因为 contributor 账号要从数据行动态取，SQL 迁移拿不到。
 */
export function adoptLegacyOrgData(): { adopted: number; errors: string[] } {
  const legacyIds = new Set<string>();
  const contributors = new Map<string, Set<string>>();

  const add = (orgId: string, contributor: string) => {
    if (!orgId) return;
    legacyIds.add(orgId);
    if (!contributors.has(orgId)) contributors.set(orgId, new Set());
    if (contributor) contributors.get(orgId)!.add(contributor);
  };
  for (const row of deviceDb.select().from(orgSharedMemories).all()) add(row.orgId, row.sharedBy);
  for (const row of deviceDb.select().from(orgSkills).all()) add(row.orgId, row.submittedBy);
  // 账号库里的记忆也可能带 orgId（旧版），用 SQL 直接读，避免引入 db 主库循环依赖。
  try {
    const { db } = require("./db") as typeof import("./db");
    const { memories, skills } = require("./db/schema") as typeof import("./db/schema");
    for (const row of db.select().from(memories).all()) add(row.orgId ?? "", row.sharedBy ?? "");
    for (const row of db.select().from(skills).all()) add(row.orgId ?? "", row.submittedBy ?? "");
  } catch {
    // 账号库未就绪（CLI 场景）时跳过，下次启动再补。
  }

  let adopted = 0;
  const errors: string[] = [];
  for (const orgId of legacyIds) {
    if (isOrgRegistered(orgId)) continue;
    const result = ensureOrgForLegacyData({
      orgId,
      contributorAccountIds: [...(contributors.get(orgId) ?? [])],
    });
    if (result.ok) adopted++;
    else errors.push(`${orgId}: ${result.error}`);
  }
  return { adopted, errors };
}
