/**
 * 防"空壳回退"门禁：这些能力曾经表建好了、函数写好了，但没人调用。
 * 本测试用文本断言锁死调用链，任何一处被摘掉都立即失败（fail-closed）。
 */
import { describe, test, expect } from "bun:test";
import { readFileSync } from "fs";
import { join } from "path";

const BUN = join(import.meta.dir);
const VIEW = join(BUN, "../mainview/app");
const RPC = join(BUN, "rpc/index.ts");

function read(relative: string): string {
  return readFileSync(join(BUN, relative), "utf8");
}
function readView(relative: string): string {
  return readFileSync(join(VIEW, relative), "utf8");
}

describe("组织能力接线门禁（防止再次变成空壳）", () => {
  test("组织记忆/技能的身份不再信任前端 viewerAccountId", () => {
    for (const file of [
      "org-memory-sharing.ts",
      "org-skill-library.ts",
      "org-memory-retrieval.ts",
    ]) {
      const src = read(file);
      // 所有读路径必须走统一 filterVisible（内部做角色门禁）；身份必须来自 session。
      expect(src).toContain("filterVisible");
      expect(src).toContain("resolveViewerAccountId");
      // viewerAccountId 即便保留也只能是兼容字段，不能参与身份判断。
      expect(src).not.toMatch(/viewerAccountId\s*===\s*r\.sharedBy/);
      expect(src).not.toMatch(/=== req\.viewerAccountId/);
    }
    // 写路径必须显式校验
    expect(read("org-memory-sharing.ts")).toContain("assertOrgAccess");
    expect(read("org-skill-library.ts")).toContain("assertOrgAccess");
  });

  test("三个组织模块都必须经 org-access 门禁", () => {
    const access = read("org-access.ts");
    expect(access).toContain("export function assertOrgAccess");
    expect(access).toContain("export function filterVisible");
    expect(access).toContain("export function adoptLegacyOrgData");
    expect(access).toContain("export function withInternalViewer");
  });

  test("legacy 自动认领接进主入口启动序列", () => {
    const entry = read("index.ts");
    expect(entry).toContain("adoptLegacyOrgData");
    expect(entry).toContain("Legacy org adoption failed");
  });

  test("org_tasks 真正接进 Agent 工具和 RPC", () => {
    const tools = read("agent-tools.ts");
    expect(tools).toContain("createOrgTaskTool");
    expect(tools).toContain("createOrgTask(");
    expect(tools).toContain("claimOrgTask(");
    expect(tools).toContain("updateOrgTaskStatus(");
    const rpc = readFileSync(RPC, "utf8");
    expect(rpc).toContain("listOrgTasks: async");
  });

  test("Agent 类型注册真正持久化且被 task 工具消费", () => {
    const registry = read("agent-team-registry.ts");
    expect(registry).toMatch(/\.insert\(agentTypes\)/);
    expect(registry).toContain("deviceDb.select().from(agentTypes)"); // 启动恢复
    expect(registry).toContain("onConflictDoUpdate");
    const tools = read("agent-tools.ts");
    expect(tools).toContain("createAgentTypeTool(ctx)");
    expect(tools).toContain("normalizeAgentType(raw)");
    const agent = read("agent.ts");
    expect(agent).toContain("getAgentSpec(opts.subagentType)");
  });

  test("前端不再把 accountId 或 'default' 当 orgId", () => {
    const memoryView = readView("memory/org-memory-view.tsx");
    const skillsView = readView("skills/org-skill-library-view.tsx");
    for (const src of [memoryView, skillsView]) {
      expect(src).toContain("listMyOrgs");
      expect(src).not.toContain("orgId: \"default\"");
      expect(src).not.toContain("viewerAccountId: orgId");
    }
  });

  test("设备库兜底建表覆盖全部新表（对账分支下迁移可能不重放）", () => {
    const dbIndex = read("db/index.ts");
    for (const table of ["orgs", "org_members", "org_units", "org_tasks", "agent_types"]) {
      expect(dbIndex).toContain(`CREATE TABLE IF NOT EXISTS ${table}`);
    }
  });

  test("跨机信令：非回环必须走令牌与房间授权，不能只靠 CORS", () => {
    const server = read("command-server.ts");
    expect(server).toContain("isLoopbackAddress");
    expect(server).toContain("resolveOrgSignalToken");
    expect(server).toContain("authorizeHttpRequest");
    expect(server).toContain("authorizeRoom");
    // 跨机 RPC 必须按角色分级：/rpc 处理器里先过 canInvokeRemoteRpc，通过后才到 handleCommandRPC。
    expect(server).toContain("canInvokeRemoteRpc");
    expect(server).toContain("rpc.role.denied");
    expect(server).toMatch(
      /if \(identity\) \{[\s\S]{0,400}canInvokeRemoteRpc\(identity, method\)[\s\S]{0,1200}handleCommandRPC\(/,
    );
    // 跨机身份只来自令牌反查；身份与 remote 标记显式传给 RPC，绝不取自请求体。
    expect(server).toMatch(/handleCommandRPC\(method, body\?\.params, \{[\s\S]{0,200}accountId: identity\?\.accountId \?\? currentAccountId\(\)/);
    expect(server).toContain('msg.type !== "auth"');
    expect(server).toContain("getPeerRoom(peerId)");
    expect(server).toContain("getPeerRoom(msg.to)");
    // 默认必须回环；非回环监听只能来自显式设置。
    expect(server).toContain('return "127.0.0.1"');
  });

  test("回环地址不是凭据：/rpc、/recordings、WebSocket 一律要本机界面令牌或成员令牌", () => {
    const server = read("command-server.ts");
    expect(server).toContain("getLocalUiToken");
    // /rpc 与 /recordings 共用同一次认证，认证失败的分支必须出现在两者之前且返回 401。
    expect(server).toMatch(/isLocalUiToken\(req\.headers\.get\(LOCAL_UI_TOKEN_HEADER\)\)[\s\S]{0,500}status: 401/);
    const rpcIndex = server.indexOf('url.pathname === "/rpc"');
    const recordingsIndex = server.indexOf('url.pathname === "/recordings"');
    const authIndex = server.indexOf("authorizeHttpRequest({");
    expect(authIndex).toBeGreaterThan(-1);
    expect(authIndex).toBeLessThan(rpcIndex);
    expect(authIndex).toBeLessThan(recordingsIndex);
    // /recordings 的角色判定与 listRecordings 走同一个门禁。
    expect(server).toMatch(/url\.pathname === "\/recordings"[\s\S]{0,600}canInvokeRemoteRpc\(identity, "listRecordings"\)/);
    // WebSocket 握手同样认本机界面令牌。
    expect(server).toMatch(/msg\.type !== "auth"[\s\S]{0,900}isLocalUiToken\(localToken\)/);
    // 远控类消息在转发前按角色拦截。
    expect(server).toContain("canSendControlMessage(data.identity, trustedLocal)");
  });

  test("吊销与停用必须踢掉在途连接，不能只对下一次握手生效", () => {
    const server = read("command-server.ts");
    expect(server).toContain("onOrgIdentityRevoked(");
    expect(server).toContain("resolveOrgSignalTokenHash");
    // 停用成员（org-access）与吊销令牌（org-signal-token）都要触发事件。
    for (const file of ["org-access.ts", "org-signal-token.ts"]) {
      expect(read(file)).toContain("emitOrgIdentityRevoked(");
    }
    // 心跳：半开连接要能被发现，不能靠对端自己掉线。
    expect(server).toContain("setInterval(");
    expect(server).toContain("data.terminate()");
  });

  test("房间归属以服务端记录为准，后来的 join 不带部门字段不能跳过校验", () => {
    const server = read("command-server.ts");
    const join = server.slice(server.indexOf('if (msg.type === "join")'));
    const body = join.slice(0, join.indexOf("if (!auth.ok)"));
    expect(body.indexOf("getRoomScope(roomId)")).toBeGreaterThan(-1);
    expect(body.indexOf("getRoomScope(roomId)")).toBeLessThan(body.indexOf("msg.departmentId"));
    expect(body).toContain("declareRoomScope(");
  });

  test("跨机 RPC 分级必须是白名单默认拒绝，不能是黑名单", () => {
    const token = read("org-signal-token.ts");
    expect(token).toContain("canInvokeRemoteRpc");
    expect(token).toContain("MEMBER_ALLOWED_RPC");
    // fail-closed 的结构特征：先放行 owner/admin，再查白名单，最后拒绝。
    const fn = token.slice(token.indexOf("export function canInvokeRemoteRpc"));
    const body = fn.slice(0, fn.indexOf("export interface RoomAuthorization"));
    expect(body).toMatch(/owner|admin/);
    expect(body).toContain("MEMBER_ALLOWED_RPC.has");
    // 高危方法不得出现在 member 白名单里。
    for (const dangerous of [
      "executeRecordingStep",
      "startScreenStream",
      "grantControl",
      "approveDraft",
    ]) {
      expect(body).not.toContain(`"${dangerous}"`);
    }
  });

  test("令牌反查必须复用统一门禁且只存哈希", () => {
    const token = read("org-signal-token.ts");
    expect(token).toContain("assertOrgAccess");
    expect(token).toContain('createHash("sha256")');
    expect(token).toContain("member.status !== \"active\"");
    expect(token).not.toMatch(/accountId\s*:\s*msg\./);
  });

  test("前端信令必须先 auth、携带令牌头并补齐组织房间前缀", () => {
    const client = readFileSync(
      join(BUN, "../mainview/lib/command-client.ts"),
      "utf8",
    );
    expect(client).toContain('type: "auth"');
    expect(client).toContain("ORG_SIGNAL_TOKEN_HEADER");
    expect(client).toContain("LOCAL_UI_TOKEN_HEADER");
    expect(client).toContain("scopeRoomId");
    expect(client).toContain("auth-ok");
    // 房间前缀以服务端返回的身份为准（成员机器上本机库反查恒为空）。
    expect(client).toContain("this.serverIdentity?.orgId");
    // 连接地址与绑定地址分开：连接用 connectHost，绑定地址只作回退。
    expect(client).toContain("connectHost");
    // 待发队列必须有上限。
    expect(client).toContain("MAX_PENDING");
  });

  test("指挥中心界面用加入后的房间名推流，不能另拼一个裸房间号", () => {
    const screen = readView("command-screen.tsx");
    expect(screen).toContain("signaling.join(roomId, \"commander\", \"desk05-commander\") || roomId");
    expect(screen).not.toMatch(/setActiveRoom\(roomId\)/);
    // 服务端拒绝（握手失败 / 房间拒绝）必须反馈到界面并退出房间状态。
    expect(screen).toMatch(/msg\.type === "auth-error"[\s\S]{0,400}setActiveRoom\(null\)/);
  });

  test("组织管理界面不是空壳：停用/改角色/归属、组织切换、任务流转都在界面上", () => {
    const view = readView("memory/org-manage-view.tsx");
    // 组织切换：多个组织时能选，不是永远只取第一个。
    expect(view).toContain("listMyOrgs");
    expect(view).toContain("selectedOrgId");
    // 成员管理：停用 / 恢复 / 角色 / 部门 / 项目归属必须能改。
    expect(view).toContain("setOrgMemberStatus");
    expect(view).toContain("addOrgMember");
    expect(view).toContain("departmentId");
    expect(view).toContain("projectIds");
    // 界面不能自己判断"能不能改"就算数：角色高于自己的行要禁用编辑。
    expect(view).toContain("ROLE_RANK");
    // 任务状态流转复用 shared 状态机，不另写一套。
    expect(view).toContain("nextOrgTaskStatuses");
    expect(view).toContain("isOrgTaskTerminal");
    // 成员模式下任务走跨机 RPC，否则远端成员看到的是自己机器上的空任务池。
    expect(view).toMatch(/commandRpc\("listOrgTasks"/);
    expect(view).toMatch(/commandRpc\("claimOrgTask"/);
    expect(view).toMatch(/commandRpc\("updateOrgTaskStatus"/);
    // 连接地址可配：作为成员加入别人的指挥机。
    expect(view).toContain("setCommandServerConnectHost");
    // 吊销后要能立刻看到反馈。
    expect(view).toContain("revokeOrgSignalToken");
  });

  test("任务变更由服务端广播，不靠成员端高频轮询", () => {
    const server = read("command-server.ts");
    expect(server).toContain("export function broadcastOrgTaskChange");
    expect(server).toContain("ORG_TASK_MUTATIONS");
    // 广播只能发给同组织的成员连接（以及本机界面），不能全服广播。
    const fn = server.slice(server.indexOf("export function broadcastOrgTaskChange"));
    const body = fn.slice(0, fn.indexOf("const ORG_TASK_MUTATIONS"));
    expect(body).toContain("data.identity.orgId !== orgId");
    expect(body).toContain('type: "org-task-changed"');
    // 写操作成功后必须真的调它。
    expect(server).toMatch(/ORG_TASK_MUTATIONS\.has\(method\)[\s\S]{0,600}broadcastOrgTaskChange\(/);
    const view = readView("memory/org-manage-view.tsx");
    expect(view).toContain('msg.type === "org-task-changed"');
    expect(view).toContain("invalidateQueries");
  });

  test("任务写操作是条件更新（CAS），不会被并发覆盖", () => {
    const tasks = read("org-tasks.ts");
    // 认领：只在 pending 上抢，且按读到的 assignee 做条件
    const claim = tasks.slice(tasks.indexOf("export function claimOrgTask"));
    expect(claim).toMatch(/if \(task\.status !== "pending"\)/);
    expect(claim).toMatch(/eq\(orgTasks\.status, "pending"\)/);
    expect(claim).toContain("claimed.length === 0");
    // 流转：按读到的旧状态做 CAS
    const flow = tasks.slice(tasks.indexOf("export function updateOrgTaskStatus"));
    expect(flow).toMatch(/eq\(orgTasks\.status, task\.status\)/);
    expect(flow).toContain("changed.length === 0");
    // 认领不能再把终态任务写回 in_progress
    expect(claim).toMatch(/status: "in_progress"/);
  });

  test("名单对成员可见，但令牌字段只给 admin+", () => {
    const access = read("org-access.ts");
    const fn = access.slice(access.indexOf("export function listOrgMembers"));
    // 不能再按"是不是管理员"把名单裁成自己一行
    expect(fn).not.toMatch(/safe\.filter\(\(m\) => m\.accountId === accountId\)/);
    expect(fn).toContain("signalTokenIssuedAt: privileged ? issuedAt ?? null : null");
    const token = read("org-signal-token.ts");
    const allow = token.slice(token.indexOf("MEMBER_ALLOWED_RPC"));
    expect(allow).toContain('"listOrgMembers"');
    expect(allow).toContain('"listOrgTaskEvents"');
  });

  test("任务写操作都留审计，且按任务可见性放行", () => {
    const tasks = read("org-tasks.ts");
    const create = tasks.slice(tasks.indexOf("export function createOrgTask"), tasks.indexOf("function getActiveMember"));
    expect(create).toContain('action: "created"');
    const claim = tasks.slice(tasks.indexOf("export function claimOrgTask"), tasks.indexOf("export function updateOrgTaskStatus"));
    expect(claim).toContain('action: "claimed"');
    const flow = tasks.slice(tasks.indexOf("export function updateOrgTaskStatus"), tasks.indexOf("export function listOrgTasks"));
    expect(flow).toContain('action: "status_changed"');
    // 读路径复用任务可见性，不另写过滤
    const events = tasks.slice(tasks.indexOf("export function listOrgTaskEvents"));
    expect(events).toContain("loadTaskForActor(taskId, accountId)");
    const view = readView("memory/org-manage-view.tsx");
    expect(view).toContain('commandRpc("listOrgTaskEvents"');
    expect(view).toContain('commandRpc("listOrgMembers"');
  });

  test("移除成员是硬删除且要二次确认；退出组织只信调用方身份", () => {
    const access = read("org-access.ts");
    const remove = access.slice(access.indexOf("export function removeOrgMember"), access.indexOf("export function leaveOrg"));
    expect(remove).toContain("deviceDb.delete(orgMembers)");
    expect(remove).toContain('"member_removed"');
    expect(remove).toContain("最后一个 owner");
    const leave = access.slice(access.indexOf("export function leaveOrg"), access.indexOf("export function createOrgUnit"));
    expect(leave).toContain('"member_left"');
    // 跨机退出不能读请求体里的 accountId
    const rpc = read("rpc/command-rpc.ts");
    const leaveCase = rpc.slice(rpc.indexOf('case "leaveOrg"'), rpc.indexOf('case "listOrgTaskEvents"'));
    expect(leaveCase).toContain("caller.accountId");
    expect(leaveCase).not.toContain("params.accountId");
    // 界面必须二次确认，不能一点就删
    const view = readView("memory/org-manage-view.tsx");
    expect(view).toContain("org.member.removeConfirm");
    expect(view).toContain("org.member.leaveConfirm");
  });

  test("改派：写操作、广播、界面三处都接上，且不能绕过成员校验", () => {
    const tasks = read("org-tasks.ts");
    const assign = tasks.slice(tasks.indexOf("export function assignOrgTask"), tasks.indexOf("export function updateOrgTaskStatus"));
    expect(assign).toContain("getActiveMember");
    expect(assign).toContain('action: "assigned"');
    expect(assign).toMatch(/eq\(orgTasks\.assigneeAccountId, task\.assigneeAccountId/);
    const server = read("command-server.ts");
    expect(server).toMatch(/ORG_TASK_MUTATIONS = new Set\(\[[\s\S]{0,200}"assignOrgTask"/);
    const view = readView("memory/org-manage-view.tsx");
    expect(view).toContain('commandRpc("assignOrgTask"');
    expect(view).toContain("canAssign");
    const rpc = read("rpc/command-rpc.ts");
    expect(rpc).toContain('case "assignOrgTask"');
  });

  test("成员列表不把令牌哈希交给界面", () => {
    const access = read("org-access.ts");
    const fn = access.slice(access.indexOf("export function listOrgMembers"));
    expect(fn).toMatch(/signalTokenHash: .*\? "1" : ""/);
  });

  test("可见范围只取成员记录：请求里的部门 / 项目只能缩小、不能扩大", () => {
    const access = read("org-access.ts");
    const fn = access.slice(access.indexOf("export function filterVisible"));
    const body = fn.slice(0, fn.indexOf("/** 组织内处于 active"));
    // 旧实现的特征：拿请求里的 access.departmentId 当成员归属来比对。
    expect(body).not.toMatch(/=== access\.departmentId/);
    expect(body).not.toMatch(/=== access\.projectId/);
    expect(body).toContain("myDept");
    expect(body).toContain("myProjects.has(");
    // 指派给自己的行必须可见。
    expect(body).toContain("assigneeOf?.(row) === accountId");
    // 没有部门的成员不能访问部门范围。
    const gate = access.slice(access.indexOf("export function assertOrgAccess"));
    expect(gate).not.toMatch(/if \(member\.departmentId && member\.departmentId !== access\.departmentId\)/);
    expect(gate).toContain('(member.departmentId ?? "") !== access.departmentId');
  });

  test("成员管理没有绕过入口：重新添加不能降级 owner，且保住最后一个 owner", () => {
    const access = read("org-access.ts");
    expect(access).toContain("countActiveOwners(");
    expect(access).toContain("不能改动角色高于自己的成员");
    expect(access).toContain("不能降级最后一个 owner");
    expect(access).toContain("不能停用最后一个 owner");
    expect(access).toContain("export function validateOrgId");
  });

  test("任务状态在运行时校验，跨机入口与本机 RPC 同样生效", () => {
    const flow = read("../shared/org-task-flow.ts");
    expect(flow).toContain("export function canTransitionOrgTask");
    expect(flow).toContain("export function isOrgTaskStatus");
    // 状态机不能依赖主进程模块，否则界面没法共用同一张迁移表。
    expect(flow).not.toMatch(/from "\.\.?\/bun\/|from "\.\/db"/);
    const tasks = read("org-tasks.ts");
    expect(tasks).toContain('from "../shared/org-task-flow"');
    expect(tasks).toContain("canTransitionOrgTask(task.status, input.status)");
    // pending 不能直接完成。
    expect(flow).toMatch(/pending: \["failed"\]/);
    const rpc = read("rpc/command-rpc.ts");
    expect(rpc).toContain('case "updateOrgTaskStatus"');
    expect(rpc).toContain("actorAccountId: caller?.accountId");
    // 跨机调用方不能带入本机账号库的 conversationId。
    expect(rpc).toContain("caller?.remote ? undefined");
  });

  test("跨机配置 RPC 已暴露且默认绑定回环", () => {
    const rpc = readFileSync(RPC, "utf8");
    for (const method of [
      "getCommandServerConfig",
      "setCommandServerHost",
      "setCommandServerConnectHost",
      "issueOrgSignalToken",
      "revokeOrgSignalToken",
    ]) {
      expect(rpc).toContain(`${method}: async`);
    }
    const settings = read("db/settings.ts");
    expect(settings).toContain('COMMAND_SERVER_HOST: "127.0.0.1"');
    // 连接地址默认为空 = 连本机；只有成员显式填了指挥机 IP 才连到别人的机器。
    expect(settings).toContain('COMMAND_SERVER_CONNECT_HOST: ""');
    // 本机界面令牌经主进程 RPC 下发给 webview。
    expect(rpc).toContain("localToken: getLocalUiToken()");
  });
});
