/**
 * Agent 交互（OpenWork 的 "session interactions"）：
 * 工具授权「询问」与 ask_user「提问」都需要把控制权交给用户，
 * 这里负责挂起 / 唤醒 —— 工具执行 await 一个 Promise，UI 应答后 resolve。
 *
 * 设计要点：
 * - 请求只存在内存里（进程重启即失效），但用户的「总是允许」会写成规则落库；
 * - 前台会话的请求走**默认等待超时**（600s/900s，见 detectInteractionTimeoutMs）：
 *   超时按拒绝收尾，工具拿到明确原因、回合继续输出（2026-11-17：回滚"前台永不
 *   超时"——那会把回合挂死到 webview 端 60 分钟 RPC 超时，用户只看到
 *   "RPC request timed out."，前后端状态分裂，体验极差）；
 * - 会话被中断 / 重置时，该会话所有待处理请求立刻按「已取消」收尾。
 */
import { randomUUID } from "crypto";

import { logEvent } from "./app-log";
import { detectInteractionTimeoutMs } from "./interaction-timeout-detector";
import {
  addAuthorizedFolder,
  approvalMode,
  bashPermissionRequest,
  evaluate,
  effectiveRules,
  followUpCommandOf,
  grantPathsForCall,
  grantPermission,
  isDangerousCommand,
  permissionRequestForTool,
  type PermissionAction,
  type PermissionRequest,
} from "./permissions";
import {
  applyCommandRiskGate,
  assessCommandRisk,
  commandRiskMode,
  logCommandRiskAssessment,
} from "./agent-command-risk";
import { recognizeDestructive } from "./delete-safety-recognizer";
import { checkPathSafety } from "./path-safety-check";
import { orchestrateConfirm } from "./delete-safety-orchestrator";
import type { DestructiveOpDescription } from "./delete-safety-audit";
import { getDataDir } from "./paths";

/** 授权弹窗上的四个选择。 */
export type PermissionReply = "once" | "session" | "workspace" | "deny";

export type PendingPermission = PermissionRequest & {
  id: string;
  conversationId: number;
  messageId: number | null;
  /** 触发它的工具名，弹窗里显示「来自 bash」。 */
  toolName: string;
  /** 工具入参摘要（弹窗折叠区里的原始信息）。 */
  argsPreview: string;
  createdAt: number;
  expiresAt: number;
};

export type QuestionOption = { label: string; description?: string };
export type QuestionPrompt = {
  question: string;
  header: string;
  options: QuestionOption[];
  multiple?: boolean;
};

export type PendingQuestion = {
  id: string;
  conversationId: number;
  messageId: number | null;
  questions: QuestionPrompt[];
  createdAt: number;
  /** 当前倒计时的到期时间：touch 续期时同步刷新；不超时为 MAX_SAFE_INTEGER 哨兵。 */
  expiresAt: number;
};

type Waiter<T> = {
  resolve: (value: T) => void;
  /** 不超时（timeoutMs = null）时没有定时器。 */
  timer?: ReturnType<typeof setTimeout>;
  /** 完整等待时长（活动续期用）：touch 时按它重置倒计时；null = 不超时。 */
  waitMs: number | null;
  /**
   * 重新拉起完整倒计时（清旧 timer → 更新 expiresAt → 设新 timer）。
   * 用户在卡片上有交互（鼠标 / 键盘 / 滚动）时调用 —— 正在阅读就不算超时。
   */
  armTimer?: () => void;
};

/**
 * 重复权限请求的合并：同一会话同一 (permission, pattern) 已有 pending 时，
 * 新请求不再另建 pending 再弹一张卡（并行工具调用 / 模型重试同一操作时，
 * 客户现场同一权限点连弹十几张），而是挂到主请求上等同一个应答。
 * key = conversationId::permission::pattern。
 */
const permissionFollowers = new Map<string, Set<(reply: PermissionReply) => void>>();

