/**
 * 跨机信令令牌测试：签发/反查/吊销/越权房间。
 *
 * 这里锁死的是安全边界——任何一条失败都意味着局域网设备可以绕过成员体系。
 */
import { afterAll, describe, expect, test } from "bun:test";
import { eq } from "drizzle-orm";
import { deviceDb } from "./db";
import { orgMembers } from "./db/device-schema";
import { withInternalViewer, createOrg, ensureOrgForLegacyData } from "./org-access";
import { getGuestAccountId } from "./paths";
import {
  authorizeHttpRequest,
  authorizeRoom,
  canInvokeRemoteRpc,
  canSendControlMessage,
  generateOrgRoomId,
  isControlMessage,
  isLoopbackAddress,
  ORG_SIGNAL_TOKEN_HEADER,
  ORG_SIGNAL_TOKEN_TTL_MS,
  issueOrgSignalToken,
  orgFromRoomId,
  orgSignalTokenHash,
  resolveOrgSignalToken,
  resolveOrgSignalTokenHash,
  revokeOrgSignalToken,
} from "./org-signal-token";
import { onOrgIdentityRevoked } from "./org-revoke-events";
import { setupTestOrg, teardownTestOrg, TEST_MEMBER } from "./org-test-helper";

const ORG = "test-org-signal";
const DEPT_A = "dept-a";
const DEPT_B = "dept-b";

setupTestOrg(ORG, [DEPT_A, DEPT_B]);

function tokenFor(accountId: string): string {
  const result = issueOrgSignalToken({ orgId: ORG, accountId });
  expect(result.ok).toBe(true);
  expect(result.token).toStartWith("ost-");
  return result.token!;
}

describe("org signal token", () => {
  test("owner 签发后令牌可反查成员身份", () => {
    const token = tokenFor(TEST_MEMBER);
    const identity = resolveOrgSignalToken(token);
    expect(identity).not.toBeNull();
    expect(identity!.orgId).toBe(ORG);
    expect(identity!.accountId).toBe(TEST_MEMBER);
    expect(identity!.role).toBe("member");
    expect(identity!.departmentId).toBe(DEPT_A);
  });

  test("member 不能签发令牌（需要 admin 及以上）", () => {
    const result = withInternalViewer(TEST_MEMBER, () =>
      issueOrgSignalToken({ orgId: ORG, accountId: getGuestAccountId() }),
    );
    expect(result.ok).toBe(false);
    expect(result.error).toContain("admin");
  });

  test("不存在的成员不能签发", () => {
    const result = issueOrgSignalToken({ orgId: ORG, accountId: "not-a-member" });
    expect(result.ok).toBe(false);
  });

  test("停用成员不能签发，已有令牌也立即失效", () => {
    const token = tokenFor(TEST_MEMBER);
    deviceDb
      .update(orgMembers)
      .set({ status: "disabled" })
      .where(eq(orgMembers.memberId, `${ORG}:${TEST_MEMBER}`))
      .run();
    try {
      expect(resolveOrgSignalToken(token)).toBeNull();
      expect(issueOrgSignalToken({ orgId: ORG, accountId: TEST_MEMBER }).ok).toBe(false);
    } finally {
      deviceDb
        .update(orgMembers)
        .set({ status: "active" })
        .where(eq(orgMembers.memberId, `${ORG}:${TEST_MEMBER}`))
        .run();
    }
  });

  test("吊销后令牌立即失效", () => {
    const token = tokenFor(TEST_MEMBER);
    expect(resolveOrgSignalToken(token)).not.toBeNull();
    const revoked = revokeOrgSignalToken({ orgId: ORG, accountId: TEST_MEMBER });
    expect(revoked.ok).toBe(true);
    expect(resolveOrgSignalToken(token)).toBeNull();
  });

  test("空令牌 / 非本系统前缀一律拒绝", () => {
    expect(resolveOrgSignalToken("")).toBeNull();
    expect(resolveOrgSignalToken(undefined)).toBeNull();
    expect(resolveOrgSignalToken("some-random-token")).toBeNull();
  });

  test("重新签发使旧令牌失效", () => {
    const oldToken = tokenFor(TEST_MEMBER);
    const newToken = tokenFor(TEST_MEMBER);
    expect(newToken).not.toBe(oldToken);
    expect(resolveOrgSignalToken(oldToken)).toBeNull();
    expect(resolveOrgSignalToken(newToken)).not.toBeNull();
  });

  test("回环地址判定覆盖 IPv4-mapped IPv6", () => {
    expect(isLoopbackAddress("127.0.0.1")).toBe(true);
    expect(isLoopbackAddress("::1")).toBe(true);
    expect(isLoopbackAddress("::ffff:127.0.0.1")).toBe(true);
    expect(isLoopbackAddress("192.168.1.20")).toBe(false);
    expect(isLoopbackAddress(undefined)).toBe(false);
  });
});

