/**
 * CommandCenter + Work2Skill RPC handler。
 *
 * 叠加到 YANZHITIDESK05 的现有 RPC 体系之上。
 * 由 server/rpc 路由分发到这里。
 */
import { logEvent } from "../app-log";

// Work2Skill
import {
  createStep,
  createRecording,
  loadRecording,
  listAllRecordings,
} from "../work2skill/recorder/terminal-history";
import { executeCommandStep } from "../work2skill/recorder/command-runner";
import { induceSkill, listPendingDrafts } from "../work2skill/induction/induce";
import { approveDraft, rejectDraft } from "../work2skill/review/pending";

// CommandCenter
import {
  createCommandSession,
  getCommandSessionRow,
  joinCommandSession,
  leaveCommandSession,
  listCommandSessions,
} from "../command-center/session";
import {
  requestControl,
  grantControl,
  revokeControl,
  getAuditLog,
  getPendingControlRequest,
  startControlSession,
} from "../command-center/security/auth-gate";
import {
  controlChannelStatus,
  getRoomControlGrant,
  grantRoomControl,
  revokeRoomControl,
} from "../command-center/control/control-channel";
import {
  startScreenStream,
  stopScreenStream,
  listScreenStreams,
  captureAvailable,
} from "../command-center/stream/screen-push";

// Intersection
import { CommandRecorder } from "../intersection/command-recording";

import type { RecordingStep } from "../../shared/command-types";
import {
  assignOrgTask,
  claimOrgTask,
  createOrgTask,
  isOrgTaskStatus,
  listOrgTaskEvents,
  listOrgTasks,
  updateOrgTaskStatus,
} from "../org-tasks";
import { leaveOrg, listOrgMembers, removeOrgMember } from "../org-access";

const activeRecorders = new Map<string, CommandRecorder>();
const activeTerminalRecordings = new Map<
  string,
  { steps: RecordingStep[]; startedAt: number; title: string }
>();

/**
 * 调用方身份。
 * - `accountId`：本机界面连接取当前登录账号；跨机连接取令牌反查出的成员账号。
 *   任务池写操作以它记账，不接受请求体里的任何身份字段。
 * - `remote`：是否来自跨机连接。跨机调用方不能带入本机账号库的 conversationId。
 */
export interface CommandCaller {
  accountId: string;
  remote: boolean;
}

/**
 * 统一 RPC dispatcher：按方法名分发到对应 handler。
 * 角色分级（member 白名单）在此之前由 command-server 完成。
 */