/** 主请求落定（应答 / 超时 / 中断）时，把同一应答发给所有 follower。 */
function flushPermissionFollowers(id: string, reply: PermissionReply): void {
  const followers = permissionFollowers.get(id);
  if (!followers) return;
  permissionFollowers.delete(id);
  for (const resolve of followers) resolve(reply);
}

const permissionWaiters = new Map<string, Waiter<PermissionReply>>();
const questionWaiters = new Map<string, Waiter<string[][]>>();
const pendingPermissions = new Map<string, PendingPermission>();
const pendingQuestions = new Map<string, PendingQuestion>();

type PermissionRequestListener = (payload: PendingPermission) => void;
type PermissionSettledListener = (payload: {
  conversationId: number;
  id: string;
  reply: PermissionReply;
  permission: string;
  pattern: string;
}) => void;
type QuestionListener = (payload: PendingQuestion) => void;
type QuestionSettledListener = (payload: {
  conversationId: number;
  id: string;
  answers: string[][];
}) => void;

const permissionListeners = new Set<PermissionRequestListener>();
const settledListeners = new Set<PermissionSettledListener>();
const questionListeners = new Set<QuestionListener>();
const questionSettledListeners = new Set<QuestionSettledListener>();

export function onPermissionRequest(cb: PermissionRequestListener): () => void {
  permissionListeners.add(cb);
  return () => permissionListeners.delete(cb);
}
export function onPermissionSettled(cb: PermissionSettledListener): () => void {
  settledListeners.add(cb);
  return () => settledListeners.delete(cb);
}
export function onQuestionAsked(cb: QuestionListener): () => void {
  questionListeners.add(cb);
  return () => questionListeners.delete(cb);
}
export function onQuestionSettled(cb: QuestionSettledListener): () => void {
  questionSettledListeners.add(cb);
  return () => questionSettledListeners.delete(cb);
}

function emitPermission(payload: PendingPermission) {
  for (const cb of permissionListeners) {
    try {
      cb(payload);
    } catch (e) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.interactions.permission_listener_failed",
        message: e instanceof Error ? e.message : String(e),
      });
    }
  }
}
function emitSettled(payload: Parameters<PermissionSettledListener>[0]) {
  // 2026-11-16 B3：权限结果此前只进会话事件表，app.log 看不到 —— 事后无法区分
  // "用户拒绝了授权导致停手" vs "模型自己停的"。在统一出口记一条（所有 deny 路径：
  // 用户拒绝 / 超时 / abort 都会经过这里）。
  logEvent({
    level: payload.reply === "deny" ? "warn" : "info",
    source: "agent",
    event: "agent.permission.settled",
    message: `授权落定：${payload.reply} · ${payload.permission} · ${payload.pattern}`,
    detail: {
      conversationId: payload.conversationId,
      id: payload.id,
      reply: payload.reply,
      permission: payload.permission,
      pattern: payload.pattern,
    },
  });
  for (const cb of settledListeners) {
    try {
      cb(payload);
    } catch (e) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.interactions.settled_listener_failed",
        message: e instanceof Error ? e.message : String(e),
      });
    }
  }
}
function emitQuestion(payload: PendingQuestion) {
  for (const cb of questionListeners) {
    try {
      cb(payload);
    } catch (e) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.interactions.question_listener_failed",
        message: e instanceof Error ? e.message : String(e),
      });
    }
  }
}
function emitQuestionSettled(payload: Parameters<QuestionSettledListener>[0]) {
  for (const cb of questionSettledListeners) {
    try {
      cb(payload);
    } catch (e) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.interactions.question_settled_listener_failed",
        message: e instanceof Error ? e.message : String(e),
      });
    }
  }
}

export function listPendingPermissions(conversationId?: number): PendingPermission[] {
  const all = [...pendingPermissions.values()].sort((a, b) => a.createdAt - b.createdAt);
  return conversationId === undefined
    ? all
    : all.filter((p) => p.conversationId === conversationId);
}

