import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2Icon, PlusIcon } from "lucide-react";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { rpcClient } from "@lib/rpc";
import { commandRpc, refreshCommandServerConfig, signaling } from "@lib/command-client";
import { useT } from "@stores/ui-lang";
import { isOrgTaskTerminal, nextOrgTaskStatuses } from "../../../shared/org-task-flow";

type OrgRole = "owner" | "admin" | "member";
type OrgMember = NonNullable<
  NonNullable<Awaited<ReturnType<typeof rpcClient.listOrgMembers>>>["members"]
>[number];
type TaskRow = Awaited<ReturnType<typeof rpcClient.listOrgTasks>>[number];
type TaskEvent = NonNullable<Awaited<ReturnType<typeof rpcClient.listOrgTaskEvents>>["events"]>[number];

const TASK_POLL_MS = 5000;
const ROLE_RANK: Record<OrgRole, number> = { member: 0, admin: 1, owner: 2 };

/** 成员列表统一按数组处理。 */
function memberList(members: { members?: OrgMember[] } | undefined): OrgMember[] {
  return members?.members ?? [];
}

/** 谁能认领：无人认领、或就是指派给自己；admin+ 可以代领已指派的任务。 */
function canClaimTask(task: TaskRow, me: string, myRole: OrgRole | null): boolean {
  if (!task.assigneeAccountId || task.assigneeAccountId === me) return true;
  return myRole === "owner" || myRole === "admin";
}

/** 成员行的可编辑字段；projectIds 在库里是 JSON 字符串，界面上按逗号分隔编辑。 */
type MemberDraft = { role: OrgRole; departmentId: string; projectIds: string };

function draftFrom(m: OrgMember): MemberDraft {
  let projects = "";
  try {
    const parsed = JSON.parse(m.projectIds || "[]") as unknown;
    projects = Array.isArray(parsed) ? parsed.join(", ") : "";
  } catch {
    projects = "";
  }
  return { role: m.role, departmentId: m.departmentId, projectIds: projects };
}