describe("跨机房间授权", () => {
  test("房间名解析只接受 org:<orgId>:<room>", () => {
    expect(orgFromRoomId(`org:${ORG}:room-1`)).toBe(ORG);
    expect(orgFromRoomId("room-1")).toBeNull();
    expect(orgFromRoomId("org::room-1")).toBeNull();
    expect(orgFromRoomId(`org:${ORG}:`)).toBeNull();
  });

  test("生成的房间号带组织前缀", () => {
    expect(generateOrgRoomId(ORG)).toStartWith(`org:${ORG}:`);
  });

  test("回环连接不做房间限制（兼容本机指挥中心）", () => {
    const auth = authorizeRoom({ identity: null, roomId: "room-plain", loopback: true });
    expect(auth.ok).toBe(true);
  });

  test("跨机无令牌一律拒绝", () => {
    const auth = authorizeRoom({
      identity: null,
      roomId: generateOrgRoomId(ORG),
      loopback: false,
    });
    expect(auth.ok).toBe(false);
    expect(auth.error).toContain("令牌");
  });

  test("跨机房间名缺组织前缀一律拒绝", () => {
    const token = tokenFor(TEST_MEMBER);
    const auth = authorizeRoom({
      identity: resolveOrgSignalToken(token),
      roomId: "room-plain",
      loopback: false,
    });
    expect(auth.ok).toBe(false);
    expect(auth.error).toContain("org:");
  });

  test("令牌所属组织与房间不一致时拒绝", () => {
    const token = tokenFor(TEST_MEMBER);
    const auth = authorizeRoom({
      identity: resolveOrgSignalToken(token),
      roomId: `org:another-org:room-1`,
      loopback: false,
    });
    expect(auth.ok).toBe(false);
    expect(auth.error).toContain("不一致");
  });

  test("合法成员凭令牌可加入本组织房间", () => {
    const token = tokenFor(TEST_MEMBER);
    const auth = authorizeRoom({
      identity: resolveOrgSignalToken(token),
      roomId: generateOrgRoomId(ORG),
      loopback: false,
    });
    expect(auth.ok).toBe(true);
    expect(auth.orgId).toBe(ORG);
  });

  test("member 的部门归属不匹配时拒绝", () => {
    const token = tokenFor(TEST_MEMBER);
    const auth = authorizeRoom({
      identity: resolveOrgSignalToken(token),
      roomId: generateOrgRoomId(ORG),
      loopback: false,
      departmentId: DEPT_B,
    });
    expect(auth.ok).toBe(false);
    expect(auth.error).toContain("部门");
  });
});

describe("HTTP 端点授权", () => {
  const auth = (orgToken?: string, trustedLocal = false) =>
    authorizeHttpRequest({ orgToken, trustedLocal });

  test("带本机界面令牌的请求放行，身份为空（本机连接）", () => {
    const result = auth(undefined, true);
    expect(result.ok).toBe(true);
    expect(result.identity).toBeNull();
  });

  test("不带任何凭据一律拒绝——回环地址本身不是凭据", () => {
    // 浏览器里的任意网页都能对 127.0.0.1 发 POST，所以"来源是本机"不能作为放行条件。
    const result = auth(undefined, false);
    expect(result.ok).toBe(false);
    expect(result.error).toContain("令牌");
  });

  test("无效令牌拒绝", () => {
    expect(auth("ost-fake-token").ok).toBe(false);
  });

  test("合法令牌放行并返回身份", () => {
    const token = tokenFor(TEST_MEMBER);
    const result = auth(token);
    expect(result.ok).toBe(true);
    expect(result.identity?.accountId).toBe(TEST_MEMBER);
    expect(result.identity?.orgId).toBe(ORG);
  });
});

describe("令牌有效期", () => {
  test("签发返回到期时间，默认 30 天", () => {
    const before = Date.now();
    const result = issueOrgSignalToken({ orgId: ORG, accountId: TEST_MEMBER });
    expect(result.ok).toBe(true);
    expect(result.expiresAt).toBeGreaterThanOrEqual(before + ORG_SIGNAL_TOKEN_TTL_MS - 1000);
    expect(result.expiresAt).toBeLessThanOrEqual(Date.now() + ORG_SIGNAL_TOKEN_TTL_MS + 1000);
  });

  test("过期令牌等同于不存在", () => {
    const token = tokenFor(TEST_MEMBER);
    expect(resolveOrgSignalToken(token)).not.toBeNull();
    // 把签发时间拨到有效期之外，模拟过了 30 天。
    deviceDb
      .update(orgMembers)
      .set({ signalTokenIssuedAt: Date.now() - ORG_SIGNAL_TOKEN_TTL_MS - 1000 })
      .where(eq(orgMembers.orgId, ORG))
      .run();
    expect(resolveOrgSignalToken(token)).toBeNull();
    expect(resolveOrgSignalTokenHash(orgSignalTokenHash(token))).toBeNull();
  });

  test("签发时间丢失的令牌视为无效", () => {
    const token = tokenFor(TEST_MEMBER);
    deviceDb
      .update(orgMembers)
      .set({ signalTokenIssuedAt: null })
      .where(eq(orgMembers.orgId, ORG))
      .run();
    expect(resolveOrgSignalToken(token)).toBeNull();
  });
});