export function listPendingQuestions(conversationId?: number): PendingQuestion[] {
  const all = [...pendingQuestions.values()].sort((a, b) => a.createdAt - b.createdAt);
  return conversationId === undefined
    ? all
    : all.filter((p) => p.conversationId === conversationId);
}

/**
 * 工具执行前的授权闸门：
 * - 返回 null = 放行（工具照常执行）；
 * - 返回字符串 = 拒绝原因（agent 层把它变成被拦截的工具结果）。
 * ask 的情况会在这里挂起，直到用户应答 / 中断 / 等待超时；超时按拒绝处理
 * （默认 600s/900s），无人值守可显式传 timeoutMs 数字，传 null 表示不超时。
 */
export async function authorizeToolCall(input: {
  conversationId: number;
  messageId: number | null;
  toolName: string;
  args: Record<string, unknown>;
  workspace: string;
  argsPreview: string;
  signal?: AbortSignal;
  /** null = 不超时（前台会话）；数字 = 超时毫秒数；不传 = 默认超时（无人值守兜底）。 */
  timeoutMs?: number | null;
  /** 触发这次调用的 tool call id：放行「工作区之外」时把路径挂到它名下（只对这一次有效）。 */
  toolCallId?: string;
  /** 强制走 ask 流程（用户确认），即使权限规则判 allow。策略引擎的 ask 动作用。 */
  forceAsk?: boolean;
  /**
   * 无人值守（自动化 / CLI headless）：**全部自动允许**（用户 2026-11-16 拍板，
   * 风险自担）——不弹卡、不挂起、不等超时，按「允许一次」直接落定。
   * 显式 deny 规则仍生效；路径安全硬校验（checkPathSafety）在更早处保留。
   */
  unattended?: boolean;
}): Promise<string | null> {
  // P5 Action Fusion：文件变更工具可带 `follow_up_command`（文件改成功后立刻执行
  // 的验证命令）。这条命令**必须**按 bash 规则独立评估 —— 它由模型提供、有 shell
  // 副作用，不能因为外层是 write_file 就绕过危险命令规则与审批档位。
  const followUpCommand = followUpCommandOf(input.args);
  const destructiveRecognition = recognizeDestructive({
    toolName: input.toolName,
    args: input.args,
    // follow-up 命令交给破坏性识别器扫（bash 工具时为空 → 回落到 args.command）。
    command: followUpCommand ?? undefined,
    workspace: input.workspace,
    conversationId: input.conversationId,
  });
  let destructiveDesc: DestructiveOpDescription | null = null;
  if (destructiveRecognition.isDestructive) {
    const destructiveCmd =
      typeof input.args.command === "string"
        ? input.args.command
        : typeof input.args.cmd === "string"
          ? input.args.cmd
          : "";
    const pathCheck = checkPathSafety({
      command: destructiveCmd,
      targetPaths: destructiveRecognition.affectedPaths,
      workspace: input.workspace,
      dataDir: getDataDir(),
    });
    if (!pathCheck.ok) {
      return pathCheck.reason ?? "路径安全校验失败，拒绝操作";
    }
    destructiveDesc = {
      opType: destructiveRecognition.opType!,
      targetPath: destructiveRecognition.affectedPaths[0] ?? "",
      affectedCount: destructiveRecognition.affectedCount ?? 0,
      estimatedSizeBytes: destructiveRecognition.estimatedSizeBytes ?? 0,
      riskLevel: destructiveRecognition.riskLevel!,
      recoverable: destructiveRecognition.recoverable,
      willLoseWhat: "",
      sourceInstruction: destructiveCmd,
    };
  }
  // 确认编排只对 medium / high 的破坏性操作强制询问（删除类 = medium/high、
  // rm -rf = high）；low 级的 file_overwrite（write_file / edit_file / apply_patch）
  // 是常规编辑，交给权限规则按审批模式判定 —— 否则 smart / auto 下写文件每次都
  // 弹授权卡，「允许编辑」「全自动」名存实亡（2026-11-17 探针实测两档都在弹）。
  const destructiveConfirm = destructiveDesc !== null && destructiveDesc.riskLevel !== "low";
  const effectiveForceAsk = input.forceAsk || destructiveConfirm;

  // follow-up 命令的授权请求：**在任何提前 return 之前**建好 —— 免授权工具
  // （UNGATED_TOOLS）带 follow_up_command 时也不能漏评命令，否则就是绕过。
  const followUpRequest = followUpCommand
    ? bashPermissionRequest(followUpCommand, input.workspace)
    : null;

  let request = permissionRequestForTool({
    toolName: input.toolName,
    args: input.args,
    workspace: input.workspace,
  });
  if (!request) {
    // 工具本身不需要权限：带上 follow-up 命令时用 bash 请求当主请求（命令是
    // 这次调用唯一有副作用的动作）；既无权限点也无命令（且没被强制询问）才放行。
    if (followUpRequest) {
      request = followUpRequest;
    } else {
      if (!effectiveForceAsk) return null;
      // forceAsk 但工具不需要权限（UNGATED_TOOLS）：构造合成请求走 ask 流程，
      // 否则策略引擎的 ask 动作对只读工具（如 read_file）不生效。
      request = {
        permission: "policy_ask",
        pattern: input.toolName,
        title: `策略引擎要求确认：${input.toolName}`,
        detail: { 工具: input.toolName, 参数: input.argsPreview },
        always: [input.toolName],
      };
    }
  }

  /**
   * 权限层放行的**同时**，把这次要碰的路径交给路径层（见 `permissions.grantPathsForCall`）。
   * 不给这一步的话，「允许一次」与 auto 模式（external_directory 默认 allow、根本不弹窗）
   * 都只停在权限层，工具执行时仍会被 `assertReadable` 拒掉 —— 表现就是"弹窗批了也没用"。
   */
  const grantForThisCall = () => {
    if (request.permission === "external_directory")
      grantPathsForCall(input.toolCallId, [request.pattern]);
  };

  const rules = effectiveRules(input.conversationId, input.workspace);
  const decision = evaluate(request, rules);
  // follow-up 命令独立过一遍规则，两个决策**合并取严**：任一 deny → 拒绝；
  // 任一 ask → 询问（弹窗上命令已随 detail 展示）。文件部分 allow 而命令部分
  // ask 时只问一次 —— 用户答一次，两个动作一起放行或一起拒绝。
  // （request 就是 followUpRequest 自己时不必重复评估。）
  const followUpDecision =
    followUpRequest && request !== followUpRequest ? evaluate(followUpRequest, rules) : null;
  let action: PermissionAction = decision.action;
  if (followUpDecision) {
    if (followUpDecision.action === "deny" || action === "deny") action = "deny";
    else if (followUpDecision.action === "ask" || action === "ask") action = "ask";
  }

  if (action === "allow" && !effectiveForceAsk) {
    grantForThisCall();
    return null;
  }
  if (action === "deny") {
    const deniedPart =
      decision.action === "deny"
        ? `${request.title}（${request.permission} / ${request.pattern}）`
        : followUpRequest
          ? `其中 follow-up 命令被策略拒绝：${followUpRequest.pattern}`
          : request.title;
    return `已按当前权限策略拒绝：${deniedPart}。如需放行，请在 Agent 权限设置里调整。`;
  }

  // 高危命令 AI 二次判定（对齐码道"高危命令体验优化"）：规则判 ask 的危险
  // shell 命令，先让模型再判一次真实风险 —— catastrophic 直接 Block、
  // 高置信 safe 直接放行（仅 smart 模式）、其余维持询问但卡片附通俗理由。
  // 判定不可用（模型没起 / 超时 / 解析失败）→ 原样走规则链，fail-closed。
  // 只对真正的 bash 工具生效：verify 的 pattern 是 verify:<scope> 不是命令，
  // escalate_sandbox 本身已是二次确认场景，都不参与放行 / 拦截。
  const bashCommand =
    (input.toolName === "bash" || input.toolName === "shell" || input.toolName === "run_command") &&
    typeof input.args.command === "string"
      ? input.args.command
      : typeof input.args.cmd === "string" && input.toolName === "bash"
        ? input.args.cmd
        : // P5 Action Fusion：文件变更附带的 follow_up_command 同样过 AI 二次判定。
          (followUpCommand ?? "");
  let riskDetailLine: string | undefined;
  if (bashCommand && isDangerousCommand(bashCommand)) {
    const mode = commandRiskMode();
    if (mode !== "off") {
      const assessment = await assessCommandRisk(bashCommand);
      if (assessment) {
        const gate = applyCommandRiskGate({
          level: assessment.level,
          confidence: assessment.confidence,
          reason: assessment.reason,
          mode,
          approvalMode: approvalMode(),
        });
        riskDetailLine = gate.detailLine;
        if (gate.action === "deny") {
          logCommandRiskAssessment(bashCommand, assessment, "blocked");
          return gate.denyReason ?? `AI 风险判定拦截：${request.title}（${request.pattern}）。`;
        }
        if (gate.action === "allow") {
          logCommandRiskAssessment(bashCommand, assessment, "auto_allowed");
          grantForThisCall();
          return null;
        }
        logCommandRiskAssessment(
          bashCommand,
          assessment,
          mode === "shadow" ? "shadow" : "ask_with_reason",
        );
      }
    }
  }

  // —— 重复请求合并 ——
  // 同会话同 (permission, pattern) 已有活跃 pending（未过期）时，这次调用作为
  // follower 挂上去等同一个应答：用户答一次，所有等待者一起继续。
  // 不合并的话，模型对同一权限点重试 / 并行工具命中同一权限点都会各弹一张卡，
  // 客户现场同一权限点连弹十几张、通知跟着刷屏。
  const activeMain = input.unattended
    ? undefined
    : [...pendingPermissions.values()].find(
        (p) =>
          p.conversationId === input.conversationId &&
          p.permission === request.permission &&
          p.pattern === request.pattern &&
          p.expiresAt > Date.now(),
      );

  let reply: PermissionReply;
  // deny 有两种来源（用户主动拒绝 / 等待超时无人应答），给模型的原因文案必须
  // 区分：超时不是"用户拒绝"，是"没来得及应答"——模型据此可以说"等你授权后
  // 重新发起"而不是"用户不想做"。
  let timedOut = false;
  let waitedMs: number | null = null;
  if (input.unattended) {
    // 无人值守（自动化 / CLI headless）：全部自动允许（用户拍板），不建 pending、
    // 不 emitPermission。reply 按「允许一次」走下方正常流程 —— 破坏性操作的
    // 确认编排（orchestrateConfirm）仍会执行，留痕与备份语义不丢。
    reply = "once";
  } else if (activeMain) {
    reply = await new Promise<PermissionReply>((resolve) => {
      const followers = permissionFollowers.get(activeMain.id) ?? new Set();
      followers.add(resolve);
      permissionFollowers.set(activeMain.id, followers);
      const onAbort = () => {
        // 中断只取消自己：主请求与其他 follower 不受影响。
        const set = permissionFollowers.get(activeMain.id);
        if (set) {
          set.delete(resolve);
          if (!set.size) permissionFollowers.delete(activeMain.id);
        }
        resolve("deny");
      };
      input.signal?.addEventListener("abort", onAbort, { once: true });
      // 已经中断过时 addEventListener 不会再触发，这里补一次。
      if (input.signal?.aborted) onAbort();
    });
    // follower 不 emitSettled：界面卡片与应答按主请求配对，避免重复事件。
  } else {
    const id = randomUUID();
    const now = Date.now();
    /**
     * 等待时长：null = 前台会话不超时，一直挂到用户应答 / 中断 / 会话重置。
     * expiresAt 给一个"永远不到期"的哨兵值——重复请求合并靠它判断主请求是否
     * 还活着（p.expiresAt > Date.now()），MAX_SAFE_INTEGER 即永远可合并。
     */
    const waitMs =
      input.timeoutMs === null
        ? null
        : (input.timeoutMs ?? detectInteractionTimeoutMs((input.argsPreview ?? "").length));
    waitedMs = waitMs;
    const pending: PendingPermission = {
      ...request,
      ...(riskDetailLine ? { detail: { ...request.detail, "AI 风险判定": riskDetailLine } } : {}),
      id,
      conversationId: input.conversationId,
      messageId: input.messageId,
      toolName: input.toolName,
      argsPreview: input.argsPreview,
      createdAt: now,
      expiresAt: waitMs === null ? Number.MAX_SAFE_INTEGER : now + waitMs,
    };
    pendingPermissions.set(id, pending);
    emitPermission(pending);

    const denyPayload = () => ({
      conversationId: input.conversationId,
      id,
      reply: "deny" as const,
      permission: request.permission,
      pattern: request.pattern,
    });

    reply = await new Promise<PermissionReply>((resolve) => {
      const onAbort = () => {
        emitSettled(denyPayload());
        finish("deny");
      };
      const finish = (value: PermissionReply) => {
        const waiter = permissionWaiters.get(id);
        if (waiter?.timer) clearTimeout(waiter.timer);
        // 一个长回合可能问很多次：监听器不回收会在同一个 signal 上越挂越多。
        input.signal?.removeEventListener("abort", onAbort);
        permissionWaiters.delete(id);
        pendingPermissions.delete(id);
        resolve(value);
        // 挂在这条请求上的 follower 一起落定（见上方合并说明）。
        flushPermissionFollowers(id, value);
      };
      const waiter: Waiter<PermissionReply> = { resolve: finish, waitMs };
      if (waitMs !== null) {
        // 活动续期：touch 时把 expiresAt 重置为「now + 完整等待」并重设 timer。
        // 首次拉起也走这里，保证两条路径的超时行为完全一致。
        waiter.armTimer = () => {
          if (waiter.timer) clearTimeout(waiter.timer);
          pending.expiresAt = Date.now() + waitMs;
          waiter.timer = setTimeout(() => {
            timedOut = true;
            emitSettled(denyPayload());
            finish("deny");
          }, waitMs);
        };
      }
      permissionWaiters.set(id, waiter);
      // 不超时的前台请求不设定时器：只靠应答 / abort / cancelPendingForConversation 收尾。
      waiter.armTimer?.();
      input.signal?.addEventListener("abort", onAbort, { once: true });
      // 已经中断过时 addEventListener 不会再触发，这里补一次。
      if (input.signal?.aborted) onAbort();
    });
  }

  if (destructiveDesc !== null && destructiveDesc.riskLevel !== "low") {
    orchestrateConfirm({
      recognition: destructiveRecognition,
      description: destructiveDesc,
      conversationId: input.conversationId,
      workspace: input.workspace,
      reply,
    });
    if (reply === "deny") {
      return `用户拒绝了本次破坏性操作：${destructiveDesc.opType}（${destructiveDesc.targetPath}）。`;
    }
    // 删除类操作在这里提前 return，不落「本会话总是」规则 —— 删除每次都要申请，
    // 点过"总是"也一样（用户 2026-11-17 拍板：全自动下删除仍然要问）。
    grantForThisCall();
    return null;
  }

  if (reply === "deny") {
    if (timedOut) {
      const waitedMin = Math.max(1, Math.round((waitedMs ?? 0) / 60_000));
      return `授权请求等待 ${waitedMin} 分钟未获用户应答，已按拒绝处理：${request.title}（${request.permission} / ${request.pattern}）。这不是用户主动拒绝——如果用户稍后表示同意，可以重新发起同样的操作。`;
    }
    return `用户拒绝了本次操作：${request.title}（${request.permission} / ${request.pattern}）。请换一种不需要该授权的方式继续，或询问用户。`;
  }

  // 「本会话总是」/「始终允许」：把模式写成 allow 规则，下次直接放行。
  if (reply === "session" || reply === "workspace") {
    const scope = reply === "session" ? "session" : "workspace";
    const scopeRef = reply === "session" ? String(input.conversationId) : input.workspace;
    const patterns = request.always.length ? request.always : [request.pattern];
    for (const pattern of patterns) {
      grantPermission({
        scope,
        scopeRef,
        permission: request.permission,
        pattern,
        action: "allow",
      });
    }
    // 访问工作区之外还要过路径层：把目录加进白名单，工具才真的读得到 / 写得进。
    if (request.permission === "external_directory") {
      for (const pattern of patterns) {
        const dir = pattern.replace(/\/\*$/, "");
        addAuthorizedFolder(dir);
      }
    }
    // P5 Action Fusion：follow-up 命令的 pattern 按**它自己的权限名（bash）**落规则
    // —— 合并展示时它挂在文件请求的 always 候选里，但落库必须分开，否则下一次
    // 单独的 bash 调用匹配不到这条规则，"总是允许"名存实亡。
    if (followUpRequest) {
      for (const pattern of followUpRequest.always.length
        ? followUpRequest.always
        : [followUpRequest.pattern]) {
        grantPermission({
          scope,
          scopeRef,
          permission: followUpRequest.permission,
          pattern,
          action: "allow",
        });
      }
    }
  }
  // 「允许一次」不落任何规则 / 白名单，靠单次授权把这次调用放过去。
  // 例外：external_directory 的"允许一次"自动升级为 session 级 ——
  // 工作区外访问通常不是一次性的，反复弹窗的痛苦远大于"允许一次"的安全感。
  if (reply === "once" && request.permission === "external_directory") {
    const patterns = request.always.length ? request.always : [request.pattern];
    for (const pattern of patterns) {
      grantPermission({
        scope: "session",
        scopeRef: String(input.conversationId),
        permission: request.permission,
        pattern,
        action: "allow",
      });
      addAuthorizedFolder(pattern.replace(/\/\*$/, ""));
    }
  }
  grantForThisCall();
  return null;
}