function splitProjects(raw: string): string[] {
  return raw
    .split(/[,，\s]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/**
 * 组织管理：创建 / 切换组织、成员与归属、停用与角色、跨机令牌、团队任务。
 *
 * 身份与角色校验全部在主进程 org-access 完成，前端只负责收集输入与展示结果——
 * 这里的"能不能改"只是界面提示，不是安全边界。
 *
 * 任务池有两种来源：
 * - 本机模式：读写本机设备库（本机账号）；
 * - 成员模式（配置了连接地址）：读写指挥机的共享任务池，经 command-server 的 RPC，
 *   身份由成员令牌反查。任务池每 5 秒轮询一次，其他人新建 / 认领的任务会自动出现。
 */
export function OrgManageView() {
  const t = useT();
  const queryClient = useQueryClient();
  const [newOrgId, setNewOrgId] = useState("");
  const [selectedOrgId, setSelectedOrgId] = useState("");
  const [memberAccountId, setMemberAccountId] = useState("");
  const [memberRole, setMemberRole] = useState<OrgRole>("member");
  const [taskDescription, setTaskDescription] = useState("");
  const [hostDraft, setHostDraft] = useState<string | null>(null);
  const [connectDraft, setConnectDraft] = useState<string | null>(null);
  const [tokenInput, setTokenInput] = useState("");
  const [issued, setIssued] = useState<{ accountId: string; token: string; expiresAt?: number } | null>(null);
  const [drafts, setDrafts] = useState<Record<string, MemberDraft>>({});
  const [statusPick, setStatusPick] = useState<Record<string, string>>({});
  const [eventsFor, setEventsFor] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const showNotice = (text: string) => {
    setError("");
    setNotice(text);
    window.setTimeout(() => setNotice(""), 4000);
  };

  const { data: orgs, isLoading } = useQuery({
    queryKey: ["my-orgs"],
    queryFn: () => rpcClient.listMyOrgs(undefined),
  });
  // 组织切换：显式选中的优先，否则取第一个。
  const orgId = orgs?.some((o) => o.orgId === selectedOrgId)
    ? selectedOrgId
    : (orgs?.[0]?.orgId ?? "");

  const { data: commandConfig, refetch: refetchCommandConfig } = useQuery({
    queryKey: ["command-server-config"],
    queryFn: () => refreshCommandServerConfig(),
  });
  const remote = Boolean(commandConfig?.remote);
  // 远端没有本机组织记录时，用服务端确认的身份里的组织。
  const taskOrgId = orgId || commandConfig?.identity?.orgId || "";

  // 名单对全体成员可见：远端的 member 也能看到队友，否则不知道自己能被谁指派。
  const { data: members } = useQuery({
    queryKey: ["org-members", taskOrgId, remote],
    enabled: Boolean(taskOrgId),
    // 名单在指挥机上被改动时本机收不到推送，远端按任务池同一节奏兜底重拉；
    // 否则别人加了人、改了角色，成员端会一直看到旧名单（还会以为自己的权限没变）。
    refetchInterval: remote ? 30000 : undefined,
    queryFn: async () => {
      if (!remote) return rpcClient.listOrgMembers({ orgId: taskOrgId });
      const r = await commandRpc("listOrgMembers", { orgId: taskOrgId });
      if (!r.ok) throw new Error(String(r.error ?? `HTTP ${r.status}`));
      return { ok: true as const, members: r.members as OrgMember[] };
    },
  });

  const me = remote ? (commandConfig?.identity?.accountId ?? "") : (commandConfig?.localAccountId ?? "");
  // 角色优先按名单里的现状判：令牌里那份是建连时签的，被降级后还写着 admin，
  // 界面会一直露出管理员按钮（服务端仍会拒，但用户会以为是 bug）。
  const rosterRole = memberList(members).find((m) => m.accountId === me)?.role as OrgRole | undefined;
  const myRole: OrgRole | null = remote
    ? (rosterRole ?? ((commandConfig?.identity?.role as OrgRole | undefined) ?? null))
    : (rosterRole ?? null);
  const canManage = myRole === "owner" || myRole === "admin";
  // 不能改动角色高于自己的成员（与主进程 addOrgMember 的规则一致）。
  const canEdit = (target: OrgRole): boolean =>
    myRole !== null && ROLE_RANK[myRole] >= ROLE_RANK[target];

  const { data: tasks } = useQuery({
    queryKey: ["org-tasks", taskOrgId, remote],
    enabled: Boolean(taskOrgId),
    // 远端靠服务端广播（见下方 effect），轮询只作兜底：信令没建起来时也不至于一直看旧数据。
    refetchInterval: remote ? 30000 : TASK_POLL_MS,
    queryFn: async (): Promise<TaskRow[]> => {
      if (!remote) return rpcClient.listOrgTasks({ orgId: taskOrgId });
      const r = await commandRpc("listOrgTasks", { orgId: taskOrgId });
      if (!r.ok) throw new Error(String(r.error ?? `HTTP ${r.status}`));
      return r.tasks as TaskRow[];
    },
  });

  // 单任务变更记录：可见性由主进程按"这个人能不能看这个任务"判定，前端只展示。
  const { data: taskEvents } = useQuery({
    queryKey: ["org-task-events", eventsFor, remote],
    enabled: Boolean(eventsFor),
    queryFn: async (): Promise<TaskEvent[]> => {
      const r = remote
        ? await commandRpc("listOrgTaskEvents", { orgId: taskOrgId, taskId: eventsFor })
        : await rpcClient.listOrgTaskEvents({ orgId: taskOrgId, taskId: eventsFor });
      if (!r.ok) throw new Error(String(r.error ?? ""));
      return (r.events ?? []) as TaskEvent[];
    },
  });

  // 成员模式：任务池在指挥机上，别人新建 / 认领 / 推进后由服务端推一帧，收到就重拉。
  // 连接目标（connectHost）变化时要重新建连，否则连的还是上一台机器。
  useEffect(() => {
    if (!remote) return;
    signaling.connect();
    return signaling.onMessage((msg) => {
      if (msg.type === "org-task-changed") {
        void queryClient.invalidateQueries({ queryKey: ["org-tasks"] });
        // 展开着的"变更记录"也得跟着刷，否则刚被人改过的任务还显示旧的审计尾巴。
        void queryClient.invalidateQueries({ queryKey: ["org-task-events"] });
      }
    });
  }, [remote, commandConfig?.connectHost, queryClient]);

  // 成员列表变化时补齐草稿；用户正在编辑的行不被覆盖。
  useEffect(() => {
    const list = memberList(members);
    if (list.length === 0) return;
    setDrafts((prev) => {
      const next: Record<string, MemberDraft> = {};
      for (const m of list) next[m.accountId] = prev[m.accountId] ?? draftFrom(m);
      return next;
    });
  }, [members]);

  const refreshAll = () => {
    void queryClient.invalidateQueries({ queryKey: ["my-orgs"] });
    void queryClient.invalidateQueries({ queryKey: ["org-members"] });
    void queryClient.invalidateQueries({ queryKey: ["org-tasks"] });
    void queryClient.invalidateQueries({ queryKey: ["org-task-events"] });
    void queryClient.invalidateQueries({ queryKey: ["org-memory"] });
    void queryClient.invalidateQueries({ queryKey: ["org-skills"] });
  };

  const report = (result: { ok: boolean; error?: string }, successText?: string): boolean => {
    if (!result.ok) {
      setNotice("");
      setError(result.error ?? "");
      return false;
    }
    if (successText) showNotice(successText);
    return true;
  };

  const createOrg = useMutation({
    mutationFn: (id: string) => rpcClient.createOrg({ orgId: id, name: id }),
    onSuccess: (result) => {
      if (report(result, t("org.saved"))) {
        setNewOrgId("");
        refreshAll();
      }
    },
  });

  const addMember = useMutation({
    mutationFn: () =>
      rpcClient.addOrgMember({
        orgId,
        accountId: memberAccountId.trim(),
        role: myRole === "owner" ? memberRole : "member",
      }),
    onSuccess: (result) => {
      if (report(result, t("org.saved"))) {
        setMemberAccountId("");
        refreshAll();
      }
    },
  });

  /** 保存成员的角色与归属：只传改动的字段，未填的保留原值。 */
  const saveMember = useMutation({
    mutationFn: (input: { accountId: string; draft: MemberDraft }) =>
      rpcClient.addOrgMember({
        orgId,
        accountId: input.accountId,
        role: input.draft.role,
        departmentId: input.draft.departmentId.trim(),
        projectIds: splitProjects(input.draft.projectIds),
      }),
    onSuccess: (result) => {
      if (report(result, t("org.saved"))) refreshAll();
    },
  });

  const toggleMember = useMutation({
    mutationFn: (input: { accountId: string; status: "active" | "disabled" }) =>
      rpcClient.setOrgMemberStatus({ orgId, ...input }),
    onSuccess: (result) => {
      if (report(result, t("org.saved"))) refreshAll();
    },
  });

  const createTask = useMutation({
    mutationFn: async () => {
      const description = taskDescription.trim();
      return remote
        ? commandRpc("createOrgTask", { orgId: taskOrgId, description })
        : rpcClient.createOrgTask({ orgId: taskOrgId, description });
    },
    onSuccess: (result) => {
      if (report(result as { ok: boolean; error?: string }, t("org.saved"))) {
        setTaskDescription("");
        refreshAll();
      }
    },
    // 网络/服务端异常不会走 onSuccess，不接 onError 就是"点了没反应"。
    onError: (e) => {
      setNotice("");
      setError(e instanceof Error ? e.message : String(e));
    },
  });

  const claimTask = useMutation({
    mutationFn: async (taskId: string) =>
      remote ? commandRpc("claimOrgTask", { taskId }) : rpcClient.claimOrgTask({ taskId }),
    onSuccess: (result) => {
      if (report(result as { ok: boolean; error?: string })) refreshAll();
    },
    onError: (e) => {
      setNotice("");
      setError(e instanceof Error ? e.message : String(e));
    },
  });

  // 改派：创建者或被 admin+ 才能成功，界面只按同样的规则决定显示不显示。
  const assignTask = useMutation({
    mutationFn: async (input: { taskId: string; assigneeAccountId: string }) =>
      remote
        ? commandRpc("assignOrgTask", input)
        : rpcClient.assignOrgTask({
            taskId: input.taskId,
            assigneeAccountId: input.assigneeAccountId || undefined,
          }),
    onSuccess: (result) => {
      if (report(result as { ok: boolean; error?: string })) refreshAll();
    },
    onError: (e) => {
      setNotice("");
      setError(e instanceof Error ? e.message : String(e));
    },
  });

  const updateTaskStatus = useMutation({
    mutationFn: async (input: { taskId: string; status: string }) =>
      remote
        ? commandRpc("updateOrgTaskStatus", input)
        : rpcClient.updateOrgTaskStatus({
            taskId: input.taskId,
            status: input.status as Parameters<typeof rpcClient.updateOrgTaskStatus>[0]["status"],
          }),
    onSuccess: (result) => {
      if (report(result as { ok: boolean; error?: string }, t("org.saved"))) refreshAll();
    },
    onError: (e) => {
      setNotice("");
      setError(e instanceof Error ? e.message : String(e));
    },
  });

  const saveHost = useMutation({
    // 用界面上实际显示的值：没编辑过时不能把配置写成空串（那会把绑定地址退回回环）。
    mutationFn: () => {
      const host = (hostDraft ?? commandConfig?.host ?? "").trim();
      return rpcClient.setCommandServerHost({ host });
    },
    onSuccess: async (result) => {
      if (report(result, t("org.saved"))) {
        setHostDraft(null);
        await refreshCommandServerConfig();
        void queryClient.invalidateQueries({ queryKey: ["command-server-config"] });
      }
    },
  });

  const saveConnect = useMutation({
    mutationFn: () => {
      const host = (connectDraft ?? commandConfig?.connectHost ?? "").trim();
      return rpcClient.setCommandServerConnectHost({ host });
    },
    onSuccess: async (result) => {
      if (report(result, t("org.saved"))) {
        setConnectDraft(null);
        await refreshCommandServerConfig();
        void queryClient.invalidateQueries({ queryKey: ["command-server-config"] });
        // 换了目标机器，旧连接指向的还是上一台：断开按新配置重来。
        signaling.reconnect();
        refreshAll();
      }
    },
  });

  const saveToken = useMutation({
    mutationFn: (token: string) =>
      rpcClient.updateSettings({ settings: { ORG_SIGNAL_TOKEN: token } }),
    onSuccess: async (result) => {
      if (report(result, t("org.saved"))) {
        setTokenInput("");
        await refreshCommandServerConfig();
        void queryClient.invalidateQueries({ queryKey: ["command-server-config"] });
        // 换令牌后旧连接已经无效（或被服务端踢掉），重新握手才能拿到新身份。
        signaling.reconnect();
      }
    },
  });

  const issueToken = useMutation({
    mutationFn: (accountId: string) => rpcClient.issueOrgSignalToken({ orgId, accountId }),
    onSuccess: (result, accountId) => {
      if (!report(result) || !result.token) {
        if (!result.error) setError(t("org.remote.token.issueFailed"));
        return;
      }
      setIssued({ accountId, token: result.token, expiresAt: result.expiresAt });
    },
  });

  const revokeToken = useMutation({
    mutationFn: (accountId: string) => rpcClient.revokeOrgSignalToken({ orgId, accountId }),
    onSuccess: (result, accountId) => {
      if (report(result, t("org.remote.token.revoked"))) {
        if (issued?.accountId === accountId) setIssued(null);
        void queryClient.invalidateQueries({ queryKey: ["org-members"] });
      }
    },
  });

  // 移除与停用是两件事：停用能恢复，移除是把成员关系整行删掉，所以要求二次确认。
  const removeMember = useMutation({
    mutationFn: (accountId: string) => rpcClient.removeOrgMember({ orgId, accountId }),
    onSuccess: (result) => {
      if (report(result, t("org.member.removed"))) refreshAll();
    },
    onError: (e) => {
      setNotice("");
      setError(e instanceof Error ? e.message : String(e));
    },
  });

  const leaveOrgMutation = useMutation({
    mutationFn: () => rpcClient.leaveOrg({ orgId }),
    onSuccess: (result) => {
      if (report(result, t("org.member.left"))) {
        setSelectedOrgId("");
        refreshAll();
      }
    },
    onError: (e) => {
      setNotice("");
      setError(e instanceof Error ? e.message : String(e));
    },
  });

  const selectStyle = "h-8 rounded-md border bg-background px-2 text-xs";
  const labelStyle = "text-xs text-muted-foreground";
  const draftOf = (m: OrgMember): MemberDraft => drafts[m.accountId] ?? draftFrom(m);

  return (
    <div className="space-y-3 rounded-xl border bg-card p-4">
      <h3 className="text-sm font-medium">{t("org.manage")}</h3>

      <div className="flex gap-2">
        <Input
          value={newOrgId}
          onChange={(e) => setNewOrgId(e.target.value)}
          placeholder={t("org.create.placeholder")}
          className="h-8 flex-1 text-xs"
        />
        <Button
          size="sm"
          disabled={!newOrgId.trim() || createOrg.isPending}
          onClick={() => createOrg.mutate(newOrgId.trim())}
        >
          {createOrg.isPending ? <Loader2Icon className="size-3 animate-spin" /> : <PlusIcon className="size-3" />}
          {t("org.create")}
        </Button>
      </div>

      {isLoading ? (
        <p className="text-xs text-muted-foreground">...</p>
      ) : !orgId && !remote ? (
        <p className="text-xs text-muted-foreground">{t("org.notRegistered")}</p>
      ) : null}

      {(orgs?.length ?? 0) > 1 && (
        <div className="flex items-center gap-2">
          <span className={labelStyle}>{t("org.switch")}</span>
          <select
            value={orgId}
            onChange={(e) => setSelectedOrgId(e.target.value)}
            className={selectStyle}
          >
            {orgs!.map((o) => (
              <option key={o.orgId} value={o.orgId}>
                {o.name || o.orgId}
              </option>
            ))}
          </select>
        </div>
      )}

      {/* ── 跨机信令：先于成员与任务，因为"连本机还是连指挥机"决定下面两块的数据来源 ── */}
      <div className="space-y-2 border-t pt-3">
        <p className="text-xs font-medium">{t("org.remote")}</p>
        {commandConfig && !commandConfig.running && !remote ? (
          <p className="text-xs text-destructive">{t("org.remote.notRunning")}</p>
        ) : null}
        {commandConfig ? (
          <p className={labelStyle}>
            {remote
              ? t("org.remote.mode.remote", { host: commandConfig.connectHost })
              : t("org.remote.mode.local")}
            {commandConfig.requiresToken && !remote ? ` · ${t("org.remote.reachable")}` : ""}
            {commandConfig.identity
              ? ` · ${t("org.remote.identity")}: ${commandConfig.identity.orgId} / ${commandConfig.identity.accountId} (${commandConfig.identity.role})`
              : ""}
          </p>
        ) : null}
        {commandConfig?.requiresToken || remote ? (
          <p className={labelStyle}>{t("org.remote.plaintext")}</p>
        ) : null}

        {!remote ? (
          <>
            <p className={labelStyle}>{t("org.remote.host.help")}</p>
            <div className="flex gap-2">
              <Input
                value={hostDraft ?? commandConfig?.host ?? ""}
                onChange={(e) => setHostDraft(e.target.value)}
                placeholder="127.0.0.1"
                className="h-8 flex-1 text-xs"
              />
              <Button size="sm" disabled={saveHost.isPending} onClick={() => saveHost.mutate()}>
                {t("org.remote.save")}
              </Button>
            </div>
          </>
        ) : null}

        <p className={labelStyle}>{t("org.remote.connect.help")}</p>
        <div className="flex gap-2">
          <Input
            value={connectDraft ?? commandConfig?.connectHost ?? ""}
            onChange={(e) => setConnectDraft(e.target.value)}
            placeholder="192.168.1.20"
            className="h-8 flex-1 text-xs"
          />
          <Button size="sm" disabled={saveConnect.isPending} onClick={() => saveConnect.mutate()}>
            {t("org.remote.connect.save")}
          </Button>
        </div>

        <p className={labelStyle}>{t("org.remote.token.help")}</p>
        <div className="flex gap-2">
          <Input
            value={tokenInput}
            onChange={(e) => setTokenInput(e.target.value)}
            placeholder="ost-..."
            className="h-8 flex-1 text-xs"
          />
          <Button
            size="sm"
            disabled={!tokenInput.trim() || saveToken.isPending}
            onClick={() => saveToken.mutate(tokenInput.trim())}
          >
            {t("org.remote.token.save")}
          </Button>
        </div>
        <p className={labelStyle}>
          {commandConfig?.tokenConfigured ? t("org.remote.token.configured") : t("org.remote.token.missing")}
        </p>
      </div>

      {/* ── 成员：名单对全体成员可见；只有本机的 owner / admin 能改 ── */}
      {taskOrgId ? (
        <div className="space-y-2 border-t pt-3">
          <p className="text-xs font-medium">
            {t("org.members")} · <span className="text-muted-foreground">{taskOrgId}</span>
            {remote ? <span className={labelStyle}> · {t("org.member.remoteReadonly")}</span> : null}
          </p>
          {canManage && !remote ? (
            <div className="flex gap-2">
              <Input
                value={memberAccountId}
                onChange={(e) => setMemberAccountId(e.target.value)}
                placeholder={t("org.member.accountId")}
                className="h-8 flex-1 text-xs"
              />
              <select
                value={myRole === "owner" ? memberRole : "member"}
                onChange={(e) => setMemberRole(e.target.value as OrgRole)}
                disabled={myRole !== "owner"}
                className={selectStyle}
              >
                <option value="member">{t("org.member.role.member")}</option>
                <option value="admin">{t("org.member.role.admin")}</option>
                <option value="owner">{t("org.member.role.owner")}</option>
              </select>
              <Button
                size="sm"
                disabled={!memberAccountId.trim() || addMember.isPending}
                onClick={() => addMember.mutate()}
              >
                {t("org.addMember")}
              </Button>
            </div>
          ) : !remote ? (
            <p className={labelStyle}>
              {myRole ? t("org.member.manageDenied") : t("org.member.identityUnknown")}
            </p>
          ) : null}

          <div className="space-y-1.5">
            {memberList(members).map((m) => {
              const draft = draftOf(m);
              const editable = !remote && canManage && canEdit(m.role) && m.accountId !== me;
              const dirty =
                draft.role !== m.role ||
                draft.departmentId !== m.departmentId ||
                splitProjects(draft.projectIds).join(",") !== splitProjects(draftFrom(m).projectIds).join(",");
              // 令牌到期前 3 天开始提醒：到期那一刻远端会直接掉线，而这里只有一句话能拦住它。
              const tokenExpiring =
                typeof m.signalTokenExpiresAt === "number" &&
                m.signalTokenExpiresAt - Date.now() < 3 * 24 * 60 * 60 * 1000;
              return (
                <div key={m.memberId} className="rounded-md border bg-muted/20 p-2">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span className="font-medium">
                      {m.accountId}
                      {m.accountId === me ? ` (${t("org.member.self")})` : ""}
                    </span>
                    <span className={labelStyle}>{t(`org.member.role.${m.role}`)}</span>
                    {m.status === "disabled" ? (
                      <span className="rounded-full bg-destructive/10 px-2 py-0.5 text-destructive">
                        {t("org.member.disabled")}
                      </span>
                    ) : null}
                    {m.accountId === me && !remote ? (
                      <button
                        type="button"
                        className="text-destructive underline decoration-dotted"
                        disabled={leaveOrgMutation.isPending}
                        onClick={() => {
                          if (!window.confirm(t("org.member.leaveConfirm"))) return;
                          leaveOrgMutation.mutate();
                        }}
                      >
                        {t("org.member.leave")}
                      </button>
                    ) : null}
                    <span className={labelStyle}>
                      {m.signalTokenHash ? t("org.member.hasToken") : t("org.member.noToken")}
                    </span>
                    {typeof m.signalTokenExpiresAt === "number" ? (
                      <span className={tokenExpiring ? "text-xs text-destructive" : labelStyle}>
                        {t("org.member.tokenExpires")}:{" "}
                        {new Date(m.signalTokenExpiresAt).toLocaleDateString()}
                        {tokenExpiring ? ` · ${t("org.member.tokenExpiring")}` : ""}
                      </span>
                    ) : null}
                    {canManage && !remote && m.accountId !== me && canEdit(m.role) ? (
                      <span className="ml-auto flex items-center gap-1">
                        <button
                          type="button"
                          className={tokenExpiring ? "text-destructive underline decoration-dotted" : "underline decoration-dotted"}
                          disabled={m.status !== "active" || issueToken.isPending}
                          onClick={() => issueToken.mutate(m.accountId)}
                        >
                          {m.signalTokenHash
                            ? tokenExpiring
                              ? t("org.member.renew")
                              : t("org.remote.token.issue")
                            : t("org.remote.token.issue")}
                        </button>
                        <button
                          type="button"
                          className="text-muted-foreground underline decoration-dotted"
                          disabled={!m.signalTokenHash || revokeToken.isPending}
                          onClick={() => revokeToken.mutate(m.accountId)}
                        >
                          {t("org.remote.token.revoke")}
                        </button>
                        <button
                          type="button"
                          className="text-destructive underline decoration-dotted"
                          disabled={removeMember.isPending}
                          onClick={() => {
                            if (!window.confirm(t("org.member.removeConfirm"))) return;
                            removeMember.mutate(m.accountId);
                          }}
                        >
                          {t("org.member.remove")}
                        </button>
                        <button
                          type="button"
                          className="text-destructive underline decoration-dotted"
                          disabled={toggleMember.isPending}
                          onClick={() =>
                            toggleMember.mutate({
                              accountId: m.accountId,
                              status: m.status === "active" ? "disabled" : "active",
                            })
                          }
                        >
                          {m.status === "active" ? t("org.member.disable") : t("org.member.enable")}
                        </button>
                      </span>
                    ) : null}
                  </div>
                  {editable ? (
                    <div className="mt-1.5 flex flex-wrap items-center gap-2">
                      <select
                        value={draft.role}
                        disabled={myRole !== "owner"}
                        onChange={(e) =>
                          setDrafts((prev) => ({ ...prev, [m.accountId]: { ...draft, role: e.target.value as OrgRole } }))
                        }
                        className={selectStyle}
                      >
                        {(["member", "admin", "owner"] as const)
                          .filter((role) => myRole === "owner" || role !== "owner")
                          .map((role) => (
                            <option key={role} value={role}>
                              {t(`org.member.role.${role}`)}
                            </option>
                          ))}
                      </select>
                      <Input
                        value={draft.departmentId}
                        onChange={(e) =>
                          setDrafts((prev) => ({
                            ...prev,
                            [m.accountId]: { ...draft, departmentId: e.target.value },
                          }))
                        }
                        placeholder={t("org.member.dept")}
                        aria-label={t("org.member.dept")}
                        className="h-8 w-36 text-xs"
                      />
                      <Input
                        value={draft.projectIds}
                        onChange={(e) =>
                          setDrafts((prev) => ({
                            ...prev,
                            [m.accountId]: { ...draft, projectIds: e.target.value },
                          }))
                        }
                        placeholder={t("org.member.projects")}
                        aria-label={t("org.member.projects")}
                        className="h-8 flex-1 text-xs"
                      />
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={!dirty || saveMember.isPending}
                        onClick={() => saveMember.mutate({ accountId: m.accountId, draft })}
                      >
                        {t("org.member.save")}
                      </Button>
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>

          {issued ? (
            <div className="rounded-md border bg-muted/40 p-2 text-xs">
              <p className={labelStyle}>
                {t("org.remote.token.once")} <b>{issued.accountId}</b>
                {issued.expiresAt
                  ? ` · ${t("org.remote.token.expires")}: ${new Date(issued.expiresAt).toLocaleDateString()}`
                  : ""}
              </p>
              <code className="break-all select-all">{issued.token}</code>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* ── 团队任务 ── */}
      {taskOrgId ? (
        <div className="space-y-2 border-t pt-3">
          <p className="text-xs font-medium">
            {t("org.tasks")}
            {remote ? <span className={labelStyle}> · {t("org.tasks.remote")}</span> : null}
          </p>
          <div className="flex gap-2">
            <Input
              value={taskDescription}
              onChange={(e) => setTaskDescription(e.target.value)}
              placeholder={t("org.tasks.create")}
              className="h-8 flex-1 text-xs"
            />
            <Button
              size="sm"
              disabled={!taskDescription.trim() || createTask.isPending}
              onClick={() => createTask.mutate()}
            >
              {t("org.tasks.create")}
            </Button>
          </div>
          {(tasks ?? []).length === 0 ? (
            <p className={labelStyle}>{t("org.tasks.empty")}</p>
          ) : (
            <div className="space-y-1">
              {tasks!.map((task) => {
                const canAct = Boolean(myRole && myRole !== "member") || task.assigneeAccountId === me;
              // 改派：创建者或 admin+，且任务没结束。选项只列在册且启用的成员；
              // 当前认领人即使已被停用也要留在选项里，否则下拉框会显示错人。
              const canAssign = !isOrgTaskTerminal(task.status) && (canAct && (myRole !== "member" || task.createdBy === me));
              const activeMembers = memberList(members).filter(
                (m) => m.status === "active" || m.accountId === task.assigneeAccountId,
              );
                const next = isOrgTaskTerminal(task.status) ? [] : nextOrgTaskStatuses(task.status);
                const pick = statusPick[task.taskId] ?? next[0] ?? "";
                return (
                  <div key={task.taskId} className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span className="min-w-0 flex-1 truncate">{task.description}</span>
                    <span className={labelStyle}>{t(`org.tasks.status.${task.status}`)}</span>
                    <span className={labelStyle}>
                      {task.assigneeAccountId
                        ? `${t("org.tasks.assignee")}: ${task.assigneeAccountId}`
                        : t("org.tasks.unassigned")}
                    </span>
                    {/* 已指派给他人的任务：member 点了也会被服务端拒绝，干脆不显示按钮。 */}
                    {task.status === "pending" && canClaimTask(task, me, myRole) ? (
                      <Button size="sm" variant="outline" disabled={claimTask.isPending} onClick={() => claimTask.mutate(task.taskId)}>
                        {t("org.tasks.claim")}
                      </Button>
                    ) : null}
                    {canAssign ? (
                      <select
                        value={task.assigneeAccountId || ""}
                        aria-label={t("org.tasks.reassign")}
                        title={t("org.tasks.reassign")}
                        onChange={(e) => assignTask.mutate({ taskId: task.taskId, assigneeAccountId: e.target.value })}
                        className={selectStyle}
                      >
                        <option value="">{t("org.tasks.unassigned")}</option>
                        {activeMembers.map((m) => (
                          <option key={m.accountId} value={m.accountId}>
                            {m.accountId}
                          </option>
                        ))}
                      </select>
                    ) : null}
                    {canAct && next.length > 0 ? (
                      <>
                        <select
                          value={pick}
                          onChange={(e) => setStatusPick((prev) => ({ ...prev, [task.taskId]: e.target.value }))}
                          className={selectStyle}
                        >
                          {next.map((status) => (
                            <option key={status} value={status}>
                              {t(`org.tasks.status.${status}`)}
                            </option>
                          ))}
                        </select>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={updateTaskStatus.isPending}
                          onClick={() => updateTaskStatus.mutate({ taskId: task.taskId, status: pick })}
                        >
                          {t("org.tasks.update")}
                        </Button>
                      </>
                    ) : null}
                    </div>
                    <button
                      type="button"
                      className="text-xs text-muted-foreground underline decoration-dotted"
                      onClick={() => setEventsFor((prev) => (prev === task.taskId ? "" : task.taskId))}
                    >
                      {t("org.tasks.events")}
                    </button>
                    {eventsFor === task.taskId ? (
                      <div className="space-y-1 rounded-md border bg-muted/30 p-2 text-xs">
                        {taskEvents === undefined ? (
                          <p>{t("org.tasks.eventsLoading")}</p>
                        ) : taskEvents.length === 0 ? (
                          <p>{t("org.tasks.eventsEmpty")}</p>
                        ) : (
                          taskEvents.map((ev) => (
                            <p key={ev.eventId} className="text-muted-foreground">
                              {new Date(ev.createdAt ?? 0).toLocaleString()} ·{" "}
                              {t(`org.tasks.event.${ev.action}`)} · {ev.actorAccountId || "-"}
                              {ev.fromStatus || ev.toStatus
                                ? ` : ${ev.fromStatus || "-"} → ${ev.toStatus || "-"}`
                                : ""}
                            </p>
                          ))
                        )}
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : null}

      {error ? <p className="text-xs text-destructive">{error}</p> : null}
      {notice ? <p className="text-xs text-muted-foreground">{notice}</p> : null}
    </div>
  );
}