export async function handleCommandRPC(
  method: string,
  params: any,
  caller?: CommandCaller,
): Promise<any> {
  switch (method) {
    // ── 通用 ──
    case "ping":
      return { ok: true, version: "0.1.1" };

    // ── 组织共享任务池（跨机成员与本机界面共用同一套门禁）──
    case "listOrgTasks": {
      if (!params?.orgId) return { ok: false, error: "缺少 orgId" };
      return {
        ok: true,
        tasks: listOrgTasks({
          orgId: String(params.orgId),
          status: isOrgTaskStatus(params?.status) ? params.status : undefined,
          departmentId: typeof params?.departmentId === "string" ? params.departmentId : undefined,
          projectId: typeof params?.projectId === "string" ? params.projectId : undefined,
          actorAccountId: caller?.accountId,
        }),
      };
    }

    // 跨机成员要看名单：身份必须取令牌反查出的账号，不能用宿主机本机账号去判角色。
    case "listOrgMembers": {
      if (!params?.orgId) return { ok: false, error: "缺少 orgId" };
      return listOrgMembers(String(params.orgId), caller?.accountId);
    }

    // 退出组织是自己对自己生效，所以只信任令牌反查出的账号，不读请求体里的 accountId。
    case "leaveOrg": {
      if (!params?.orgId) return { ok: false, error: "缺少 orgId" };
      if (!caller?.accountId) return { ok: false, error: "缺少调用方身份" };
      return leaveOrg({ orgId: String(params.orgId), accountId: caller.accountId });
    }

    case "assignOrgTask": {
      if (!params?.taskId) return { ok: false, error: "缺少 taskId" };
      const result = assignOrgTask({
        taskId: String(params.taskId),
        assigneeAccountId:
          typeof params?.assigneeAccountId === "string" ? params.assigneeAccountId : undefined,
        actorAccountId: caller?.accountId,
      });
      return { ok: result.ok, task: result.task, error: result.error };
    }

    case "listOrgTaskEvents": {
      if (!params?.orgId) return { ok: false, error: "缺少 orgId" };
      return listOrgTaskEvents({
        orgId: String(params.orgId),
        taskId: typeof params?.taskId === "string" ? params.taskId : undefined,
        limit: Number.isInteger(params?.limit) ? params.limit : undefined,
        actorAccountId: caller?.accountId,
      });
    }

    case "createOrgTask": {
      if (!params?.orgId) return { ok: false, error: "缺少 orgId" };
      const result = createOrgTask({
        orgId: String(params.orgId),
        description: String(params?.description ?? ""),
        departmentId: typeof params?.departmentId === "string" ? params.departmentId : undefined,
        projectId: typeof params?.projectId === "string" ? params.projectId : undefined,
        assigneeAccountId:
          typeof params?.assigneeAccountId === "string" ? params.assigneeAccountId : undefined,
        // conversationId 指向本机账号库的会话，跨机调用方无从拥有。
        conversationId: caller?.remote ? undefined : Number.isInteger(params?.conversationId) ? params.conversationId : undefined,
        actorAccountId: caller?.accountId,
      });
      return { ok: result.ok, task: result.task, error: result.error };
    }

    case "claimOrgTask": {
      if (!params?.taskId) return { ok: false, error: "缺少 taskId" };
      const result = claimOrgTask({ taskId: String(params.taskId), actorAccountId: caller?.accountId });
      return { ok: result.ok, task: result.task, error: result.error };
    }

    case "updateOrgTaskStatus": {
      if (!params?.taskId || !params?.status) return { ok: false, error: "缺少 taskId 或 status" };
      const result = updateOrgTaskStatus({
        taskId: String(params.taskId),
        status: params.status,
        actorAccountId: caller?.accountId,
      });
      return { ok: result.ok, task: result.task, error: result.error };
    }

    // ── Work2Skill: 终端录制 ──
    case "startRecording": {
      const id = `rec-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
      activeTerminalRecordings.set(id, {
        steps: [],
        startedAt: Date.now(),
        title: params?.title ?? `录制 ${new Date().toLocaleString()}`,
      });
      logEvent({ source: "work2skill", event: "recording.started", message: `开始录制: ${id}` });
      return { ok: true, recordingId: id };
    }

    case "stopRecording": {
      const active = activeTerminalRecordings.get(params?.recordingId);
      if (!active) return { ok: false, error: "录制不存在" };
      activeTerminalRecordings.delete(params.recordingId);
      const recording = createRecording(
        params.recordingId,
        active.title,
        active.steps,
        active.startedAt,
      );
      return { ok: true, steps: recording.steps };
    }

    case "getRecording": {
      const recording = loadRecording(params?.recordingId);
      if (!recording) return { ok: false, error: "录制不存在" };
      return { ok: true, recording };
    }

    case "listRecordings":
      return { ok: true, recordings: listAllRecordings() };

    // ── Work2Skill: 录制中添加步骤 ──
    case "executeRecordingStep": {
      const active = activeTerminalRecordings.get(params?.recordingId);
      if (!active) return { ok: false, error: "录制不存在或已结束" };
      try {
        const step = await executeCommandStep(params?.command, params?.cwd);
        active.steps.push(step);
        return { ok: true, step, steps: active.steps };
      } catch (e) {
        return { ok: false, error: e instanceof Error ? e.message : String(e) };
      }
    }

    case "addManualStep": {
      const active = activeTerminalRecordings.get(params?.recordingId);
      if (!active) return { ok: false, error: "录制不存在或已结束" };
      active.steps.push(createStep(params?.command, params?.output ?? "", Date.now()));
      return { ok: true, steps: active.steps };
    }

    case "getLiveSteps": {
      const active = activeTerminalRecordings.get(params?.recordingId);
      if (!active) return { ok: false, error: "录制不存在或已结束" };
      return { ok: true, steps: active.steps };
    }

    // ── Work2Skill: 归纳 ──
    case "induceSkill": {
      const recording = loadRecording(params?.recordingId);
      if (!recording) return { ok: false, error: "录制不存在" };
      try {
        const draft = await induceSkill(recording, params?.model);
        return { ok: true, draft };
      } catch (e) {
        return { ok: false, error: e instanceof Error ? e.message : String(e) };
      }
    }

    // ── Work2Skill: 复核 ──
    case "listPendingDrafts":
      return { ok: true, drafts: listPendingDrafts() };

    case "approveDraft":
      return approveDraft(params?.draftId, params?.skillName, params?.editedContent);

    case "rejectDraft":
      return rejectDraft(params?.draftId, params?.note);

    // ── CommandCenter: 会话 ──
    case "createCommandSession": {
      const session = createCommandSession(params?.roomName);
      return { ok: true, session };
    }

    case "joinCommandSession":
      return joinCommandSession(params?.roomId, params?.role, params?.name);

    case "leaveCommandSession": {
      const sessionId = String(params?.sessionId ?? "");
      const row = getCommandSessionRow(sessionId);
      const res = leaveCommandSession(sessionId);
      // 会话一结束就把这间房的授权收掉，别留一张"人已离场但还能注入 30 分钟"的票。
      if (res.ok && row) {
        const grant = getRoomControlGrant(row.roomId);
        if (grant && (!grant.sessionId || grant.sessionId === sessionId)) {
          revokeControl(sessionId);
          revokeRoomControl(row.roomId, "session_ended");
        }
      }
      return res;
    }

    case "listCommandSessions":
      return { ok: true, sessions: listCommandSessions() };

    // ── CommandCenter: 远程控制 ──
    case "requestControl": {
      const sessionId = String(params?.sessionId ?? "");
      if (!sessionId) return { ok: false, error: "缺少会话 id" };
      // 身份取调用方账号，不取界面传的 peerId：peerId 每次重连都变，授权不能绑在连接上。
      requestControl(
        sessionId,
        caller?.accountId ?? "",
        String(params?.controlleeId ?? ""),
      );
      return { ok: true };
    }

    case "grantControl": {
      // 授权必须由**被控端本机**发出：跨机 token 调这个方法等于远端给自己发通行证。
      if (caller?.remote) {
        return { ok: false, error: "只有被控端本机界面可以批准控制" };
      }
      const sessionId = String(params?.sessionId ?? "");
      const session = getCommandSessionRow(sessionId);
      if (!session) return { ok: false, error: "会话不存在" };
      // 已经结束的会话不能再批准：人都走了，批准出来只是一张 30 分钟的空头通行证。
      if (session.endedAt) return { ok: false, error: "会话已结束，无法再批准控制" };
      const result = grantControl(sessionId, params?.controlleeId);
      if (!result.ok) return result;
      const controller = result.commanderAccountId ?? caller?.accountId ?? "";
      // 没有指挥端账号就建不了可用授权：建出来谁都能发，等于没门禁。
      if (!controller) return { ok: false, error: "无法确定指挥端账号，请让指挥端重新发起请求" };
      grantRoomControl({
        roomId: session.roomId,
        sessionId: session.id,
        controllerAccountId: controller,
        controlleeAccountId: caller?.accountId ?? "",
      });
      startControlSession(sessionId, controller, result.controlleeId ?? "");
      return { ...result, roomId: session.roomId };
    }

    case "revokeControl": {
      const sessionId = String(params?.sessionId ?? "");
      revokeControl(sessionId, params?.controlleeId);
      const session = getCommandSessionRow(sessionId);
      if (session) revokeRoomControl(session.roomId, "revoked");
      return { ok: true };
    }

    case "getControlChannelStatus": {
      const session = getCommandSessionRow(String(params?.sessionId ?? ""));
      if (!session) return { ok: false, error: "会话不存在" };
      return {
        ok: true,
        status: controlChannelStatus(session.roomId),
        roomId: session.roomId,
        // 待批准的请求：被控端界面拿它弹提示，否则操作者只能盲目点"批准"。
        pending: getPendingControlRequest(session.id),
      };
    }

    case "getControlAuditLog":
      return { ok: true, logs: getAuditLog(params?.sessionId, params?.limit) };

    // ── 交汇点 ──
    case "recordCommandSession": {
      const recorder = new CommandRecorder(params?.sessionId);
      const recId = `cmd-rec-${Date.now().toString(36)}`;
      activeRecorders.set(recId, recorder);
      return { ok: true, recordingId: recId };
    }

    // ── CommandCenter: 屏幕流（通道1，真实截屏推流） ──
    case "startScreenStream":
      return startScreenStream(params?.roomId, {
        fps: params?.fps,
        scale: params?.scale,
        quality: params?.quality,
      });

    case "stopScreenStream":
      return stopScreenStream(params?.streamId);

    case "getScreenStreamStatus": {
      const cap = captureAvailable();
      return {
        ok: true,
        streams: listScreenStreams(),
        captureAvailable: cap.ok,
        captureError: cap.error,
      };
    }

    default:
      return null; // 不认识的方法返回 null，让调用方尝试其他 handler
  }
}

/**
 * 给录制添加一步（内部 API，供测试和 PTY 集成使用）。
 */
export function addRecordingStep(recordingId: string, step: RecordingStep): void {
  const active = activeTerminalRecordings.get(recordingId);
  if (active) active.steps.push(step);
}

/**
 * 获取活跃的指挥录制器。
 */
export function getCommandRecorder(recordingId: string): CommandRecorder | undefined {
  return activeRecorders.get(recordingId);
}