/** UI 应答一个授权请求。 */
export function respondPermission(id: string, reply: PermissionReply): { ok: boolean } {
  const waiter = permissionWaiters.get(id);
  const pending = pendingPermissions.get(id);
  if (!waiter) {
    if (pending) {
      pendingPermissions.delete(id);
      // 一致性兜底：waiter 已不在但请求还挂着时，同样把 follower 放走，
      // 不然它们要陪跑到超时。
      flushPermissionFollowers(id, reply);
    }
    return { ok: false };
  }
  emitSettled({
    conversationId: pending?.conversationId ?? -1,
    id,
    reply,
    permission: pending?.permission ?? "",
    pattern: pending?.pattern ?? "",
  });
  waiter.resolve(reply);
  return { ok: true };
}

/** 会话中断时把该会话所有待处理授权收尾（按拒绝处理，工具会拿到明确原因）。 */
export function cancelPendingForConversation(conversationId: number): void {
  for (const pending of listPendingPermissions(conversationId))
    respondPermission(pending.id, "deny");
  for (const question of listPendingQuestions(conversationId)) {
    respondQuestion(question.id, []);
  }
}

/**
 * ask_user 工具的实现：把问题推给 UI，等用户填完再回传答案。
 * 返回的 answers 与 questions 一一对应（多选为数组拼接「、」）。
 */