describe("吊销会通知长连接断开", () => {
  test("吊销 / 重签都发出身份失效事件", () => {
    const seen: string[] = [];
    const off = onOrgIdentityRevoked((_orgId, accountId, reason) => {
      if (accountId === TEST_MEMBER) seen.push(reason);
    });
    try {
      tokenFor(TEST_MEMBER);
      const revoked = revokeOrgSignalToken({ orgId: ORG, accountId: TEST_MEMBER });
      expect(revoked.ok).toBe(true);
      tokenFor(TEST_MEMBER);
    } finally {
      off();
    }
    expect(seen).toEqual(["token_reissued", "token_revoked", "token_reissued"]);
  });

  test("订阅者抛错不影响其它订阅者，也不影响吊销本身", () => {
    let second = 0;
    const offA = onOrgIdentityRevoked(() => {
      throw new Error("订阅者出错");
    });
    const offB = onOrgIdentityRevoked(() => {
      second += 1;
    });
    try {
      expect(revokeOrgSignalToken({ orgId: ORG, accountId: TEST_MEMBER }).ok).toBe(true);
    } finally {
      offA();
      offB();
    }
    expect(second).toBe(1);
  });
});

describe("远控类信令按角色拦截", () => {
  const member = {
    orgId: ORG,
    accountId: TEST_MEMBER,
    role: "member" as const,
    departmentId: DEPT_A,
    projectIds: [],
  };
  const admin = { ...member, role: "admin" as const };

  test("远控消息类型被识别", () => {
    for (const type of ["input-event", "control-request", "control-grant", "control-revoke"]) {
      expect(isControlMessage(type)).toBe(true);
    }
    expect(isControlMessage("screen-frame")).toBe(false);
    expect(isControlMessage(undefined)).toBe(false);
  });

  test("本机界面可发；member 不可发；admin 可发", () => {
    expect(canSendControlMessage(null, true)).toBe(true);
    expect(canSendControlMessage(member, false)).toBe(false);
    expect(canSendControlMessage(admin, false)).toBe(true);
  });
});

describe("含冒号的组织不能签发跨机令牌", () => {
  test("房间名无法解析的组织只允许本机使用", () => {
    const badOrg = "bad:org";
    // 只有存量认领会产生带冒号的 orgId（前端历史上拿 accountId 当 orgId 用）；createOrg 直接拒绝。
    expect(createOrg({ orgId: badOrg }).ok).toBe(false);
    const owner = getGuestAccountId();
    expect(ensureOrgForLegacyData({ orgId: badOrg, contributorAccountIds: [owner] }).ok).toBe(true);
    try {
      const result = issueOrgSignalToken({ orgId: badOrg, accountId: owner });
      expect(result.ok).toBe(false);
      expect(result.error).toContain("冒号");
    } finally {
      teardownTestOrg(badOrg);
    }
  });
});

describe("跨机 RPC 角色门禁", () => {
  const identityFor = (role: "owner" | "admin" | "member") => ({
    orgId: ORG,
    accountId: "acc-1",
    role,
    departmentId: DEPT_A,
    projectIds: [],
  });

  test("member 只能调白名单低危方法", () => {
    const identity = identityFor("member");
    expect(canInvokeRemoteRpc(identity, "ping").ok).toBe(true);
    expect(canInvokeRemoteRpc(identity, "listCommandSessions").ok).toBe(true);
    expect(canInvokeRemoteRpc(identity, "joinCommandSession").ok).toBe(true);
    expect(canInvokeRemoteRpc(identity, "getScreenStreamStatus").ok).toBe(true);
  });

  test("member 可用共享任务池与 whoami，但读不到录制历史", () => {
    const identity = identityFor("member");
    for (const method of [
      "whoami",
      "listOrgTasks",
      "createOrgTask",
      "claimOrgTask",
      "updateOrgTaskStatus",
    ]) {
      expect(canInvokeRemoteRpc(identity, method).ok).toBe(true);
    }
    // /recordings 与 listRecordings 走同一个判定：终端历史属于宿主机隐私。
    expect(canInvokeRemoteRpc(identity, "listRecordings").ok).toBe(false);
  });

  test("member 调高危方法被拒：执行命令 / 远控 / 屏幕流", () => {
    const identity = identityFor("member");
    for (const method of [
      "executeRecordingStep",
      "startRecording",
      "approveDraft",
      "requestControl",
      "grantControl",
      "startScreenStream",
      "recordCommandSession",
    ]) {
      const check = canInvokeRemoteRpc(identity, method);
      expect(check.ok).toBe(false);
      expect(check.error).toContain("admin");
    }
  });

  test("member 调未登记方法也被拒（fail-closed 默认拒绝）", () => {
    const check = canInvokeRemoteRpc(identityFor("member"), "someFutureDangerousMethod");
    expect(check.ok).toBe(false);
  });

  test("admin 与 owner 全放行", () => {
    for (const role of ["admin", "owner"] as const) {
      expect(canInvokeRemoteRpc(identityFor(role), "executeRecordingStep").ok).toBe(true);
      expect(canInvokeRemoteRpc(identityFor(role), "startScreenStream").ok).toBe(true);
    }
  });
});

afterAll(() => teardownTestOrg(ORG));
