/**
 * 跨机信令令牌：组织成员身份的唯一可信凭证。
 *
 * 设计原则：
 * - 身份只从令牌反查（org_members 表），**绝不相信前端自报的 accountId / orgId**。
 * - 明文令牌只在签发时返回一次，库里只存 SHA-256；吊销即清空 hash。
 * - 令牌有有效期（30 天），过期后需要 owner 重新签发；停用成员令牌随之作废。
 * - 房间名约定 `org:<orgId>:<room>`，非该格式的房间在跨机连接上一律拒绝。
 * - 本机界面凭进程内的 UI 令牌访问（见 command-server），跨机连接在这里 fail-closed。
 */
import { createHash, randomBytes } from "node:crypto";
import { eq } from "drizzle-orm";
import { deviceDb } from "./db";
import { orgMembers, type OrgMemberRow } from "./db/device-schema";
import { assertOrgAccess, validateOrgId, type OrgRole } from "./org-access";
import { logEvent } from "./app-log";
import { emitOrgIdentityRevoked } from "./org-revoke-events";

/** 跨机请求的令牌 header（与回环控制通道的 header 区分开）。 */
export const ORG_SIGNAL_TOKEN_HEADER = "x-yanzhiti-org-token";
const TOKEN_PREFIX = "ost-";

/** 令牌有效期：局域网明文传输的长期凭据风险太高，到期需 owner 重新签发。 */
export { ORG_SIGNAL_TOKEN_TTL_MS } from "../shared/org-signal-token-ttl";
import { ORG_SIGNAL_TOKEN_TTL_MS } from "../shared/org-signal-token-ttl";

export interface OrgSignalIdentity {
  orgId: string;
  accountId: string;
  role: OrgRole;
  departmentId: string;
  projectIds: string[];
}

function hashToken(token: string): string {
  return createHash("sha256").update(token).digest("hex");
}

/** 令牌 → 库中存储的哈希。command-server 在连接上只保留哈希，不保留明文令牌。 */
export function orgSignalTokenHash(token: string): string {
  return hashToken(token);
}

/** 是否为回环地址。IPv4-mapped IPv6 也要算回环，否则本机可能被误判为跨机。 */
export function isLoopbackAddress(address: string | undefined | null): boolean {
  if (!address) return false;
  return (
    address === "127.0.0.1" ||
    address === "::1" ||
    address === "::ffff:127.0.0.1" ||
    address.startsWith("127.")
  );
}

/**
 * 签发成员令牌。只有 admin/owner 能签发，且目标成员必须存在且处于 active。
 * 重新签发会立即使旧令牌失效（明文只返回这一次）。
 */
export function issueOrgSignalToken(input: {
  orgId: string;
  accountId: string;
  issuedBy?: string;
}): { ok: boolean; token?: string; expiresAt?: number; error?: string } {
  const check = assertOrgAccess({
    orgId: input.orgId,
    accountId: input.issuedBy,
    action: "org:manage",
  });
  if (!check.ok) return { ok: false, error: check.error };
  // 跨机房间名以冒号分隔，orgId 带冒号就无法解析；这类组织（多为存量认领）只能本机使用。
  const invalid = validateOrgId(input.orgId);
  if (invalid) return { ok: false, error: `该组织不能签发跨机令牌：${invalid}` };

  const member = findMember(input.orgId, input.accountId);
  if (!member) return { ok: false, error: `账号 ${input.accountId} 不是该组织成员` };
  if (member.status !== "active") return { ok: false, error: "成员已停用，不能签发令牌" };

  const token = `${TOKEN_PREFIX}${randomBytes(24).toString("base64url")}`;
  const now = Date.now();
  const expiresAt = now + ORG_SIGNAL_TOKEN_TTL_MS;
  deviceDb
    .update(orgMembers)
    .set({ signalTokenHash: hashToken(token), signalTokenIssuedAt: now })
    .where(eq(orgMembers.memberId, member.memberId))
    .run();
  // 重签即旧令牌作废：对方用旧令牌建立的连接要断开，换成新令牌重连。
  emitOrgIdentityRevoked(input.orgId, input.accountId, "token_reissued");

  logEvent({
    source: "org",
    level: "info",
    event: "org.signal_token.issued",
    message: `为组织 ${input.orgId} 的成员 ${input.accountId} 签发跨机信令令牌（${new Date(expiresAt).toLocaleString()} 到期）`,
  });
  return { ok: true, token, expiresAt };
}

/** 不限状态地取成员记录（签发 / 吊销都要能找到已停用的成员，以便给出准确原因）。 */
function findMember(orgId: string, accountId: string): OrgMemberRow | undefined {
  return deviceDb
    .select()
    .from(orgMembers)
    .where(eq(orgMembers.accountId, accountId))
    .all()
    .find((m) => m.orgId === orgId);
}