export async function askQuestions(input: {
  conversationId: number;
  messageId: number | null;
  questions: QuestionPrompt[];
  signal?: AbortSignal;
  /** null = 不超时（前台会话）；数字 = 超时毫秒数；不传 = 默认超时（无人值守兜底）。 */
  timeoutMs?: number | null;
}): Promise<string[][]> {
  const id = randomUUID();
  // null = 前台会话不超时：只靠应答 / abort / cancelPendingForConversation 收尾。
  const waitMs =
    input.timeoutMs === null ? null : (input.timeoutMs ?? detectInteractionTimeoutMs(0));
  const pending: PendingQuestion = {
    id,
    conversationId: input.conversationId,
    messageId: input.messageId,
    questions: input.questions,
    createdAt: Date.now(),
    // 与 pendingPermissions 一致：不超时给"永远不到期"哨兵，到期时间随 touch 续期刷新。
    expiresAt: waitMs === null ? Number.MAX_SAFE_INTEGER : Date.now() + waitMs,
  };
  pendingQuestions.set(id, pending);
  emitQuestion(pending);

  return new Promise<string[][]>((resolve) => {
    const onAbort = () => {
      emitQuestionSettled({ conversationId: input.conversationId, id, answers: [] });
      finish([]);
    };
    const finish = (answers: string[][]) => {
      const waiter = questionWaiters.get(id);
      if (waiter?.timer) clearTimeout(waiter.timer);
      // 长回合可能问很多次，监听器不回收会在同一个 signal 上越挂越多。
      input.signal?.removeEventListener("abort", onAbort);
      questionWaiters.delete(id);
      pendingQuestions.delete(id);
      resolve(answers);
    };
    const waiter: Waiter<string[][]> = { resolve: finish, waitMs };
    if (waitMs !== null) {
      // 活动续期：touch 时把 expiresAt 重置为「now + 完整等待」并重设完整倒计时。
      waiter.armTimer = () => {
        if (waiter.timer) clearTimeout(waiter.timer);
        pending.expiresAt = Date.now() + waitMs;
        waiter.timer = setTimeout(() => {
          emitQuestionSettled({ conversationId: input.conversationId, id, answers: [] });
          finish([]);
        }, waitMs);
      };
    }
    questionWaiters.set(id, waiter);
    waiter.armTimer?.();
    input.signal?.addEventListener("abort", onAbort, { once: true });
    // 已经中断过的情况下 addEventListener 不会再触发，补一次。
    if (input.signal?.aborted) onAbort();
  });
}