/** 吊销令牌：清空 hash，旧令牌立即失效，在途连接由 command-server 踢掉。 */
export function revokeOrgSignalToken(input: {
  orgId: string;
  accountId: string;
  issuedBy?: string;
}): { ok: boolean; error?: string } {
  const check = assertOrgAccess({
    orgId: input.orgId,
    accountId: input.issuedBy,
    action: "org:manage",
  });
  if (!check.ok) return { ok: false, error: check.error };

  const member = findMember(input.orgId, input.accountId);
  if (!member) return { ok: false, error: `账号 ${input.accountId} 不是该组织成员` };

  deviceDb
    .update(orgMembers)
    .set({ signalTokenHash: "", signalTokenIssuedAt: null })
    .where(eq(orgMembers.memberId, member.memberId))
    .run();
  emitOrgIdentityRevoked(input.orgId, input.accountId, "token_revoked");
  logEvent({
    source: "org",
    level: "info",
    event: "org.signal_token.revoked",
    message: `吊销组织 ${input.orgId} 成员 ${input.accountId} 的跨机信令令牌`,
  });
  return { ok: true };
}

/** 由令牌反查身份。空令牌 / 未知令牌 / 过期 / 停用成员一律返回 null（fail-closed）。 */
export function resolveOrgSignalToken(token: string | undefined | null): OrgSignalIdentity | null {
  if (!token || !token.startsWith(TOKEN_PREFIX)) return null;
  return resolveOrgSignalTokenHash(hashToken(token));
}

/**
 * 由令牌哈希反查身份。command-server 在连接上只留哈希，心跳与吊销时据此复查，
 * 不必在内存里保存明文令牌。
 */
export function resolveOrgSignalTokenHash(tokenHash: string | null | undefined): OrgSignalIdentity | null {
  if (!tokenHash) return null;
  const member = deviceDb
    .select()
    .from(orgMembers)
    .where(eq(orgMembers.signalTokenHash, tokenHash))
    .get();
  if (!member || member.status !== "active") return null;
  // 过期令牌等同于不存在；签发时间为空视为无效（正常签发一定会写入）。
  if (!member.signalTokenIssuedAt || Date.now() - member.signalTokenIssuedAt > ORG_SIGNAL_TOKEN_TTL_MS) {
    return null;
  }
  return identityFromMember(member);
}

function identityFromMember(member: OrgMemberRow): OrgSignalIdentity {
  let projectIds: string[] = [];
  try {
    const parsed = JSON.parse(member.projectIds || "[]");
    if (Array.isArray(parsed)) projectIds = parsed.filter((x): x is string => typeof x === "string");
  } catch {
    projectIds = [];
  }
  return {
    orgId: member.orgId,
    accountId: member.accountId,
    role: member.role,
    departmentId: member.departmentId,
    projectIds,
  };
}

/** 从房间名解析组织号。不是 `org:<orgId>:<room>` 格式时返回 null。 */
export function orgFromRoomId(roomId: string | undefined): string | null {
  if (!roomId || !roomId.startsWith("org:")) return null;
  const rest = roomId.slice(4);
  const sep = rest.indexOf(":");
  if (sep <= 0 || sep === rest.length - 1) return null;
  return rest.slice(0, sep);
}