export function respondQuestion(id: string, answers: string[][]): { ok: boolean } {
  const waiter = questionWaiters.get(id);
  const pending = pendingQuestions.get(id);
  if (!waiter) {
    if (pending) pendingQuestions.delete(id);
    return { ok: false };
  }
  emitQuestionSettled({
    conversationId: pending?.conversationId ?? -1,
    id,
    answers,
  });
  waiter.resolve(answers);
  return { ok: true };
}

/**
 * 活动续期：用户在授权卡上有交互（鼠标移动 / 键盘 / 滚动）时由 webview 上报，
 * 把等待倒计时重置为「now + 完整等待时长」—— 用户正在阅读就不算超时。
 * 返回 false 表示请求已落定（迟到的上报，无害）。
 */
export function touchPendingPermission(id: string): boolean {
  const waiter = permissionWaiters.get(id);
  const pending = pendingPermissions.get(id);
  if (!waiter || !pending) return false;
  // 不超时的请求本来就没有定时器，无需续期（但视为存活，返回 true）。
  waiter.armTimer?.();
  return true;
}

/** 同 touchPendingPermission，作用于 ask_user 提问等待。 */
export function touchPendingQuestion(id: string): boolean {
  const waiter = questionWaiters.get(id);
  if (!waiter) return false;
  waiter.armTimer?.();
  return true;
}