/** 生成跨机房间号（组织前缀是服务端授权的依据，不能省略）。 */
export function generateOrgRoomId(orgId: string): string {
  return `org:${orgId}:room-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
}

/**
 * HTTP 端点认证。两条可信路径，其余一律 401：
 * - 有效的组织成员令牌 → 返回身份（跨机成员）；
 * - 本机界面令牌（command-server 校验后传入 trustedLocal）→ 身份为 null 的本机连接。
 * /health 不做认证。本机界面同样必须带令牌：回环地址不代表请求来自本应用，
 * 浏览器里的任意网页都能对 127.0.0.1 发 POST。
 */
export function authorizeHttpRequest(input: {
  orgToken?: string | null;
  trustedLocal: boolean;
}): { ok: boolean; identity: OrgSignalIdentity | null; error?: string } {
  const identity = resolveOrgSignalToken(input.orgToken);
  if (identity) return { ok: true, identity };
  if (input.trustedLocal) return { ok: true, identity: null };
  return { ok: false, identity: null, error: "需要本机界面令牌或有效的组织成员令牌" };
}

/**
 * 跨机 RPC 的方法分级：fail-closed，默认拒绝。
 *
 * member 白名单只开放协作必需、且不触及宿主机执行面的方法：
 * - 读会话列表 / 加入会话 / 推流状态；
 * - whoami：查看令牌对应的身份；
 * - 组织共享任务池的读写（角色与归属范围由 org-tasks 内部的门禁再判一次，
 *   写入范围仅限 org_tasks 表，不会在宿主机执行任何命令）。
 * 其余一律要求 admin 及以上 —— 特别是：
 * - executeRecordingStep：在宿主机上执行任意命令
 * - requestControl / grantControl / revokeControl：远控
 * - startScreenStream：屏幕隐私
 * - approveDraft / induceSkill：改动组织技能资产
 * - listRecordings：读取宿主机终端历史
 * 新增高危方法时**不在此登记即默认 admin**，无需修改本清单。
 */
const MEMBER_ALLOWED_RPC = new Set<string>([
  "ping",
  "whoami",
  "listPendingDrafts",
  "listCommandSessions",
  "joinCommandSession",
  "leaveCommandSession",
  "getScreenStreamStatus",
  "listOrgTasks",
  "createOrgTask",
  "claimOrgTask",
  "assignOrgTask",
  "updateOrgTaskStatus",
  // 名单对成员可见（令牌字段由 listOrgMembers 自己剥掉），任务记录按任务可见性放行。
  "listOrgMembers",
  "listOrgTaskEvents",
  // 退出组织是成员的自助动作，身份由令牌反查，不读请求体。
  "leaveOrg",
  // 控制状态只读：成员在指挥中心需要看到"这间房正在被谁控制"，
  // 否则界面每 3 秒问一次、每次都被拒，既刷日志又让状态栏一直是空的。
  "getControlChannelStatus",
]);

/** 非回环 RPC 调用的角色门禁：member 只能进白名单，admin/owner 全放行。 */
export function canInvokeRemoteRpc(
  identity: OrgSignalIdentity,
  method: string,
): { ok: boolean; error?: string } {
  if (identity.role === "owner" || identity.role === "admin") return { ok: true };
  if (MEMBER_ALLOWED_RPC.has(method)) return { ok: true };
  return {
    ok: false,
    error: `member 角色无权调用 ${method}（需要 admin 及以上）`,
  };
}

export interface RoomAuthorization {
  ok: boolean;
  orgId?: string;
  error?: string;
}

/**
 * 校验令牌身份能否加入房间。
 *
 * - 回环连接沿用旧规则（任意 roomId，本机自己玩）。
 * - 非回环必须具备合法令牌 + `org:<orgId>:<room>` 房间名 + 对应组织成员身份。
 * - member 的部门/项目归属交给统一门禁 assertOrgAccess 判定，角色规则不在这里重复实现。
 */
export function authorizeRoom(input: {
  identity: OrgSignalIdentity | null;
  roomId: string | undefined;
  loopback: boolean;
  departmentId?: string;
  projectId?: string;
}): RoomAuthorization {
  if (input.loopback) return { ok: true };
  if (!input.identity) return { ok: false, error: "跨机连接必须携带有效的组织成员令牌" };

  const orgId = orgFromRoomId(input.roomId);
  if (!orgId) return { ok: false, error: "跨机房间名必须为 org:<orgId>:<room>" };
  if (orgId !== input.identity.orgId) {
    return { ok: false, error: "令牌所属组织与房间组织不一致" };
  }

  const projectId = input.projectId ?? input.identity.projectIds[0];
  const check = assertOrgAccess({
    orgId,
    accountId: input.identity.accountId,
    action: "org:read",
    scope: input.departmentId ? "department" : projectId ? "project" : undefined,
    departmentId: input.departmentId,
    projectId,
  });
  if (!check.ok) return { ok: false, error: check.error };
  return { ok: true, orgId };
}

/**
 * 远控类信令（键鼠事件、授权 / 撤销控制）只能由 admin 及以上发出。
 *
 * 转发本身不执行任何操作，但一旦被控端接上执行器，伪造的 input-event 就是远程操控主机。
 * 这里在转发前按角色拦截：本机界面连接不受限，member 一律拒绝。
 */
const CONTROL_MESSAGE_TYPES = new Set<string>([
  "input-event",
  "control-request",
  "control-grant",
  "control-revoke",
]);

export function isControlMessage(type: string | undefined): boolean {
  return Boolean(type) && CONTROL_MESSAGE_TYPES.has(type as string);
}

export function canSendControlMessage(
  identity: OrgSignalIdentity | null,
  trustedLocal: boolean,
): boolean {
  if (trustedLocal && !identity) return true;
  return Boolean(identity) && canInvokeRemoteRpc(identity as OrgSignalIdentity, "control").ok;
}
