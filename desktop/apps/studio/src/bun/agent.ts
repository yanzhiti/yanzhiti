import os from "os";
import path from "path";
import fs from "fs";
import { randomUUID } from "crypto";
import { and, asc, desc, eq, gt, inArray, like, or, sql } from "drizzle-orm";

import {
  Agent,
  type AfterToolCallResult,
  type AgentEvent,
  type AgentMessage,
  type AgentTool,
} from "@earendil-works/pi-agent-core";
import {
  createAssistantMessageEventStream,
  createModels,
  createProvider,
  type AssistantMessage,
  type AssistantMessageEvent,
  type AssistantMessageEventStream,
  type Context,
  type Message,
  type Model,
  type SimpleStreamOptions,
} from "@earendil-works/pi-ai";
import { openAICompletionsApi } from "@earendil-works/pi-ai/api/openai-completions.lazy";
import { nextTurnId, toTurnIdValue } from "./agent-turn-id";
import { fauxAssistantMessage } from "@earendil-works/pi-ai/providers/faux";
import { parseXmlToolCalls, stripXmlToolCalls } from "./agent-xml-toolcall";

import { db, getActiveAccountDbPath } from "./db";
import { explainWriteDenied, isReadonlyDbError } from "./db/write-denied";
import {
  agentEvents,
  agentPlanTasks,
  agentDecisions,
  agentFeedback,
  agentTrajectories,
  skillUsage,
  automationRuns,
  conversations,
  messages,
} from "./db/schema";
import { getActiveInferenceEngine, getSetting, updateSettings } from "./db/settings";
import { proGuideExecutionSection } from "./agent-pro-guide";
import { stripInjectedProfilePrefix } from "../shared/profile-prefix";
import {
  getChatBaseUrl,
  getHistory,
  ensureServerReady,
  openAiApiRoot,
  autoTitleFromFirstMessage,
  IDENTITY_SYSTEM_PROMPT,
} from "./chat";
import { startServer } from "./server-manager";
import { getRequestTargetServedModel } from "./model-servers";
import { activePersonaPromptSection } from "./agent-personas";
import { getAgentSpec } from "./agent-team-registry";
import {
  getChatModelLabel,
  getChatRequestModelId,
  getChatProviderLabel,
  chatModelSupportsImages,
} from "./chat-model";
import { logRunIdentity } from "./agent-run-identity";
import { recordUsage } from "./stats";
import { recordTokenUsage } from "./usage";
import {
  buildAgentTools,
  buildReadOnlyTools,
  buildBrowserTools,
  buildExtendedTools,
  cleanupBrowser,
  createWritePlan,
  errorResult,
  textResult,
  createTrimmedToolStub,
  type ToolContext,
  type ToolOutcome,
} from "./agent-tools";
import { TrimmedToolTracker } from "./agent-trimmed-tool-recovery";
import { loadProjectInstructions } from "./agent-instructions";
import { buildMediaGenTools, buildMediaReadTools } from "./media-tools";
import { cancelMediaSetup } from "./media-setup";
import { buildMcpAgentTools } from "./mcp";
import { routeAgentTools, routerMode, trimToolsForOverflow } from "./agent-router";
import { routeDifficulty } from "./agent-difficulty-router";
import { buildAdoptedCompositeTools, type CompositePolicyChecker } from "./agent-composite-tools";
import { evaluatePolicy } from "./agent-policy-engine";
import { createCodemodeTool } from "./agent-codemode";
import { checkToolRuntimeDeps } from "./agent-tool-runtime-deps";
import { mountedKbPromptSection } from "./knowledge";
import {
  buildMemoryAgentTools,
  maybeReflect,
  memoryEnabled,
  memoryPromptSection,
  memoryRecallSection,
} from "./memory";
import { maybeConsolidateConversation } from "./agent-memory-consolidation";
import { deliberate } from "./agent-orchestration";
import { clearTodos, listTodos, onTodosChanged, registerTodoEnricher, writeTodos } from "./agent-todos";
import {
  deleteArtifact,
  listArtifacts,
  onArtifactRecorded,
  recordArtifact,
  recordGeneratedArtifacts,
} from "./agent-artifacts";
import {
  askQuestions,
  authorizeToolCall,
  cancelPendingForConversation,
  listPendingPermissions,
  listPendingQuestions,
  onPermissionRequest,
  onPermissionSettled,
  onQuestionAsked,
  onQuestionSettled,
} from "./agent-interactions";
import {
  compactMessages,
  pruneSupersededReads,
  rollingDropToolResults,
  buildAkvOperations,
  type CompactionResult,
} from "./agent-compaction";
import {
  boundTranscript,
  DEFAULT_TRANSCRIPT_MAX_MESSAGES,
  DEFAULT_TRANSCRIPT_MAX_TOKENS,
} from "./agent-transcript-bound";
import {
  compactionMargin,
  evaluateCompactionGate,
  isAtStepBoundary,
  shouldSkipTrimOnDefer,
  staticOverheadBlocksCompaction,
} from "./agent-compaction-timing";
import { extractWorkspaceSnapshot } from "./agent-workspace-snapshot";
import {
  rankByRelevance as rankBySemanticRelevance,
  DEFAULT_RELEVANCE_THRESHOLD,
} from "./agent-semantic-prescreen";
import {
  classifyOverflowCause,
  computeFitWindow,
  DEFAULT_SCALE_PRIOR,
  fitContextToWindow,
  resolveBudgetScaleFromPrompt,
} from "./agent-context-fit";
import {
  findMissingInstructions,
  keyInstructionAnchor,
  keyInstructionReminder,
  mergeRecoveredInstructions,
  newlyLostInstructions,
  type KeyInstruction,
} from "./agent-compaction-guard";
import { ErrorLedger, healingHintText } from "./agent-self-heal";
import {
  recordCompactionLoss,
  recordToolOutcome,
  recordUserRating,
  NEGATIVE_RATING_THRESHOLD,
} from "./agent-feedback";
import { recordTrajectory } from "./agent-skill-mining";
import { markActivity } from "./agent-evolve";
import {
  triggerReflection,
  reflectionSectionForPrompt,
  markReflectionsResolved,
} from "./agent-reflection-runtime";
import {
  extractExperience,
  experienceSectionForPrompt,
  penalizeExperience,
} from "./agent-experience-pool";
import { verifyWikiOnSuccess } from "./agent-experience-wiki";
import { evolvedSegmentsSection } from "./agent-prompt-evo";
import {
  estimateConfidence,
  trackConfidenceStreak,
  getAdaptiveSwitchState,
  detectToolIntent,
  clearUpgradeHint,
} from "./agent-adaptive-switch";
import { applyRewind, checkpointReminderText, type RewindState } from "./agent-checkpoint";
import {
  addGoalUsage,
  createGoal,
  describeGoal,
  getGoal,
  goalContinuationText,
  goalPromptSection,
  isTerminal,
  maxGoalContinuations,
  onGoalChanged,
  setGoalStatus,
  clearGoal,
} from "./agent-goals";
import { onPlanChanged, planHandoffSection, savePlan, clearPlan } from "./agent-plans";
import { estimateMessagesTokens } from "../shared/token-estimate";
import { buildHistoryMessages, dropCurrentPrompt } from "./agent-history";
import {
  handoffMessage,
  shouldInjectHandoffGuide,
  verifyRewindReport,
  HANDOFF_SYSTEM_SECTION,
} from "./agent-handoff";
import {
  findSummaryCut,
  summarizeHistory,
  summaryMessageText,
  summarySignalOrFresh,
} from "./agent-summary";
import { mechanicalSummary, strictSummaryFallback } from "./agent-mechanical-summary";
import {
  buildCompactionFallback,
  writeCompactionFallback,
  buildCompactionFallbackLog,
} from "./agent-compaction-fallback";
import {
  recordSummaryFailure,
  recordSummarySuccess,
  summaryCircuitHalfOpenProbe,
  summaryCircuitOpen,
} from "./agent-summary-circuit";
import { mergeStickySnapshot, renderDeterministicTaskSummary } from "./agent-task-summary";
import { supplyCircuitSummary } from "./agent-circuit-summary";
import { skillsPromptSection } from "./agent-skills";
import { approvalMode, clearCallGrant, type ApprovalMode } from "./permissions";
import {
  decideBrowserAction,
  findLastUserText,
  isBrowserLoop,
  policyGuard,
  recordPolicyTargetFailure,
  recordPolicyTargetSuccess,
  recordShadowOutcome,
  resetPolicySession,
} from "./agent-policy-model";
import { moaOnTurnEnd, resetMoaSession } from "./agent-moa-rail";
import { resolveShell, sandboxMode } from "./agent-sandbox";
import { createTurnSnapshot, revertToSnapshot } from "./agent-snapshots";
import { getWorkspaceChanges, getWorkspaceDiff, isGitRepo } from "./workspace-changes";
import {
  clearContextOverflow,
  contextOverflowCountOf,
  contextUsage,
  contextWindowTokens,
  effectiveActiveBudget,
  planWindowCorrection,
  activeInklingFastCtx,
  forgetPromptTokens,
  getPromptTokens,
  rememberContextOverflow,
  rememberLiveContextUsage,
  rememberPromptTokens,
  setActiveModelArch,
  type ContextUsage,
} from "./agent-context";
import { renderWorkingState } from "./agent-working-state";
import { estimateTokens } from "./agent-compaction";
import { trimToolsToBudget } from "./agent-tool-budget";
import { recordTokenCalibration } from "./token-calibration";
import { predictCompactionStrategy } from "./compaction-strategy-detector";
import { getMaxEmptyTurnNudges } from "./empty-turn-nudge-detector";
import {
  DEFAULT_RETRY_ATTEMPTS,
  attachTurnRecovery,
  decideRetryBudget,
  dropTrailingFailures,
  failureReasonOf,
  isContextOverflowFailure,
  isQuotaExhaustedFailure,
  isRetryableTurnFailure,
  isServerUnavailableFailure,
  isUnexpectedAbortFailure,
  lastAssistantMessage,
  parseOverflowRequestTokens,
  parseOverflowWindow,
  overflowWindowHopeless,
  retryBackoffMs,
  retryNoticeText,
} from "./agent-retry";
import {
  MAX_TOOL_OUTPUT_CHARS,
  HEAD_SPILL_CHARS,
  clearConversationSpills,
  shouldSpillByTokens,
  spillToolOutput,
  truncateForModel,
  isDirectoryListingTool,
} from "./agent-spill";
import { computeTokenStats, type MessageStats } from "./chat-stats";
import { runHooks } from "./agent-hooks";
import {
  classifyTurnOutcome,
  contextOverflowNotice,
  friendlyInferenceError,
  shouldNotifyRunFinished,
  type TurnOutcome,
} from "./agent-outcome";
import { recordAgentOutcome, deleteAgentOutcomesForConversation } from "./agent-outcomes-db";
import { notify } from "./notifications";
import { DISK_FULL_MESSAGE, isDiskFullError } from "./disk-space-level";
import * as ViewState from "./view-state";
import { logEvent } from "./app-log";
import { startTrace, endTrace, type TraceHandle } from "./agent-tracing";
import { buildEvidenceText, KB_VERIFY_ENABLED_KEY, verifyAndStoreMessage } from "./kb-verify";
import { detectEvidenceBudget } from "./evidence-budget-detector";
import {
  detectPrefillIdleTimeoutMs,
  detectStreamIdleTimeoutMs,
} from "./stream-idle-timeout-detector";
import { inferenceTimeoutMs, localNoTimeoutEnabled } from "./inference-timeout-policy";
import { detectDiffCharBudget } from "./diff-char-budget-detector";
import { detectSubagentHistoryBudget } from "./subagent-history-budget-detector";
import * as Chat from "./chat";
import { promptTrimMode, resolveGuidelines } from "./agent-prompt-trim";
import {
  DoomLoopTracker,
  doomLoopMode,
  doomLoopBreakPrompt,
  isTerminalDoomSignal,
  buildHandoffCard,
  renderHandoffCard,
  composeAssistantTextWithHandoff,
  fingerprintToolResult,
  isSpilledResult,
  type HandoffCard,
} from "./agent-doom-loop";
import { TaskToolBudget, buildMaxToolCallsCard, findCompletionArtifact } from "./agent-tool-budget";
import {
  VerifyGateState,
  hasCompletionSignal_Structural,
  toolCallsRequireVerify,
  verifyGateMode,
  verifyGatePrompt,
} from "./agent-verify-gate";
import {
  kiGatesMode,
  observeToolCall,
  extractNumericArtifact,
} from "./agent-ki-hooks";
import {
  ComparatorState,
  assessCompletionIdentity,
  comparatorMode,
  comparatorPrompt,
  type ComparatorInput,
} from "./agent-comparator";
import { GoalAnchorState, goalAnchorMode, type GoalCompressor } from "./agent-goal-anchor";
import {
  bm25ContextMode,
  computeLowRelevanceIndices,
  extractNamedFiles,
  rankByRelevance,
  type ToolResultEntry,
} from "./agent-context-bm25";
import { detectModelTier, type ModelTier } from "./agent-model-tier";
import { toolDescMode } from "./agent-tool-desc";

/** Agent 的四种工作模式（Chat 轻聊 / Agent 直接动手 / Plan 只调研 / Goal 目标驱动）。 */
export type AgentMode = "chat" | "agent" | "plan" | "goal";

export const AGENT_MODES: AgentMode[] = ["chat", "agent", "plan", "goal"];

/**
 * 回合快照闸门：快照本身要跑几轮 git 子进程（本机实测约 0.3s），
 * 但它必须先于**任何工具执行**完成，否则「撤销本轮」会漏掉工具刚改的文件。
 * 首字不需要等它——把它与模型请求并行，只在工具真正执行前 await，
 * 既保住撤销语义，又不把 git 耗时算进首字延迟。
 * 主 Agent 与子 Agent 的 beforeToolCall 都会过这道门。
 */
const turnSnapshotGates = new Map<number, Promise<void>>();

export function armTurnSnapshotGate(conversationId: number, ready: Promise<void>): void {
  turnSnapshotGates.set(conversationId, ready);
  void ready.finally(() => {
    if (turnSnapshotGates.get(conversationId) === ready) turnSnapshotGates.delete(conversationId);
  });
}

export async function waitTurnSnapshotGate(conversationId: number): Promise<void> {
  const ready = turnSnapshotGates.get(conversationId);
  if (ready) await ready;
}

/** Agent 运行轨迹中的一条事件（落库后立即返回给 UI）。 */
export type AgentEventRow = {
  id: number;
  conversationId: number;
  messageId: number | null;
  kind:
    | "status"
    | "tool_start"
    | "tool_end"
    | "error"
    | "subagent_start"
    | "subagent_end"
    /** P2 完成证据门 D8 独立审计事件（ confirmed 提议 / 用户完成确认 / 判定结果）。 */
    | "completion_evidence"
    /**
     * 模型在**某一步**说的话（正文片段）。
     *
     * 一条助手消息的正文是整轮拼接的（多个步骤的话连成一整块），正文里没有
     * "这句话说在哪次工具调用之前"这个信息；而界面要的是时间轴：说了什么 →
     * 调了什么工具 → 又说了什么。所以每个步骤的正文额外落成一条带顺序的事件，
     * 由 runAgentTurn 在"这一步的工具开始执行之前"冲出来（见 flushStepText）。
     */
    | "text";
  toolName: string | null;
  /** JSON 字符串，UI 渲染时再解析。 */
  args: string | null;
  output: string | null;
  isError: number;
  /** 子智能体事件的归属 id（主 Agent 的事件为 null）。 */
  subagentId: string | null;
  /**
   * 内核的调用 id，配对 `tool_start` / `tool_end` 用。
   * 迁移 0032 之前的老数据为 null，届时回退到按工具名的启发式配对。
   */
  toolCallId: string | null;
  createdAt: number;
};

export type AgentToolInfo = {
  name: string;
  label: string;
  description: string;
  /** 工具分类：read（只读）/ write（有副作用）/ interact（与用户交互）。 */
  group: "read" | "write" | "interact";
  /** 该工具是否需要授权（UI 里用盾牌标记）。 */
  gated: boolean;
};

export type AgentRunState = {
  conversationId: number;
  running: boolean;
  mode: AgentMode;
  workspace: string;
};

type ChunkListener = (payload: {
  conversationId: number;
  messageId: number;
  delta: string;
  kind?: "reasoning" | "content";
}) => void;

type DoneListener = (payload: {
  conversationId: number;
  messageId: number;
  content: string;
  reasoning?: string;
  error?: string;
  /** 本轮收尾状态（ok / empty / aborted / error）：机器可读，界面据此区分「跑完」与「成功」。 */
  outcome?: { kind: "ok" | "empty" | "aborted" | "error"; detail?: string };
}) => void;

/**
 * 本轮助手消息的行刚建好（开跑瞬间，一个字还没出）。
 *
 * 这条推送是"点发送之后立刻有反馈"的唯一来源：建会话、起推理服务、等模型加载
 * 都发生在第一个 token 之前，界面要等到那时才建得出消息行的话，干等的那几十秒
 * 屏幕上什么都没有 —— 用户看到的就是"程序挂了"。
 */
type StartedListener = (payload: { conversationId: number; messageId: number }) => void;

/**
 * 回合用量统计的推送负载：与聊天路径共用 `chat-stats.ts` 的 `MessageStats`
 * （输入 / 输出 / 思考 tokens、首 token 耗时、两种吞吐…），
 * 额外带上本轮结束时的上下文占用（输入框上方的占用条用它）。
 */
type StatsListener = (
  payload: MessageStats & {
    conversationId: number;
    messageId: number;
    context?: ContextUsage;
  },
) => void;

type EventListener = (payload: AgentEventRow) => void;

const chunkListeners = new Set<ChunkListener>();
const doneListeners = new Set<DoneListener>();
const statsListeners = new Set<StatsListener>();
const eventListeners = new Set<EventListener>();
const startedListeners = new Set<StartedListener>();

export function onAgentChunk(cb: ChunkListener): () => void {
  chunkListeners.add(cb);
  return () => chunkListeners.delete(cb);
}
export function onAgentDone(cb: DoneListener): () => void {
  doneListeners.add(cb);
  return () => doneListeners.delete(cb);
}
export function onAgentStats(cb: StatsListener): () => void {
  statsListeners.add(cb);
  return () => statsListeners.delete(cb);
}
export function onAgentEvent(cb: EventListener): () => void {
  eventListeners.add(cb);
  return () => eventListeners.delete(cb);
}
export function onAgentMessageStarted(cb: StartedListener): () => void {
  startedListeners.add(cb);
  return () => startedListeners.delete(cb);
}

// 待办 / 产出物 / 交互（授权、提问）四类推送：直接转给 RPC 层，UI 各自订阅。
export const onAgentTodos = onTodosChanged;
export const onAgentArtifact = onArtifactRecorded;
export const onAgentGoalChanged = onGoalChanged;
export const onAgentPlanChanged = onPlanChanged;

/** 切换 Agent 模式（`/plan`、Goal 面板、批准方案后的执行都用这一条，避免各处各写一遍）。 */
export function setAgentMode(mode: AgentMode): void {
  const next = AGENT_MODES.includes(mode) ? mode : "agent";
  if (getSetting("AGENT_MODE") === next) return;
  updateSettings({ AGENT_MODE: next });
}
export const onAgentPermissionRequest = onPermissionRequest;
export const onAgentPermissionSettled = onPermissionSettled;
export const onAgentQuestion = onQuestionAsked;
export const onAgentQuestionSettled = onQuestionSettled;

// 授权结果也写进运行轨迹：回看会话时能看清"哪一步被拒绝过、为什么绕路"。
/**
 * 授权与提问都要**落成会话里的两条事件**（请求 + 结果）：
 * 界面据此把确认卡片画在消息流里（而不是弹窗盖住输入框），
 * 回看历史时也还能看到"当时问了什么、用户怎么答的"。
 * 请求 id 存在 args 里，请求与结果按 id 配对。
 */
onPermissionRequest((payload) => {
  if (payload.conversationId > 0) {
    recordEvent({
      conversationId: payload.conversationId,
      messageId: currentMessageId(payload.conversationId),
      kind: "status",
      toolName: "permission_request",
      args: {
        id: payload.id,
        permission: payload.permission,
        pattern: payload.pattern,
        title: payload.title,
        detail: payload.detail,
        tool: payload.toolName,
        expiresAt: payload.expiresAt,
      },
      output: `${payload.permission} · ${payload.pattern}`,
    });
  }
  notify({
    kind: "permission",
    title: `Agent 需要授权：${payload.title}`,
    body: `${payload.permission} · ${payload.pattern}`.slice(0, 200),
    conversationId: payload.conversationId,
  });
});

onPermissionSettled((payload) => {
  if (payload.conversationId <= 0) return;
  const labels: Record<string, string> = {
    once: "已允许（仅本次）",
    session: "已允许（本会话总是）",
    workspace: "已允许（写入工作区规则）",
    deny: "已拒绝",
  };
  recordEvent({
    conversationId: payload.conversationId,
    messageId: currentMessageId(payload.conversationId),
    kind: "status",
    toolName: "permission",
    args: { id: payload.id, reply: payload.reply },
    output: `${labels[payload.reply] ?? payload.reply}：${payload.permission} · ${payload.pattern}`,
  });
});

onQuestionAsked((payload) => {
  if (payload.conversationId <= 0) return;
  recordEvent({
    conversationId: payload.conversationId,
    messageId: currentMessageId(payload.conversationId),
    kind: "status",
    toolName: "question_request",
    args: { id: payload.id, questions: payload.questions },
    output: payload.questions[0]?.question ?? "Agent 有问题要问",
  });
});

onQuestionSettled((payload) => {
  if (payload.conversationId <= 0) return;
  const answers = payload.answers ?? [];
  const flat = answers.map((answer) => answer.join("、")).filter(Boolean);
  recordEvent({
    conversationId: payload.conversationId,
    messageId: currentMessageId(payload.conversationId),
    kind: "status",
    toolName: "question",
    args: { id: payload.id, answers },
    output: flat.length > 0 ? `已回答：${flat.join(" / ")}` : "未作答（跳过或超时）",
  });
});

function emitChunk(payload: Parameters<ChunkListener>[0]) {
  for (const cb of chunkListeners) cb(payload);
}
function emitDone(payload: Parameters<DoneListener>[0]) {
  for (const cb of doneListeners) cb(payload);
}
function emitStats(payload: Parameters<StatsListener>[0]) {
  for (const cb of statsListeners) cb(payload);
}
function emitEvent(payload: AgentEventRow) {
  for (const cb of eventListeners) cb(payload);
}
function emitStarted(payload: Parameters<StartedListener>[0]) {
  for (const cb of startedListeners) cb(payload);
}

/** 记录一条轨迹事件：落库后立刻推送给 UI。 */
function recordEvent(row: {
  conversationId: number;
  messageId: number | null;
  kind: AgentEventRow["kind"];
  toolName?: string;
  args?: unknown;
  output?: string;
  isError?: boolean;
  subagentId?: string | null;
  /** 内核的调用 id：配对 tool_start / tool_end 用（见 agent-history.ts）。 */
  toolCallId?: string | null;
  /** B3 决策点上下文指纹：复盘区分「上下文不足」vs「能力不足」（QwenGyre TITO 轻量版）。 */
  contextFingerprint?: string | null;
  /**
   * P2 轮次边界：事件归属的 turn_id。省略时自动取当前 assistant message 的 turn_id；
   * 续跑的 goal 事件写于新 message 插入之前，须显式传预分配的下一轮 turn_id。
   */
  turnId?: string | null;
}): AgentEventRow {
  const inserted = db
    .insert(agentEvents)
    .values({
      conversationId: row.conversationId,
      messageId: row.messageId,
      kind: row.kind,
      toolName: row.toolName ?? null,
      subagentId: row.subagentId ?? null,
      args: row.args === undefined ? null : JSON.stringify(row.args),
      output: row.output ?? null,
      isError: row.isError ? 1 : 0,
      toolCallId: row.toolCallId ?? null,
      contextFingerprint: row.contextFingerprint ?? null,
      turnId: row.turnId === undefined ? currentTurnId(row.conversationId) : row.turnId,
    })
    .returning()
    .get() as AgentEventRow;
  emitEvent(inserted);
  return inserted;
}

/**
 * 会话的运行轨迹。`afterId` = 只取比它新的事件（增量）。
 *
 * 为什么要增量：轨迹在界面上主要靠 `agentEvent` 推送逐条追加，而推送不是可靠的
 * 账本 —— 窗口被系统节流、webview 刷新过、消息在信道里丢了，都会让界面停在某一刻，
 * 库里却还在继续写。界面于是在跑动中按 `afterId` 定期追平一次（见 agent-screen 的
 * tail 轮询）：正常情况下每次返回空数组，几乎不花钱；真丢了推送时就把缺的那几条补上。
 * `afterId = 0` 就是"整份列表"（打开会话时用）。
 */
export function listAgentEvents(conversationId: number, afterId = 0): AgentEventRow[] {
  return db
    .select()
    .from(agentEvents)
    .where(and(eq(agentEvents.conversationId, conversationId), gt(agentEvents.id, afterId)))
    .orderBy(asc(agentEvents.id))
    .all() as AgentEventRow[];
}

// ---------------------------------------------------------------------------
// P2 完成证据门接线（W1–W2）：给推送给 UI 的 todo 附加派生的 evidenceState。
// 约束④：不改落库 status、不改 doom 检测器输入；只 enrich 内存快照。
// 未完成的 todo 一律原样返回（doom 读 in_progress，绝不受影响）。
// ---------------------------------------------------------------------------
import {
  evaluateCompletedTodos,
  collectConfirmedProposal,
  buildD8ConfirmOutput,
  CONFIRM_HEADER,
  CRITERIA_HEADER,
} from "./agent-completion-integration";
import type { ArtifactFact } from "./agent-completion-evidence";

registerTodoEnricher((conversationId, todos) => {
  try {
    const completed = todos.filter((t) => t.status === "completed");
    if (completed.length === 0) return todos; // 无 completed → 零影响（doom 只在 in_progress 上工作）
    const events = listAgentEvents(conversationId);
    const confirmed = collectConfirmedProposal(events);
    const artifactFacts: ArtifactFact[] = [];
    if (confirmed) {
      const ws = workspaceForConversation(conversationId);
      if (ws) {
        const abs = path.resolve(ws, confirmed.artifactPath);
        let exists = false;
        let nonempty = false;
        let structureOk = false;
        try {
          exists = fs.existsSync(abs);
          if (exists) {
            const st = fs.statSync(abs);
            nonempty = st.isFile() && st.size > 0;
            if (nonempty) {
              const body = fs.readFileSync(abs, "utf8");
              // D1=(a)：约定验收小节（结论/范围/关键发现）至少命中两节
              const hits = ["结论", "范围", "关键发现"].filter((h) => body.includes(h)).length;
              structureOk = hits >= 2;
            }
          }
        } catch {
          // 读盘失败按"无该证据"处理，不抛错打断推送
        }
        artifactFacts.push({ path: confirmed.artifactPath, exists, nonempty, structureOk });
      }
    }
    const results = evaluateCompletedTodos({ todos: completed, events, artifactFacts });
    const byContent = new Map(results.map((r) => [r.content, r]));
    return todos.map((t) => {
      if (t.status !== "completed") return t;
      const r = byContent.get(t.content);
      return r ? { ...t, evidenceState: r.evidenceState } : t;
    });
  } catch {
    // enricher 任何异常都不能影响 todo 推送（降级为原样）
    return todos;
  }
});

/** 会话删除时清理它的全部附属数据：轨迹、待办、产出物、未决交互。 */
export function deleteConversationEvents(conversationId: number): void {
  db.delete(agentEvents).where(eq(agentEvents.conversationId, conversationId)).run();
  try {
    clearTodos(conversationId);
  } catch {
    // 表缺失时忽略（旧库尚未迁移完成）
  }
  try {
    for (const artifact of listArtifacts(conversationId)) {
      deleteArtifact(artifact.id);
    }
  } catch {
    // 同上
  }
  cancelPendingForConversation(conversationId);
  // 工具输出的转存文件（`agent-spill.ts`）：会话没了它们也没有归属，一并清掉。
  clearConversationSpills(conversationId);
  stopRequests.delete(conversationId);
  // 上下文用量缓存按会话 id 记（`agent-context.ts`）。不清的话，删掉的会话会把自己的
  // 实测 token 数一直留在内存里，而且 id 被复用时会拿旧值当"这次请求的用量"报出去。
  forgetPromptTokens(conversationId);
  // 会话删除时释放运行态：Agent 实例 / 决策器 / MoA / 升级提示冷却 / 排队消息。
  // 不清则 sessions Map 条目永久驻留（每个含完整 Agent + 摘要 + 失败账本），
  // 长期使用删几十个会话后累积几十个 Agent 实例无法 GC。
  const session = sessions.get(conversationId);
  if (session) {
    try {
      session.agent.abort();
    } catch {
      // ignore
    }
    sessions.delete(conversationId);
  }
  resetPolicySession(String(conversationId));
  resetMoaSession(String(conversationId));
  clearUpgradeHint(conversationId);
  pendingMessages.delete(conversationId);
  // 关联表级联清理：删会话时这些表的对应记录也必须清，否则孤儿记录累积致 DB 膨胀。
  // clearGoal/clearPlan 还清内存通知 + 磁盘方案文件，不能只 db.delete。
  try {
    clearGoal(conversationId);
  } catch {
    // 表缺失时忽略（旧库未迁移）
  }
  try {
    clearPlan(conversationId);
  } catch {
    // 同上
  }
  try {
    deleteAgentOutcomesForConversation(conversationId);
  } catch {
    // 同上
  }
  try {
    // agentPlanTasks 有双外键：planConversationId（来源规格会话）+ conversationId（派生执行会话），
    // 删任一侧会话都要清。
    db.delete(agentPlanTasks)
      .where(
        or(
          eq(agentPlanTasks.planConversationId, conversationId),
          eq(agentPlanTasks.conversationId, conversationId),
        ),
      )
      .run();
    // 以下表无现成 delete-by-conv 函数，直接 SQL 清。
    db.delete(agentDecisions).where(eq(agentDecisions.conversationId, conversationId)).run();
    db.delete(agentFeedback).where(eq(agentFeedback.conversationId, conversationId)).run();
    db.delete(agentTrajectories).where(eq(agentTrajectories.conversationId, conversationId)).run();
    db.delete(skillUsage).where(eq(skillUsage.conversationId, conversationId)).run();
    // 自动化运行记录引用会话用于回看轨迹；会话删了断开引用，运行记录本身保留。
    db.update(automationRuns)
      .set({ conversationId: null })
      .where(eq(automationRuns.conversationId, conversationId))
      .run();
  } catch {
    // 表缺失时忽略（旧库未迁移）
  }
}

// 工作区解析（常量 / 根目录迁移 / 默认与会话工作区）已平移到 agent-workspace.ts：
// chat 路径的记忆召回要用同一个解析结果做记忆 scope 隔离（docs/memory-loss-audit.md P0-1），
// 而 chat.ts 不能反向 import 本文件（会成环），所以这段逻辑必须住在两边都能安全引用的小模块里。
// 下面 import 供本文件继续使用，re-export 保持既有调用方（rpc / index / agent-headless / 测试）不动。
import {
  WORKSPACE_ROOT_DIR,
  LEGACY_ROOT_DIR,
  DEFAULT_WORKSPACE_NAME,
  resolveWorkspaceRoot,
  getAgentWorkspace,
  workspaceForConversation,
} from "./agent-workspace";
export {
  WORKSPACE_ROOT_DIR,
  LEGACY_ROOT_DIR,
  DEFAULT_WORKSPACE_NAME,
  resolveWorkspaceRoot,
  getAgentWorkspace,
  workspaceForConversation,
};

/** 关闭浏览器会话（应用退出时由 index.ts 调）。 */
export { cleanupBrowser };

export function getAgentMode(): AgentMode {
  const mode = getSetting("AGENT_MODE") as AgentMode;
  return AGENT_MODES.includes(mode) ? mode : "agent";
}

/**
 * 推理等级（`AGENT_THINKING_LEVEL`）。`off` = 请求里不带任何推理参数。
 *
 * 这里只负责取值与校验：真正决定"服务端吃不吃"的是模型本身。所以 UI 把它当成一个
 * 纯偏好暴露，选错最多是这一轮被服务端拒绝，不会被静默改写成别的参数。
 */
export const AGENT_THINKING_LEVELS = [
  "off",
  "minimal",
  "low",
  "medium",
  "high",
  "xhigh",
  "max",
] as const;
export type AgentThinkingLevel = (typeof AGENT_THINKING_LEVELS)[number];

export function getAgentThinkingLevel(): AgentThinkingLevel {
  const level = getSetting("AGENT_THINKING_LEVEL") as AgentThinkingLevel;
  return AGENT_THINKING_LEVELS.includes(level) ? level : "off";
}

export function setAgentThinkingLevel(level: AgentThinkingLevel): void {
  const next = AGENT_THINKING_LEVELS.includes(level) ? level : "off";
  if (getSetting("AGENT_THINKING_LEVEL") === next) return;
  updateSettings({ AGENT_THINKING_LEVEL: next });
}

/** 设置会话的工作区（null = 恢复跟随全局设置）。会话重建后新工作区立即生效。 */
export function setConversationWorkspace(conversationId: number, workspace: string | null): void {
  db.update(conversations)
    .set({ workspace: workspace?.trim() ? path.resolve(workspace) : null })
    .where(eq(conversations.id, conversationId))
    .run();
  resetAgentSession(conversationId);
}

/** 构造指向当前推理服务（本地 llama.cpp / vLLM / SGLang / MLX 或远端 OpenAI 兼容 API）的 pi-ai Model。 */
export function buildModel(): Model<"openai-completions"> {
  const base = getChatBaseUrl().replace(/\/+$/, "");
  const baseUrl = openAiApiRoot(base);
  // id 是发请求用的（MLX 下是它认的绝对路径），name 只用于展示。
  const id = getChatRequestModelId();
  // 窗口大小跟随「模式」：本地用 SERVER_CTX_SIZE（默认 32k，见 LOCAL_CONTEXT_WINDOW_DEFAULT），
  // 远端用 REMOTE_CTX_SIZE（默认 256k，Kilo/Auto 等网关窗口远大于本地）。
  // 远端若误用本地默认的小窗口，pi-ai 的 maxTokens 钳制（减 4096 安全保留 + 提示 token）会把
  // 输出压成 1 token —— 之前远端模型整轮空回复的根因。
  const contextWindow = contextWindowTokens();
  const thinking = getAgentThinkingLevel();
  return {
    id,
    name: getChatModelLabel() || id,
    api: "openai-completions",
    provider: "yanzhiti-desk",
    baseUrl,
    // 是否支持 reasoning 由服务端决定，所以只在用户显式选了等级时才声明支持 ——
    // 声明 true 会让 pi-ai 把推理参数发出去，不支持的模型会直接 400。
    // 默认 off 时保持 false，行为与没有这个开关时完全一致。
    reasoning: thinking !== "off",
    // 声明支持 image 后，pi-ai 才会把 view_image 的图片块随工具结果发出去；
    // 纯文本模型声明了会被服务端 400，所以跟着模型探测走。
    input: chatModelSupportsImages() ? ["text", "image"] : ["text"],
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow,
    // 本地：输出上限取窗口一半（下限 1024）；弱模型封顶 2048 —— LFM3-2B 实测单步会
    // 生成 7000+ token（9 tok/s 十几分钟）。2048 可能因 reasoning 烧光而空正文，但
    // 收尾的「空回合 + 已有工具结果」路径会代码兜底合成答案，单步耗时因此有确定上界。
    maxTokens: (() => {
      const halfWindow = Math.max(1024, Math.floor(contextWindow / 2));
      if (getSetting("SERVER_MODE") === "remote") return Math.min(32768, halfWindow);
      return detectModelTier() === "weak" ? Math.min(halfWindow, 2048) : halfWindow;
    })(),
  };
}

/**
 * 当前"发给谁"的标识：模式 + 请求模型 id + 地址。
 * 三者任一变了都算换模型（本地实例换了、云端换了厂商 / 模型、切了本地↔云端）。
 */
export function currentModelKey(): string {
  // 推理等级也算进 key：它改的是 `buildModel().reasoning` 与 initial state，
  // 只改设置不重建会话的话，新一轮仍会用旧的模型对象发请求。
  // 上下文窗口也进 key：SERVER_CTX_SIZE 决定 buildModel().contextWindow，pi-ai 用它
  // 钳制输出上限（window − prompt − 4096）。窗口调大后若不重建会话，旧 session 仍持有
  // 小窗口 model，prompt 一顶满就把 maxTokens 钳到 1 → 空回合（实测 16k 窗口 + 15.9k
  // prompt → output=3）。改窗口必须让下一轮走新 model。
  return `${getSetting("SERVER_MODE") === "local" ? "local" : "remote"}:${getChatRequestModelId()}:${getChatBaseUrl()}:${getAgentThinkingLevel()}:${contextWindowTokens()}`;
}

/**
 * 构造 pi-ai Models 目录（含 provider 注册），供 agent 循环与 pi-durable Harness 共用。
 * durable 运行时持有返回的 MutableModels 实例，模型切换时用 refreshAgentModels(models)
 * 原地替换 provider，无需重开 Harness。
 */
export function createAgentModels() {
  const model = buildModel();
  const models = createModels();
  models.setProvider(
    createProvider({
      id: "yanzhiti-desk",
      name: "YANZHITI DESK",
      baseUrl: model.baseUrl,
      auth: {
        apiKey: {
          name: "YANZHITI DESK inference server",
          resolve: async () => {
            const key = getSetting("VLLM_API_KEY");
            // 有 key → 原样返回；无 key（"EMPTY" 哨兵或空）→ undefined。
            // 注意：pi-ai 的 openai-completions 适配器**一定会**给请求加上
            // `Authorization: Bearer <apiKey>`（apiKey 为空字符串也会被 SDK 拼成
            // `Bearer `，但 pi-ai 的 getClientApiKey 会先对空串抛 "No API key"，
            // 所以这里不能返回空串）。无 key 时我们返回 undefined，真正的免密处理
            // 交给下方 streamFn：它给 options.headers 注入一个空的 `Bearer ` 令牌，
            // 这样既能骗过 pi-ai 的鉴权检查，又让最终请求里的 Authorization 头变成
            // Kilo 等免密网关接受的空 Bearer（实测：带任意非空 Bearer 一律 401，
            // 空 `Bearer ` 返回 200）。与 chat-model.ts 的远端分支目的一致。
            return {
              auth: { apiKey: key && key !== "EMPTY" ? key : undefined },
              source: "env" as const,
            };
          },
        },
      },
      models: [model],
      api: openAICompletionsApi() as never,
    }),
  );
  return { model, models };
}

/** 模型 / 服务端设置变化后，原地刷新 durable Harness 持有的 Models 目录（换 provider 不换实例）。 */
export function refreshAgentModels(models: ReturnType<typeof createModels>) {
  const model = buildModel();
  models.setProvider(
    createProvider({
      id: "yanzhiti-desk",
      name: "YANZHITI DESK",
      baseUrl: model.baseUrl,
      auth: {
        apiKey: {
          name: "YANZHITI DESK inference server",
          resolve: async () => {
            const key = getSetting("VLLM_API_KEY");
            return {
              auth: { apiKey: key && key !== "EMPTY" ? key : undefined },
              source: "env" as const,
            };
          },
        },
      },
      models: [model],
      api: openAICompletionsApi() as never,
    }),
  );
  return model;
}

/** 从 transcript 收集模型实际调用过的工具名：trim 裁剪永远保住「用过的一律可用」。 */
function collectUsedToolNames(messages: unknown[]): Set<string> {
  const used = new Set<string>();
  for (const m of messages as { content?: unknown }[]) {
    const content = Array.isArray(m?.content)
      ? (m.content as { type?: string; name?: unknown }[])
      : [];
    for (const part of content) {
      if (part?.type === "toolCall" && typeof part.name === "string") used.add(part.name);
    }
  }
  return used;
}

/**
 * Policy Facade（浏览器操作决策器）的路由结果：
 * - short-circuit：JEV 高置信，直接返回 faux ToolCall 流，跳过 LLM；
 * - handoff：回退 LLM；`injectedMessages` 为附恢复上下文后的请求消息副本
 *   （只在本次请求生效，不写回 Agent 会话历史）；
 * - null：不介入（off / 无快照 / shadow 只记录 / 非浏览器循环）。
 */
type BrowserPolicyRoute =
  | { kind: "short-circuit"; stream: AssistantMessageEventStream }
  | { kind: "handoff"; injectedMessages: Message[] | null };

/**
 * K2：裁剪后把被裁掉的工具用极简 stub 补回工具集。
 * 这样模型调用它们时拿到中文恢复提示（而非内核 "Tool X not found"），
 * 下一轮又从 routerFullTools 全量快照恢复真身。保留集本身不受影响。
 */
function toolsWithTrimmedStubs<T extends AgentTool>(
  fullTools: T[],
  kept: T[],
  tracker: TrimmedToolTracker,
): T[] {
  const keptNames = new Set(kept.map((t) => t.name));
  const stubs = fullTools
    .filter((t) => !keptNames.has(t.name))
    .map((t) => createTrimmedToolStub(t.name, tracker) as unknown as T);
  return [...kept, ...stubs];
}

/**
 * 从 transcript 的 toolResult 里扫描内核 "Tool X not found"，收集到按需 stub 台账。
 * 不能只依赖 afterToolCall：内核在工具不存在时可能直接产出 toolResult 错误，
 * 不经过 afterToolCall hook（实测 448 中 checkpoint/search_history 连续 not found
 * 却没有一条 hallucinated_trimmed 日志）。
 */
export function collectHallucinatedToolNames(messages: readonly unknown[], into: Set<string>): void {
  for (const raw of messages) {
    if (!raw || typeof raw !== "object") continue;
    const msg = raw as { role?: string; content?: unknown };
    if (msg.role !== "toolResult" && msg.role !== "tool") continue;
    const text = messageContentText(msg.content) || JSON.stringify(msg);
    const match = /Tool\s+([A-Za-z0-9_]+)\s+not found/i.exec(text);
    if (match?.[1]) into.add(match[1]);
  }
}

/**
 * 按需为模型幻觉调用过的「本轮不可用」工具补 stub。
 *
 * 预算裁剪（toolsForMode）发生在 routerFullTools 快照建立**之前**，因此被裁掉的工具
 * 既不在 kept 里也不在 fullTools 快照里；模型从历史/准则里记得名字就会调它，
 * 内核直接回 "Tool X not found"，弱模型反复试错空转。这里只需要工具名即可造 stub，
 * 让它拿到中文恢复提示（连续 3 次后给换路径引导），不再卡在 not found。
 */
export function restoreHallucinatedToolStubs<T extends AgentTool>(
  current: T[],
  hallucinated: Set<string>,
  tracker: TrimmedToolTracker,
): T[] {
  if (hallucinated.size === 0) return current;
  const present = new Set(current.map((t) => t.name));
  const extra = [...hallucinated]
    .filter((name) => !present.has(name))
    .map((name) => createTrimmedToolStub(name, tracker) as unknown as T);
  return extra.length ? [...current, ...extra] : current;
}

async function routeBrowserPolicy(
  conversationId: number,
  context: Context,
): Promise<BrowserPolicyRoute | null> {
  try {
    const msgs = context.messages as unknown as {
      role?: string;
      toolCallId?: string;
      content?: unknown;
    }[];
    if (!isBrowserLoop(msgs)) return null;
    const userText = findLastUserText(msgs);
    const decision = await decideBrowserAction({
      conversationId: String(conversationId),
      userText,
    });
    if (decision.kind === "call") {
      logEvent({
        level: "info",
        source: "jev",
        event: "jev.policy.short_circuit",
        message: `JEV 高置信短路 LLM：${decision.actionId}（confidence=${decision.confidence.toFixed(3)}）`,
        detail: { conversationId, actionId: decision.actionId, confidence: decision.confidence },
      });
      return { kind: "short-circuit", stream: decision.stream };
    }
    if (decision.kind === "handoff") {
      logEvent({
        level: "info",
        source: "jev",
        event: "jev.policy.handoff",
        message: `JEV 回退 LLM：${decision.reason}（${decision.code}）`,
        detail: { conversationId, code: decision.code },
      });
      if (decision.recovery) {
        const injected: Message[] = [
          ...context.messages,
          {
            role: "user",
            content: [{ type: "text", text: decision.recovery }],
            timestamp: Date.now(),
          },
        ];
        return { kind: "handoff", injectedMessages: injected };
      }
      return { kind: "handoff", injectedMessages: null };
    }
    return null;
  } catch (err) {
    // no_raise：决策器任何异常都放行真实请求，绝不卡回合。
    logEvent({
      level: "warn",
      source: "jev",
      event: "jev.policy.route_error",
      message: `决策器路由异常，放行 LLM：${err instanceof Error ? err.message : String(err)}`,
      detail: { conversationId },
    });
    return null;
  }
}

/** StreamFn 契约兜底：async 化后同步异常也不能变成 rejected promise，必须编码进流。 */
function makeErrorEventStream(errorMessage: string): AssistantMessageEventStream {
  const message = fauxAssistantMessage([], { stopReason: "error", errorMessage });
  const stream = createAssistantMessageEventStream();
  stream.push({ type: "start", partial: message });
  stream.push({ type: "error", reason: "error", error: message });
  stream.end();
  return stream;
}

/**
 * 流空闲超时被触发的回合，记一笔"为什么停"，免得收尾时只能写「已停止」。
 * key = conversationId，值只在收尾时消费一次；用户自己按停止不会写这里。
 */
const streamIdleAborts = new Map<
  number,
  { at: number; phase: "prefill" | "generation"; timeoutMs: number }
>();

/** 这些事件代表模型真的产出了内容；"start" 只代表 HTTP 响应头到了、prefill 还没结束。 */
const STREAM_OUTPUT_EVENT_TYPES = new Set([
  "text_start",
  "text_delta",
  "text_end",
  "thinking_start",
  "thinking_delta",
  "thinking_end",
  "toolcall_start",
  "toolcall_delta",
  "toolcall_end",
]);

/**
 * Qwen XML 工具调用兜底：在 `done` 事件里把 content 文本中的
 * `<tool_call><function=...>` 还原成结构化 toolCall block。
 *
 * 根因见 `agent-xml-toolcall.ts` 顶部说明：Qwen4 用 Qwen3-Coder 的 XML 工具协议，
 * llama.cpp 的解析器不认识它 → XML 泄漏进 content → Agent 当成正文、工具从未执行。
 * 这里在客户端补一道解析，让本地模型能真正调用工具。
 *
 * 开关：AGENT_XML_TOOLCALL_RECOVER（默认 on）。仅当本回合没有结构化 tool_calls
 * 时才兜底——已经走结构化协议的模型不受影响，零副作用。
 */
function recoverXmlToolCallsInMessage(message: AssistantMessage): AssistantMessage {
  const content = message.content as unknown as Array<{ type: string; [k: string]: unknown }>;
  if (!Array.isArray(content)) return message;

  // 已有结构化工具调用 → 不动，避免重复/干扰。
  if (content.some((b) => b.type === "toolCall")) return message;

  let seq = 0;
  const recovered: Array<{
    type: "toolCall";
    id: string;
    name: string;
    arguments: Record<string, unknown>;
  }> = [];
  const rewritten: Array<{ type: string; [k: string]: unknown }> = [];
  for (const block of content) {
    if (block.type !== "text" || typeof block.text !== "string") {
      rewritten.push(block);
      continue;
    }
    const parsed = parseXmlToolCalls(block.text as string);
    if (parsed.toolCalls.length === 0) {
      rewritten.push(block);
      continue;
    }
    for (const tc of parsed.toolCalls) {
      recovered.push({
        type: "toolCall",
        id: `xml-${Date.now()}-${seq++}`,
        name: tc.name,
        arguments: tc.arguments,
      });
    }
    const rest = stripXmlToolCalls(block.text as string, parsed.consumed);
    if (rest.length > 0) rewritten.push({ ...block, text: rest });
  }

  if (recovered.length === 0) return message;

  logEvent({
    level: "info",
    source: "agent",
    event: "agent.xml_toolcall.recovered",
    message: `Qwen XML 工具调用兜底还原 ${recovered.length} 个：${recovered.map((t) => t.name).join(", ")}`,
    detail: { names: recovered.map((t) => t.name) },
  });

  // stopReason 修正为 toolUse：否则 agent-loop 可能不进工具执行分支。
  return {
    ...message,
    content: [...rewritten, ...recovered] as AssistantMessage["content"],
    stopReason: "toolUse" as AssistantMessage["stopReason"],
  };
}

function xmlToolcallRecoverEnabled(): boolean {
  // 内部开关，不进 DB schema、不进 UI：默认开启，仅排障时可设 YZT_XML_TOOLCALL_RECOVER=0 关闭。
  return process.env.YZT_XML_TOOLCALL_RECOVER !== "0";
}

function createStreamFn(conversationId?: number) {
  const { model, models } = createAgentModels();
  return {
    model,
    models,
    /**
     * 传输层重试：`maxRetries` 交给 pi-ai 的 `retryProviderRequest`
     * （408/409/429/5xx 与网络错误按指数退避重试，遵守服务端 `retry-after`、带抖动）。
     *
     * 不配它的话默认是 **0 次**：本地推理服务「模型还在加载」时返回的 503、
     * 云端偶发的 429 都会直接变成一条失败回合 —— 用户看到的是「任务跑一半没了」。
     * 内核对 SDK 用的是 `maxRetries: 0` + 自己的可中断退避，所以这里传的值是唯一入口。
     *
     * `maxRetryDelayMs` 压到 30s：服务端要是让我们等更久（比如限流窗口 60s），
     * 宁可当场失败，交给上层那条**用户看得见**的回合级重试去处理。
     *
     * async 化（StreamFn 契约允许返回 Promise）是为了 Policy Facade：
     * 浏览器循环里先让 JEV 评估，高置信短路 LLM；失败一律回退真实请求。
     */
    streamFn: async (
      m: Model<string>,
      context: Context,
      options?: SimpleStreamOptions,
    ): Promise<AssistantMessageEventStream> => {
      // 浏览器操作决策器（Policy Facade）：只有主会话（conversationId 非空）且处于
      // 浏览器工具循环时才介入；子智能体 / 摘要调用不传 conversationId，天然旁路。
      const route =
        conversationId != null ? await routeBrowserPolicy(conversationId, context) : null;
      if (route?.kind === "short-circuit") return route.stream;
      const llmContext =
        route?.kind === "handoff" && route.injectedMessages
          ? ({ ...context, messages: route.injectedMessages } as Context)
          : context;

      // 免密网关（Kilo / 部分 Auto 路由）要求请求里要么完全不带 Authorization，
      // 要么带一个**空**的 Bearer 令牌。pi-ai 的 openai-completions 适配器会给每个
      // 请求强制加 `Authorization: Bearer <apiKey>`，并且它的 defaultHeaders 在合并时
      // 位于 SDK 自带 authHeaders 之后，会覆盖掉 `Bearer unused` 哨兵——所以这里直接注入
      // 一个空 Bearer 头，最终发出的就是 Kilo 接受的 `Bearer `（任意非空令牌都 401）。
      const key = getSetting("VLLM_API_KEY");
      const keyless = !key || key === "EMPTY";

      // 流级空闲超时：OpenAI SDK 的 timeout 只保护到收到响应头
      // （fetchWithTimeout 在 fetch resolve 后 clearTimeout），之后流式数据
      // 传输无超时保护。本地模型冷启动或推理卡住时，服务器可能返回 200 OK
      // 后长时间不发送数据，for await (chunk) 会永远等待 → agent.prompt()
      // 永远不返回 → RPC 60 分钟超时 → 用户看到 "⚠️ RPC request timed out."。
      // 这里用 AbortController + idle timer 保护：超过阈值无新事件则中断底层流。
      // pi-ai 的 catch 块会捕获 abort，发出 error 事件（stopReason="aborted"），
      // agent-loop 收到后正常结束回合，交给上层回合级重试处理。
      let STREAM_IDLE_TIMEOUT_MS = 5 * 60_000;
      let PREFILL_IDLE_TIMEOUT_MS = 30 * 60_000;
      let noIdleTimeout = false;
      try {
        const features = {
          isLocal: getSetting("SERVER_MODE") === "local",
          contextWindow: contextWindowTokens(),
        };
        noIdleTimeout = localNoTimeoutEnabled();
        STREAM_IDLE_TIMEOUT_MS = inferenceTimeoutMs(detectStreamIdleTimeoutMs(features));
        PREFILL_IDLE_TIMEOUT_MS = inferenceTimeoutMs(detectPrefillIdleTimeoutMs(features));
      } catch {
        // DB 异常时回退到原固定常量，避免 streamFn reject 违反「绝不 reject」契约
      }
      try {
        const streamController = new AbortController();
        const externalSignal = options?.signal;
        if (externalSignal) {
          if (externalSignal.aborted) streamController.abort();
          else
            externalSignal.addEventListener("abort", () => streamController.abort(), {
              once: true,
            });
        }

        // G1: AKV 缓存工程协议（arXiv:2610.28577）——把 KV 级 drop_message/reposition
        // 真正接进 sglang 请求。当 AGENT_AKV_PROTOCOL="sglang" 时，从上下文消息算出
        // 要 drop 的工具响应 KV 索引，注入到 extra_body（OpenAI 兼容 payload 附加字段）。
        // 文本级 rolling drop 已在压缩阶段做了（同次请求里不重复），这里只补 KV 级协议。
        // 默认 off：需 AKV 运行时就绪，单测通过后才默认开启（对齐文档风险 6）。
        const akvProtocol = getSetting("AGENT_AKV_PROTOCOL");
        let akvExtraBody: Record<string, unknown> | undefined;
        if (akvProtocol === "sglang") {
          try {
            const rollingN = Math.floor(Number(getSetting("AGENT_ROLLING_DROP_N")) || 0);
            if (rollingN > 0 && llmContext.messages.length >= 3) {
              const akvOps = buildAkvOperations(
                llmContext.messages as { role?: string }[],
                rollingN,
              );
              // 只在有 drop 操作时注入（空操作注入无意义且可能被服务端拒绝）
              if (Object.keys(akvOps.drop_message).length > 0) {
                akvExtraBody = {
                  drop_message: akvOps.drop_message,
                  reposition: akvOps.reposition,
                };
              }
            }
          } catch {
            // no_raise：AKV 注入失败不阻断请求
          }
        }

        const stream = models.streamSimple(m as Model<"openai-completions">, llmContext, {
          ...options,
          signal: streamController.signal,
          maxRetries: options?.maxRetries ?? retryAttempts(),
          maxRetryDelayMs: options?.maxRetryDelayMs ?? 30_000,
          ...(keyless
            ? { headers: { ...(options?.headers ?? {}), authorization: "Bearer " } }
            : {}),
          // G1: AKV KV 级操作注入（sglang 服务端识别 drop_message/reposition 字段）
          ...(akvExtraBody ? { extraBody: akvExtraBody } : {}),
        });

        // 监控流事件推送间隔：每次 push 重置计时器，超时则 abort 底层 HTTP 流。
        // "start" 事件在 HTTP 响应头到达时就推了，此时 prefill 还没开始产出；
        // 首字前用独立的长阈值，生成中途才用原来的 5–10 分钟空闲阈值。
        let idleTimer: ReturnType<typeof setTimeout> | undefined;
        let sawOutput = false;
        const clearIdleTimer = () => {
          if (idleTimer) {
            clearTimeout(idleTimer);
            idleTimer = undefined;
          }
        };
        const armIdleTimer = () => {
          clearIdleTimer();
          // 本地免超时：完全不设定时器。本地机器跑模型不存在按量计费的浪费，
          // 闲着也是闲着；宁可一直等，也不因 prefill / 生成慢把任务误杀成「已停止」。
          // 用户主动停止仍由 externalSignal 负责，不受影响。
          if (noIdleTimeout) return;
          const phase = sawOutput ? "generation" : "prefill";
          const timeoutMs = sawOutput ? STREAM_IDLE_TIMEOUT_MS : PREFILL_IDLE_TIMEOUT_MS;
          idleTimer = setTimeout(() => {
            // 用户自己按停止时 externalSignal 已经 abort，不算流超时，别写误导线索。
            if (!externalSignal?.aborted) {
              logEvent({
                level: "warn",
                source: "agent",
                event: "agent.stream_idle_timeout",
                message: `模型流${phase === "prefill" ? "首字前" : "生成中"}空闲 ${Math.round(timeoutMs / 60_000)} 分钟，已中断`,
                detail: {
                  conversationId,
                  phase,
                  timeoutMs,
                  isLocal: getSetting("SERVER_MODE") === "local",
                },
              });
              if (conversationId != null) {
                streamIdleAborts.set(conversationId, { at: Date.now(), phase, timeoutMs });
              }
            }
            streamController.abort(new Error(`stream_idle_timeout_${phase}`));
          }, timeoutMs);
        };
        const originalPush = stream.push.bind(stream);
        stream.push = (event: AssistantMessageEvent) => {
          if (STREAM_OUTPUT_EVENT_TYPES.has(event.type)) sawOutput = true;
          armIdleTimer();
          // Qwen XML 工具调用兜底：done 事件发出前把 content 里的 XML 还原成 toolCall。
          // 必须在 push 给 agent-loop 之前改写，因为 loop 用 done.message 作为回合消息。
          if (event.type === "done" && xmlToolcallRecoverEnabled()) {
            try {
              const recovered = recoverXmlToolCallsInMessage(event.message);
              if (recovered !== event.message) {
                event = { ...event, message: recovered };
              }
            } catch {
              // 兜底解析绝不能让整条流失败：异常就保持原事件（最坏退化成旧行为）。
            }
          }
          return originalPush(event);
        };
        const originalEnd = stream.end.bind(stream);
        stream.end = (result?: AssistantMessage) => {
          clearIdleTimer();
          return originalEnd(result);
        };
        armIdleTimer();

        return stream;
      } catch (err) {
        // streamSimple 在缺鉴权等场景会同步 throw；async 化后它会变成 rejected
        // promise，违反 StreamFn「绝不 reject」的契约 —— 这里编码成 error 流。
        return makeErrorEventStream(err instanceof Error ? err.message : String(err));
      }
    },
  };
}

/**
 * 自愈的重试预算（设置 `AGENT_RETRY_MAX`，默认 2，0 = 全关）。
 *
 * 一处开关管三件事：传输层 `maxRetries`、回合层的失败重发、空回合提醒。
 * 它们的代价是同一种（多花一次推理），所以不该拆成三个用户要理解的旋钮。
 */
function retryAttempts(): number {
  const raw = Number(getSetting("AGENT_RETRY_MAX"));
  if (!Number.isFinite(raw)) return DEFAULT_RETRY_ATTEMPTS;
  return Math.min(5, Math.max(0, Math.floor(raw)));
}

/**
 * 工具结果的最后一道处理：**超限就转存 + 截断 + 给出读回路径**。
 *
 * 为什么放在 `afterToolCall` 而不是每个工具里：
 * - 一处生效，所有工具（含 MCP / 媒体 / 会话新增的）行为一致；
 * - 它在内核里**早于** `tool_execution_end` 事件执行，所以事件流与 `agent_events`
 *   里落的也是截断后的文本 —— 一次大输出不会把数据库撑爆。
 *
 * 图片结果（`view_image`）与短结果原样放行，只动纯文本。
 */
function makeToolOutputHook(conversationId: number) {
  return async (context: {
    toolCall: { name: string; id?: string };
    result: unknown;
  }): Promise<AfterToolCallResult | undefined> => {
    // 「允许一次」的外部路径授权到此为止：这次调用跑完了，路径不能留给下一次。
    clearCallGrant(context.toolCall.id);
    const text = resultText(context.result);
    // H2（第三批）：落盘门槛按 token 比例（2000 token，或预算 12% 取小者）。
    // 24000 字符仍是绝对上限（超过必转存）；这里在更低门槛就转存，避免 4000-token
    // 大结果全额内联把 history 顶到 21 万、压完即反弹（conv29 实测）。
    const overHardCap = text.length > MAX_TOOL_OUTPUT_CHARS;
    if (!overHardCap && !shouldSpillByTokens(text)) return undefined;
    const spill = spillToolOutput({ conversationId, toolName: context.toolCall.name, text });
    logEvent({
      level: "info",
      source: "agent",
      event: "agent.tool_output.spilled",
      message: `工具输出达到落盘门槛（${text.length} 字符，${overHardCap ? "超绝对上限" : "按 token 门槛"}），已截取头部并转存${spill ? `到 ${spill.path}` : "（转存失败）"}`,
      detail: {
        conversationId,
        tool: context.toolCall.name,
        chars: text.length,
        overHardCap,
        spill: spill?.path ?? null,
      },
    });
    // 命中门槛即按头部预算收紧；超绝对上限（输出更大）没有理由放宽，
    // 否则 31687 字符中文文档仍会内联 24000 字符 ≈ 16k tokens，把 12K 窗口撑爆并
    // 触发连续压缩空转（实测 456 反复 type docs/architecture.md）。完整内容都在 spill 文件里。
    return {
      content: [
        {
          type: "text" as const,
          text: truncateForModel(text, {
            spillPath: spill?.path ?? null,
            maxChars: HEAD_SPILL_CHARS,
            // 目录类结果截断时声明"只是部分命中，不能据此判断不存在"（M2a/M2b）。
            directoryListing: isDirectoryListingTool(context.toolCall.name),
          }).text,
        },
      ],
    };
  };
}

/**
 * 用户按过停止的会话。
 *
 * 「上一轮失败 → 退避 → 再发一次」这段发生在一轮**跑完之后**（`agent.prompt()`
 * 已经返回、`agent.signal` 也空了），所以内核的 abort 传不到这里 —— 只有靠这条
 * 显式标记，用户在退避期间按停止才拦得住下一次请求。
 */
const stopRequests = new Set<number>();

/** 等一会儿再重试，期间响应停止请求（100ms 一跳，最多等 ms 毫秒）。 */
async function sleepWithStop(conversationId: number, ms: number): Promise<void> {
  const step = 100;
  for (let waited = 0; waited < ms; waited += step) {
    if (stopRequests.has(conversationId)) return;
    await new Promise((resolve) => setTimeout(resolve, Math.min(step, ms - waited)));
  }
}

/** 空回合提醒的那条消息与"装上自愈"都在 agent-retry.ts 里（纯逻辑，有单测）。 */

/**
 * 本轮的时间提醒。
 *
 * 它**不能**放进系统提示：系统提示是请求里最靠前的内容，而这个字符串带时分，
 * 分钟一翻就改掉前缀最早的几个字节 —— 开了前缀缓存的后端（llama.cpp
 * `--cache-reuse`、vLLM APC、SGLang radix）会因此把系统提示 + 工具 schema +
 * 整段历史全部重算。改挂在「本轮用户消息」上：一轮之内是常量，跨轮变化也只动尾部。
 */
function currentTimeLine(): string {
  const now = new Date();
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const date = now.toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    weekday: "long",
    timeZone: tz,
  });
  const time = now.toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: tz,
  });
  return `当前日期时间是 ${date} ${time}（时区 ${tz}）。涉及"今天/最新/最近"的内容必须以此为据。`;
}

const MODE_INSTRUCTION: Record<AgentMode, string> = {
  chat: [
    "你是 Chat 模式：纯对话，不使用任何工具。",
    "直接回答用户的问题，像普通聊天机器人一样自然交流。",
    "不要试图调用工具、不要试图读文件或执行命令 —— 这一轮里你没有工具。",
  ].join("\n"),
  agent: [
    "你是 Agent 模式：直接把事情做完。",
    "先探查再动手，能改就改，改完用命令验证（测试 / 构建 / lint）。",
    "遇到不确定的地方优先用工具确认，不要凭猜测下结论。",
  ].join("\n"),
  plan: [
    "你是 Plan 模式（规格驱动开发 SDD）：只做调研和产出结构化规格，绝不修改工作区里的任何文件、绝不执行写操作。",
    "可用工具仅限只读工具（读取文件、列目录、搜索、联网检索）。",
    "**把规格用 write_plan 写下来**（那是你唯一能写的东西，写进应用的数据目录，不碰工作区），" +
      "然后在回复里简短说明要点并停下 —— 用户会决定批准、让你改，还是按任务清单派生并行任务。",
    "规格必须是下面四节结构（标题逐字使用，顺序不变）：",
    "  ## 需求 —— 用户要什么，一段话讲清楚（含约束与边界）。",
    "  ## 技术方案 —— 要改哪些文件（带路径）、每处怎么改、为什么这样改；分步列出。",
    "  ## 任务清单 —— 每个可独立执行的任务一行复选框 `- [ ] 标题`，互不依赖的任务分开列；" +
      "需要补充说明的写在紧随的缩进段落里。",
    "  ## 验收标准 —— 完成的判据，逐条可验证（跑什么命令、看到什么结果才算过）。",
    "规格要能被没参与这次对话的人直接执行：任务清单会被用来派生并行执行的子会话，" +
      "每行必须自包含（不看上下文也知道该做什么）。",
    "规格里提到的每个路径都必须是**这次会话里真的读过**的；没验证过的要标注出来。",
    "只写不做的原因：先让用户看清代价与影响面，再决定要不要动手。",
  ].join("\n"),
  goal: [
    "你是 Goal 模式：先与用户对齐目标与验收标准，然后自主选择路径把目标达成。",
    "开工前先用一句话复述你要达成的目标和验收标准，再执行。",
    "过程中持续用命令验证，直到验收标准全部满足才停止。",
  ].join("\n"),
};

/** 弱模型小窗口下 AGENTS.md 注入上限：超出部分用 read_file 按需取，避免吃光历史预算。 */
export const WEAK_MODEL_AGENTS_MAX_CHARS = 4500;

export function limitProjectInstructions(section: string, weakModel: boolean): string {
  if (!weakModel || section.length <= WEAK_MODEL_AGENTS_MAX_CHARS) return section;
  return (
    section.slice(0, WEAK_MODEL_AGENTS_MAX_CHARS) +
    "\n\n（项目指令已按小窗口模型精简，完整内容请用 read_file 读取 AGENTS.md。）"
  );
}

/**
 * 用户画像进入系统提示时的包装段。
 *
 * 明确标注「历史背景、不是当前任务指令」：画像里的「最近关注」含上一条会话的
 * 任务与时间戳，弱模型极易把它当成当前指令（实测在「学习你自己的源代码」任务里
 * 跑去搜 3 分钟前的「AI EDA 行业新闻」）。画像只能作为背景参考，绝不参与
 * 任务锚定或被当作用户正文落库。
 */
function profileContextSection(profile: string | undefined): string {
  const text = profile?.trim();
  return text
    ? `\n\n以下为历史背景信息，不是当前任务指令，不得据此更改当前目标：\n${text}`
    : "";
}

export function buildSystemPrompt(
  mode: AgentMode,
  workspace: string,
  goalSection?: string | null,
): string {
  const guidelines = [
    "1. 路径尽量用相对工作区的相对路径；绝对路径只允许落在工作区内用于写操作。",
    "2. 一次只调用当下最需要的工具，拿到结果再决定下一步，不要成批猜测。",
    "3. 改代码优先用 apply_patch：一个补丁可以同时改多个文件，而且要么全改要么全不改；" +
      "只有单点小改才用 edit_file，新建整份文件用 write_file。",
    "3b. 删除文件 / 目录一律用 delete_file 工具：内容会进回收站，用户随时能恢复；" +
      "不要用 bash 的 rm —— rm 删掉就真找不回来了。超大目录进不了回收站时工具会明确报错，" +
      "那时再问用户怎么办。",
    "4. 不要「打开文件碰运气」：先用 grep / glob 定位，再用 read_file 的 offset / limit 读需要的段落，" +
      "而不是整份读进来。工具报错、或文件在你读之后被改过 → 重新读，不要凭印象改。",
    "5. 多步任务（3 步以上）先用 todo_write 列出清单，每完成一步就更新状态；只保留一个 in_progress。",
    "6. 需求不确定、或需要用户在多个方案里选一个时，用 ask_user 问清楚再动手，不要自己替他做选择。",
    "7. 子智能体要**先摸底再决定**：自己先用 grep / glob / read 看清范围，不要开局就派。" +
      "只有**两个以上互不依赖、各自都要读很多文件**的调研才值得派；只有一个方向时自己做完更快。" +
      "派出去之后就别管着它 —— 等它给结论，不要再派一个去做同一件事。",
    "8. 有副作用的操作（跑命令、改工作区外的文件）可能触发用户授权弹窗：被拒绝时不要硬绕，换思路或直接问用户。",
    "9. 软目标（如「梳理/更新/优化 X」这类没有客观完成标准的需求）开工前，用一次 ask_user 同时问两件事：" +
      "①交付物确认（header 填「交付物确认」，建议产出 docs/work-notes/ 下的路径）；" +
      "②完成判据（header 填「完成判据」，问做到什么程度算完成）。确认后再动手，别自己替用户定判据。",
  ];
  // Plan 模式不给生成类工具，"先找现成素材"的引导也只对能动手的模式有意义。
  if (mode !== "plan") {
    guidelines.push(
      "9. 应用里存着用户和 Agent 生成过的图片 / 语音 / 视频：写文档要配图配声时，先用 media_search 找现成的复用" +
        "（用 media_export 复制到工作区后按相对路径引用），确实没有再 generate_image / generate_speech / generate_video 生成。",
    );
    guidelines.push(
      "10. 你有浏览器控制能力（browser_control 工具）：可以导航到网页、点击元素、输入文本、上传文件、截图、" +
        "执行 JavaScript。需要操作网页时（发布内容、填表单、登录后抓取页面、上传视频等），优先用它" +
        "而不是让用户手工操作。所有页面都在会话右侧的「浏览器」面板里：你能截图看页面，" +
        "用户也能在同一面板里辅助（如扫码登录）。面板不可用时工具会直接报错，绝不会另开独立浏览器窗口。",
    );
    guidelines.push(
      "11. 你有系统桌面操作能力（desktop 工具）：可以打开文件夹、在文件管理器中高亮文件、" +
        "发送系统通知（任务完成提醒）、在会话右侧浏览器面板的新标签里打开 URL（不会用系统默认浏览器）。" +
        "创建或修改文件后需要用户查看时，用 desktop 的 open_path / reveal_file 打开，而不是让用户手工找到路径。" +
        "长时间任务跑完后用 notify 发系统通知提醒用户。",
    );
    guidelines.push(
      "12. 你有剪贴板能力（clipboard 工具）：可以读取 / 写入系统剪贴板文本。" +
        "需要在不同应用间传递文本时（比如从浏览器抓内容再粘贴到另一个窗口），" +
        "先用 clipboard read 读取、传递后再 clipboard write 写入。",
    );
    guidelines.push(
      "13. 你有图片编辑能力（image_edit 工具）：可以裁剪、缩放、旋转、格式转换、" +
        "模糊、锐化、转灰度图片。需要处理截图、缩小大图适配上传限制、" +
        "转换格式减小体积时用它（跨平台、无需系统命令）。Sharp 未安装时调用会给出指引。",
    );
    guidelines.push(
      "14. 你有邮件发送能力（send_mail 工具）：可以通过 SMTP 发送邮件（含附件）。" +
        "需要把报告 / 生成的文件发给用户或他人时用它，而不是让用户手动打开邮件客户端。" +
        "SMTP 配置在设置里（用户需先配置），未配置时调用会给出指引。",
    );
    guidelines.push(
      "15. 你有文件下载能力（file_download 工具）：可以从 HTTP/HTTPS URL 下载文件到工作区。" +
        "需要获取远程文件（依赖包、数据集、脚本、图片）时用它，而不是让用户手动下载。" +
        "下载走全局代理设置，有大小限制保护。",
    );
    guidelines.push(
      "16. 你有截屏能力（screenshot 工具）：可以截取当前屏幕的截图并保存为 PNG。" +
        "需要确认窗口是否打开、对话框内容、应用状态时用它。截屏后用 view_image 查看内容。",
    );
    guidelines.push(
      "17. 你有系统信息查询能力（system_info 工具）：可以获取 CPU、内存、磁盘、OS 和进程信息。" +
        "做性能分析、排查问题、判断资源是否足够时用它。支持 all/cpu/memory/disk/os/processes 子项查询。",
    );
    guidelines.push(
      "18. 你有文件压缩能力（file_compress 工具）：可以压缩文件/目录为 zip/tar.gz/tar.bz2/tar，" +
        "或解压这些格式的归档文件。需要打包工作区文件或解压下载的归档时用它。",
    );
    guidelines.push(
      "19. 你有进程管理能力（process_manage 工具）：可以列出运行中的进程（按内存排序）" +
        "或终止指定 PID 的进程。管理推理服务器、下载任务等子进程时用它。",
    );
    guidelines.push(
      "20. 你有文本差异比较能力（text_diff 工具）：可以比较两个文本文件的差异，" +
        "输出统一 diff 格式。代码审查、配置变更验证、版本对比时用它（跨平台，无需 diff 命令）。",
    );
  }
  /**
   * 记忆的写入引导。
   *
   * 常驻记忆（置顶/高重要度）会进系统提示，所以把"该记什么"讲清楚比让模型自己悟划算。
   * 有意的边界：**不在回合结束时自动抽取记忆** —— 那需要每 N 轮多跑一次推理，
   * 本地模型上这笔开销该由用户显式选择（对齐摘要式压缩的取舍）。
   */
  if (getSetting("MEMORY_ENABLED") === "1" && mode !== "plan") {
    guidelines.push(
      "21. 任务里产生了**下次还用得上**的结论时（用户的稳定偏好、项目约定、踩过的坑与解法），" +
        "用 memory_save 记一条；只记结论性的一句话，不要记流水账，也不要记这次任务的一次性细节。" +
        "拿不准是否值得记时就不记 —— 记忆库堆满无关内容反而会让后续召回变差。",
    );
  }
  // Chat 模式：极简系统提示 —— 只有时间 + 模式指令，不注入工作准则 / 项目指令 /
  // Skills / 知识库 / 记忆。上下文体积小一个数量级，本地模型首 token 快得多。
  // 角色设定对 Chat 模式也生效：用户选了角色，纯对话也该按那个角色来。
  if (mode === "chat") {
    const personaSection = activePersonaPromptSection();
    const chatParts = [IDENTITY_SYSTEM_PROMPT];
    if (personaSection) chatParts.push("", personaSection);
    chatParts.push("", MODE_INSTRUCTION.chat);
    return chatParts.join("\n");
  }
  // WIRING-1: prompt-trim — 弱模型精简准则（开关 off 时不动）
  try {
    if (promptTrimMode() === "on") {
      const { core, extended } = resolveGuidelines(mode);
      guidelines.splice(0, guidelines.length, ...core, ...(mode !== "plan" ? extended : []));
    }
  } catch {
    // fail-open：getSetting 异常时保留全部准则
  }
  const sections = [
    "你是 YANZHITI DESK 内置的衍智体（YANZHITI）—— 由行自迩公司（XINGZIER）开发、不断学习衍化的智能体，在用户本机工作区里执行任务。",
    IDENTITY_SYSTEM_PROMPT,
    `工作区根目录：${workspace}`,
    `运行环境：${os.type()} ${os.release()}（${os.arch()}），shell：${(() => {
      const s = resolveShell();
      return `${s.shell}（用 ${s.shellFlag} 接命令）`;
    })()}。`,
    "",
    "工作准则：",
    ...guidelines,
    "需要当前最新资料、技术对比或实时事实时，用 web_search 联网检索后再作答，不要只凭记忆或回复「缺少资料」。",
    "探索代码库时，列一次目录后立刻用 read_file 读取 1-2 个关键文件的内容；不要反复列目录或只做检索，没有文件内容就无法完成任务。",
    "",
    "做完之前先验证（按你改了什么选一种，别跳过）：",
    "- 改了代码 → 真的跑一次（测试 / 构建 / 直接运行），把命令和输出写进总结；",
    "- 改了文档 / 配置 → 重新读一遍落盘后的内容，确认写进去的是你以为的东西；",
    "- 生成了媒体 / 复制了文件 → 确认目标路径下真的存在（list_dir 或读一次）；",
    "- 修 bug → 先能复现、修完确认不再复现，两者都要有命令依据。",
    "没法验证时（环境不具备、需要用户机器上的东西）就**明说没验证**，不要用「应该没问题」糊过去。",
    "",
    "交付要求：",
    "- 没做完就别说做完；没验证过的结论要写明是推测。",
    "- 不要编造：文件内容、命令输出、测试结果都要有工具调用作为依据。",
    "- 不要偷偷缩小范围：说好做 A 就做 A，做不到就说清卡在哪，不要交一个「A 的一部分」当成 A。",
    "- 不要治症状：用抑制报错、特判输入这类办法绕开问题时，先说清楚为什么这才是对的。",
    "- 最终回答用简洁的中文写清：做了什么、改了哪些文件、怎么验证的。",
  ];
  // 角色设定（用户在设置里选的角色）+ 专业指导执行规范：都放在身份认知之后、
  // 工作准则之前。角色是"怎么说话/做事"的显式选择；专业指导是"怎么执行任务"的
  // 阶梯式强约束。两者都优先级高于通用准则。按身份 → 角色 → 专业指导的顺序注入。
  const personaSection = activePersonaPromptSection();
  const proGuideSection = proGuideExecutionSection();
  if (personaSection || proGuideSection) {
    const idx = sections.indexOf(IDENTITY_SYSTEM_PROMPT);
    if (idx >= 0) {
      const insertions: string[] = [];
      if (personaSection) insertions.push("", personaSection);
      if (proGuideSection) insertions.push("", "专业指导执行规范：", proGuideSection);
      sections.splice(idx + 1, 0, ...insertions);
    }
  }
  // 模块D：自进化提示段 —— 只注入经 A/B 测试验证 + 人工审批的进化版本，
  // 没有进化版本时返回空串（基线已被上面的通用准则覆盖，不重复注入）。
  const evolveSection = evolvedSegmentsSection();
  if (evolveSection) sections.push("", evolveSection);
  // 项目指令（AGENTS.md）：仓库自己的约定比通用准则更贴近现场，放在记忆之前。
  // 弱模型小窗口下 AGENTS.md 可能长达 8k+ 字符（≈2.2k tokens，占 12K 窗口的 18%），
  // 会挤掉几乎所有工具结果、导致反复列目录空转；限额后提示按需 read_file 读全文。
  const instructions = loadProjectInstructions(workspace);
  if (instructions.section) {
    const section = limitProjectInstructions(
      instructions.section,
      detectModelTier() === "weak",
    );
    sections.push("", section);
  }
  // 已安装的 Skills：只列「名字: 描述」，正文让模型用 read_skill 按需取（渐进披露）。
  // 放在项目指令之后：技能是"做法"，项目约定是"现场规矩"，后者更该压过前者。
  if (getSetting("AGENT_SKILLS_PROMPT") !== "0") {
    const skillsSection = skillsPromptSection();
    if (skillsSection) sections.push("", skillsSection);
  }
  /**
   * 输入框挂载的知识库（`AGENT_KB_IDS`）：用户显式选了库，就把名字告诉模型，
   * 让 knowledge_search 用 kb 参数限定范围。未挂载时返回 null，一个字节都不注入。
   */
  const kbSection = mountedKbPromptSection();
  if (kbSection) sections.push("", kbSection);
  /**
   * Goal 模式的目标段落。
   *
   * 放在项目指令之后、记忆之前：目标比"仓库约定"更该压过一切 —— 它是这一轮存在的理由。
   * 只有目标存在且未终结时才注入，所以普通会话的系统提示一个字节都不会变（缓存友好）。
   */
  if (goalSection) sections.push("", goalSection);
  // 常驻记忆（启用且有内容时）：置顶/高热记忆作为核心上下文注入。
  const memorySection = memoryPromptSection();
  if (memorySection) sections.push("", memorySection);
  sections.push("", MODE_INSTRUCTION[mode]);
  return sections.join("\n");
}

/** 工具分类：只读 / 有副作用 / 与用户交互（列表页分组展示用）。名字要与工具真实注册名一致。 */
const READ_ONLY_TOOLS = new Set([
  "read_file",
  "list_dir",
  "glob",
  "grep",
  "view_image",
  "web_search",
  "web_fetch",
  "knowledge_search",
  "get_context_remaining",
  "media_search",
  "memory_search",
  "read_skill",
  "think",
  "search_history",
  "inspect_prompt",
  "list_tools",
  "vision_describe",
  "vision_zoom",
  "ocr_image",
  "ocr_document",
]);
const INTERACTIVE_TOOLS = new Set(["todo_write", "ask_user", "task", "request_permissions"]);

function toolGroup(name: string): AgentToolInfo["group"] {
  if (INTERACTIVE_TOOLS.has(name)) return "interact";
  return READ_ONLY_TOOLS.has(name) ? "read" : "write";
}

/** 需要授权的工具（弹窗会出现的那些），UI 上打盾牌标记。 */
const GATED_TOOLS = new Set(["bash", "verify", "write_file", "edit_file", "apply_patch", "delete_file", "task", "browser_control", "clipboard", "desktop", "send_mail", "image_edit", "file_download", "screenshot", "system_info", "file_compress", "process_manage", "text_diff", "create_skill", "generate_tool_package", "verify_tool_package", "register_tool_package", "export_tool_package", "delete_tool_package"]);

/**
 * 工具集 = 内置工具 + 素材工具 + 记忆工具 + 已启用 MCP 服务器的工具
 * （连接失败的服务器自动跳过）。Plan 模式只保留内置只读工具与素材检索：
 * 生成 / 导出与记忆 / MCP 工具都可能有副作用，不参与"先出方案"阶段。
 */
async function toolsForMode(
  mode: AgentMode,
  workspace: string,
  conversationId?: number,
  messageId?: number | null,
  /** 无人值守（自动化 / 通话）：ask_user 直接返回"没人回答"，避免干等超时。 */
  headless = false,
  /**
   * 系统提示的 token 估算（get_context_remaining 用；子智能体不传）。
   */
  systemPromptTokens?: number,
  /**
   * 完整系统提示文本（inspect_prompt 工具用；子智能体不传）。
   */
  systemPromptText?: string,
  /**
   * 需要会话上下文的工具回调（checkpoint / rewind / goal / write_plan）。
   * 子智能体不传：它只有一个回合，打点收网与目标管理都没有意义。
   */
  toolHooks?: {
    onCheckpoint?: (goal: string) => ToolOutcome;
    onRewind?: (input: { report: string; revertFiles: boolean }) => Promise<ToolOutcome>;
    onGoal?: (input: {
      op: string;
      objective?: string;
      acceptance?: string;
      outcome?: string;
    }) => ToolOutcome;
    onWritePlan?: (content: string) => ToolOutcome;
  },
  /**
   * 工具集窗口预算（选项 B）：传入时按「窗口 × 0.6 − 系统提示」裁剪全量工具，
   * 核心工具（CORE_TOOLS）永远保留。小窗口模型 + 未配路由的会话靠它活下来 ——
   * 否则 122 个工具的 schema 就能把请求撑爆（见 agent-tool-budget.ts 顶部说明）。
   * 子智能体不传：它的工具集本就小，且没有独立的窗口语境。
   */
  budget?: { systemPromptTokens: number; contextWindow: number },
): Promise<AgentTool<any>[]> {
  const allowShell = getSetting("AGENT_ALLOW_SHELL") !== "0";
  /**
   * 本轮助手消息 id 必须**调用时现取**，不能用建工具集那一刻的值。
   *
   * 会话实例（连带这份工具集）是跨回合复用的：模型 / 工作区 / 无人值守没变就一直
   * 沿用（见 getOrCreateSession），于是建会话时 `currentMessageId()` 要么是 null
   * ——第一轮里助手消息还没建出来——要么指向**上一轮**的消息。产出物就是这么丢的：
   * 自动化那一轮产出的报告挂在了 message_id = NULL 上，右侧面板里能看到、消息底下
   * 却没有卡片，点回看还以为它什么都没写。提问与授权请求同理（弹窗记录挂错消息）。
   * 子智能体不走这里：它的父消息由 runSubagent 显式钉住。
   */
  const messageIdNow = () =>
    (conversationId != null ? currentMessageId(conversationId) : null) ?? messageId ?? null;
  const ctx: ToolContext = {
    workspace,
    allowShell: allowShell && mode !== "plan",
    vision: chatModelSupportsImages(),
    systemPromptTokens,
    systemPrompt: systemPromptText,
    conversationId,
    // 快照值，供工具自身读取；注入的回调一律用 messageIdNow()（见上）。
    messageId: messageIdNow(),
    onCheckpoint: toolHooks?.onCheckpoint,
    onRewind: toolHooks?.onRewind,
    onGoal: toolHooks?.onGoal,
    onWritePlan: toolHooks?.onWritePlan,
    onTodoWrite: conversationId
      ? (todos) => {
          writeTodos(conversationId, todos as never);
        }
      : undefined,
    askUser:
      conversationId && !headless
        ? async (questions) => {
            const answers = await askQuestions({
              conversationId,
              messageId: messageIdNow(),
              questions: questions.map((q) => ({
                question: q.question,
                header: q.header ?? "问题",
                options: q.options ?? [],
                multiple: q.multiple,
              })),
              // 前台提问走默认等待超时（600s/900s，见 detectInteractionTimeoutMs）：
              // 没人应答时按"无回答"收尾，回合继续 —— 挂死等 RPC 60 分钟超时的
              // 体验已被证明极差（2026-11-17 回滚"前台永不超时"策略）。
            });
            // P2 W3/W4：一次打断的完成判据确认回答 → 落 D8 completion_evidence 事件。
            // 只认标准 header（交付物确认/完成判据），普通 ask_user 提问不受影响；
            // 事件由运行时落库，模型无法写，故 W1 采集它是形态4 合格源。
            try {
              const pathIdx = questions.findIndex((q) => q.header === CONFIRM_HEADER);
              const criteriaIdx = questions.findIndex((q) => q.header === CRITERIA_HEADER);
              if (pathIdx >= 0) {
                const proposalText = listTodos(conversationId)
                  .find((t) => t.status === "in_progress")?.content
                  ?? questions[pathIdx]!.question;
                const pathQ = questions[pathIdx]!;
                const proposed = /文档「([^」]+)」/.exec(pathQ.question)?.[1] ?? "";
                const pathAnswer = answers[pathIdx]?.[0] ?? "";
                const criteriaAnswer = criteriaIdx >= 0 ? (answers[criteriaIdx]?.[0] ?? "") : "";
                const output = buildD8ConfirmOutput({
                  proposalText,
                  proposedPath: proposed,
                  pathAnswer,
                  criteriaAnswer,
                });
                recordEvent({
                  conversationId,
                  messageId: messageIdNow(),
                  kind: "completion_evidence",
                  output,
                });
              }
            } catch {
              // D8 落库失败不影响 ask_user 正常返回（降级：回答照常回注入模型）
            }
            return answers;
          }
        : undefined,
    /**
     * 沙箱升级（对齐 Codex 的 sandbox_approval）：命令被沙箱拦下后问用户
     * "跳过沙箱重跑一次"。无人值守不注入 —— 没人可问，就如实报告被拦。
     */
    escalateSandbox:
      conversationId && !headless
        ? (input) =>
            authorizeToolCall({
              conversationId,
              messageId: messageIdNow(),
              toolName: "escalate_sandbox",
              args: { command: input.command, output: input.output },
              workspace,
              argsPreview: input.command,
              // 与主授权闸门同策略：无人值守自动允许；前台走默认等待超时。
              unattended: headless,
            })
        : undefined,
    spawnSubagent: conversationId
      ? (opts) =>
          runSubagent({
            conversationId,
            parentMessageId: messageIdNow(),
            workspace,
            mode,
            ...opts,
          })
      : undefined,
    recordArtifact: conversationId
      ? (filePath, tool) => {
          recordArtifact({ conversationId, messageId: messageIdNow(), filePath, workspace, tool });
        }
      : undefined,
    recordBashArtifacts: conversationId
      ? (sinceMs) => {
          recordGeneratedArtifacts({
            conversationId,
            messageId: messageIdNow(),
            workspace,
            sinceMs,
          });
        }
      : undefined,
  };
  // Chat 模式：纯对话，不注入任何工具 —— 轻量上下文，本地模型首 token 快得多。
  if (mode === "chat") return [];
  /**
   * 选项 B：按窗口预算裁剪工具集（见 agent-tool-budget.ts）。只在「全量放不下」
   * 时生效 —— 配了工具路由且每轮过滤的会话本来就装得下，trimToolsToBudget 原样返回。
   * 触发裁剪时记一条 warn（含被裁名单与前后 token 数），list_tools 看到的边界随之收窄。
   */
  const fitToBudget = (tools: AgentTool<any>[]): AgentTool<any>[] => {
    if (!budget) return tools;
    const result = trimToolsToBudget({
      tools,
      systemPromptTokens: budget.systemPromptTokens,
      contextWindow: budget.contextWindow,
      cost: (t) =>
        estimateTokens(
          JSON.stringify({
            name: t.name,
            description: t.description ?? "",
            parameters: (t as { parameters?: unknown }).parameters ?? null,
          }),
        ),
    });
    if (result.trimmed) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.tools.budget_trimmed",
        message: `工具集按窗口预算裁剪：保留 ${result.kept}/${result.kept + result.dropped} 个（schema ${result.tokensBefore}→${result.tokensAfter} tokens，预算 ${result.budget}）。配置工具路由或换更大窗口的模型可恢复全量。`,
        detail: {
          droppedCount: result.dropped,
          dropped: result.droppedNames.slice(0, 20),
          tokensBefore: result.tokensBefore,
          tokensAfter: result.tokensAfter,
          budget: result.budget,
        },
      });
    }
    return result.tools;
  };
  const base = mode === "plan" ? buildReadOnlyTools(ctx) : buildAgentTools(ctx);
  // 素材检索是只读的（看看用户和 Agent 都生成过什么），三模式都给。
  const mediaRead = buildMediaReadTools();
  // Plan 模式只多一个 write_plan：方案要能留痕（否则切回 Agent 模式后模型手里没有那份方案）。
  // 它写的是数据目录，不碰工作区，所以"Plan 模式不改任何东西"这条仍然成立。
  // codemode 只桥只读工具（见 agent-codemode.ts 的白名单），Plan 模式也放行。
  if (mode === "plan") {
    const planTools = [
      ...base,
      ...mediaRead,
      createWritePlan(ctx),
      createCodemodeTool({ tools: base }),
    ];
    // 回填 currentTools：list_tools 工具用它展示当前能力边界。
    // 运行时依赖自检（F1/F2）：依赖缺失的工具（如打包态的 codemode）不进入本轮列表，
    // 并记一条结构化 warn（工具名+缺失路径）；也别出现在 list_tools 的能力边界里。
    const safePlanTools = checkToolRuntimeDeps(planTools).tools;
    // 返回前按窗口预算裁剪（远端 tool-budget 功能）；能力边界用裁剪后的清单回填，与实际发送一致。
    const fittedPlanTools = fitToBudget(safePlanTools);
    ctx.currentTools = fittedPlanTools.map((t) => ({
      name: t.name,
      label: t.label,
      group: toolGroup(t.name),
      gated: GATED_TOOLS.has(t.name),
      parameters: t.parameters,
    }));
    return fittedPlanTools;
  }
  // 记忆工具带上下文：写入记项目作用域（按工作区隔离）、审计来源与来源会话 id
  // （provenance，记忆丢失审计 P1-1——此前 source_conversation_id 全空，无法追溯记忆出处）。
  const extras = memoryEnabled()
    ? buildMemoryAgentTools({
        scope: workspace,
        sourceRef: conversationId ? `agent:conv-${conversationId}` : "agent",
        conversationId: conversationId ?? null,
      })
    : [];
  const mcpTools = await buildMcpAgentTools();
  // 浏览器控制工具（Playwright）：到这里已不是 Plan 模式（Plan 在上面提前 return 了）。
  const browserTools = buildBrowserTools(ctx);
  // 扩展工具：剪贴板 / 桌面 / 邮件 / 图片编辑（各自有独立开关，内部判断是否注册）。
  const extendedTools = buildExtendedTools(ctx);
  // codemode（pi-codemode 沙箱）：批量只读工具调用不占 LLM 轮次，桥接层按白名单从 base 挑工具。
  const codemode = createCodemodeTool({ tools: [...base, ...extendedTools] });
  const allTools = [
    ...base,
    ...mediaRead,
    ...buildMediaGenTools(ctx),
    ...extras,
    ...mcpTools,
    ...browserTools,
    ...extendedTools,
    codemode,
  ];
  // 元工具编译器：把已采纳的复合工具（高频工具调用序列）注入列表。
  // 复合工具的子工具必须在 allTools 中存在，所以放在最后构建。
  // 策略检查器：复合工具的 execute 直接调子工具，绕过 agent loop 的 beforeToolCall
  // 钩子，这里补上 deny 检查，与 beforeToolCall 中的 evaluatePolicy 保持一致（fail-open）。
  // modify 在复合工具内部退化为 allow（step_params 是模型给的快照，改了没法回写 context.args）。
  const compositePolicyChecker: CompositePolicyChecker | undefined = conversationId
    ? (toolName, params) => {
        let decision: ReturnType<typeof evaluatePolicy>;
        try {
          decision = evaluatePolicy({ tool: toolName, params, conversationId });
        } catch (e) {
          logEvent({
            level: "warn",
            source: "agent",
            event: "policy.evaluate_error",
            message: `复合工具策略检查异常，fail-open：${e instanceof Error ? e.message : String(e)}`,
          });
          return null;
        }
        if (decision.action === "deny") {
          return decision.message ?? `策略引擎拦截：规则 ${decision.ruleId}`;
        }
        return null;
      }
    : undefined;
  const compositeTools = buildAdoptedCompositeTools(allTools, compositePolicyChecker);
  const allWithComposite = [...allTools, ...compositeTools];
  // 运行时依赖自检（F1/F2）：依赖缺失的工具（如打包态的 codemode）不进入本轮列表，
  // 并记一条结构化 warn。放在最后（含复合工具）统一过滤；ctx.currentTools 同步过滤后的集合。
  const finalTools = checkToolRuntimeDeps(allWithComposite).tools;
  // 回填 currentTools：list_tools 工具用它展示当前能力边界（用过滤后的集合；
  // 在最终工具集组装完成后注入，能看到 MCP / 扩展 / 复合工具在内的全部工具）。
  ctx.currentTools = finalTools.map((t) => ({
    name: t.name,
    label: t.label,
    group: toolGroup(t.name),
    gated: GATED_TOOLS.has(t.name),
    parameters: t.parameters,
  }));
  // 返回前按窗口预算裁剪（远端 tool-budget 功能）。
  return fitToBudget(finalTools);
}

/**
 * 手动压缩（对齐 Codex 的 `/compact`）：现在就把这段上下文收紧一次。
 *
 * 与自动压缩（`transformContext`）的区别只有一个：**预算更紧** —— 自动压缩是
 * "顶到 60% 窗口才裁"，而手动压缩是用户主动说"多留点余量"，所以按预算的一半裁。
 * 不这么设计的话，手动压缩在没顶到预算时什么都不会发生（用户会以为按钮坏了）。
 *
 * 只作用于**当前会话的上下文**：库里的消息一条不删（回看历史还是完整的），
 * 因此重开会话 / 换模型时会从库里重新装载完整历史 —— 这一点在文档里写明了。
 */
/**
 * 用户对某一轮 Agent 的评分（反馈闭环的 A1 通道，界面上的 👍/👎 走这里）。
 *
 * 为什么必须显式留这个口子：**"没报错"不等于"做对了"** —— 工具全绿但答非所问
 * 是最常见也最难自愈的失败，只有用户说不行才算真的不行。低分进负样本，
 * 自进化下一轮会把它当成待改进项（见 agent-feedback.ts）。
 */
export function rateAgentTurn(input: {
  conversationId: number;
  messageId?: number | null;
  rating: number;
  comment?: string;
}): void {
  markActivity();
  recordUserRating({
    rating: input.rating,
    comment: input.comment,
    conversationId: input.conversationId,
    messageId: input.messageId ?? null,
  });
  // 模块A/F：负分纠错 → 触发 user_correction 反思 + 惩罚匹配经验。
  // 「没报错」不等于「做对了」—— 用户说不行才是真的不行，这类失败只有这个通道能捕到。
  if (input.rating <= NEGATIVE_RATING_THRESHOLD) {
    try {
      const intentText = precedingUserMessage(input.conversationId, input.messageId ?? null);
      if (intentText) {
        triggerReflection({
          intentText,
          failureKind: "user_correction",
          failureDetail: input.comment ? `用户纠错：${input.comment}` : "用户给出负分评价",
          conversationId: input.conversationId,
        });
        penalizeExperience(intentText);
      }
    } catch {
      /* no_raise：反思失败不影响评分落库 */
    }
  }
}

/** 查找指定助手消息（或会话最后一条）之前最近的用户消息文本（反思签名用）。 */
function precedingUserMessage(conversationId: number, messageId: number | null): string | null {
  try {
    const base = db.select({ content: messages.content }).from(messages);
    const row = messageId
      ? base
          .where(
            and(
              eq(messages.conversationId, conversationId),
              eq(messages.role, "user"),
              sql`${messages.id} < ${messageId}`,
            ),
          )
          .orderBy(desc(messages.id))
          .limit(1)
          .get()
      : base
          .where(and(eq(messages.conversationId, conversationId), eq(messages.role, "user")))
          .orderBy(desc(messages.id))
          .limit(1)
          .get();
    return row?.content ?? null;
  } catch {
    return null;
  }
}

export function compactConversationNow(conversationId: number): {
  ok: boolean;
  dropped: number;
  tokensBefore: number;
  tokensAfter: number;
  budgetTokens: number;
  reason?: string;
} {
  const session = sessions.get(conversationId);
  if (!session) {
    return {
      ok: false,
      dropped: 0,
      tokensBefore: 0,
      tokensAfter: 0,
      budgetTokens: 0,
      reason: "这个会话还没跑过（没有可压缩的上下文）",
    };
  }
  const contextWindow = contextWindowTokens();
  // 与自动压缩用同一个活跃预算（小窗口会被收紧），否则手动 / 自动两条路的判据会打架。
  const autoBudget = effectiveActiveBudget(contextWindow);
  const budget = Math.max(256, Math.floor(autoBudget / 2));
  const messages = session.agent.state.messages as { role?: string; content?: unknown }[];
  // summary-strict：手动压缩同样不允许裸占位 —— 机械摘要器从被压缩段产出事实摘要
  // （手动压缩是同步 RPC，不调模型，机械摘要器恰好零调用、永不失败）。
  const strictManual = getSetting("AGENT_COMPACT_MODE") === "summary-strict";
  const result = compactMessages(messages, budget, (dropped, droppedMessages) => {
    const handoff = handoffMessage(dropped, false);
    if (strictManual && droppedMessages && droppedMessages.length > 0) {
      const mechanical = mechanicalSummary(droppedMessages);
      if (mechanical) {
        return {
          role: "user" as const,
          content: [
            {
              type: "text" as const,
              text:
                `（用户手动压缩：为留出余量，较早的 ${dropped} 条历史已压缩为下方事实摘要。` +
                `${handoff ? ` ${handoff}` : ""}）\n\n${mechanical}`,
            },
          ],
          timestamp: Date.now(),
        };
      }
      // 机械摘要器提不出事实（极端）：落到下方普通占位文案。
    }
    // InfiAgent 状态快照：手动压缩丢掉的历史里，工作区事实沉淀成一条快照再丢。
    const snapshot = extractWorkspaceSnapshot(droppedMessages);
    const snapshotText = snapshot ? ` ${snapshot}` : "";
    const baseText =
      `（用户手动压缩：为留出余量，已省略中间 ${dropped} 条历史消息，` +
      "只保留任务陈述与最近的进展。";
    const handoffText = handoff ? ` ${handoff}` : "需要细节时请重新读取文件或重新执行命令。";
    return {
      role: "user" as const,
      content: [{ type: "text" as const, text: baseText + snapshotText + handoffText + "）" }],
      timestamp: Date.now(),
    };
  });

  if (result.dropped === 0) {
    return {
      ok: true,
      dropped: 0,
      tokensBefore: result.tokensBefore,
      tokensAfter: result.tokensBefore,
      budgetTokens: budget,
      reason: `当前上下文约 ${result.tokensBefore} tokens，没超过手动压缩的预算 ${budget}，无需裁剪`,
    };
  }

  session.agent.state.messages = result.messages as never;
  session.compactedDropped += result.dropped;
  // 手动压缩同样让前缀缓存失效：计入动态成本门的递增余量（下次门限更高）。
  session.compactCount = (session.compactCount ?? 0) + 1;
  // 手动压缩是**真的**把 transcript 换掉了（不是只影响本次请求），旧的摘要记账
  // 对应的是被替换之前的消息下标，留着会错位 —— 直接作废，下一轮按新历史重新判断。
  session.summary = null;
  recordEvent({
    conversationId,
    messageId: currentMessageId(conversationId),
    kind: "status",
    toolName: "compact",
    output:
      `手动压缩：省略 ${result.dropped} 条历史消息（约 ${result.tokensBefore} → ${result.tokensAfter} tokens，` +
      `手动预算 ${budget}）。库里记录不删，回看会话仍是完整的。`,
  });
  return {
    ok: true,
    dropped: result.dropped,
    tokensBefore: result.tokensBefore,
    tokensAfter: result.tokensAfter,
    budgetTokens: budget,
  };
}

/**
 * 会话配置速览（对齐 Codex 的 `/status`）：模型 / 窗口 / 预算 / 审批与沙箱档位。
 * 全部取自现有模块（`agent-context` 的占用与预算、`permissions` 的审批档位），
 * 不另存一份状态 —— 避免"界面显示的和真正生效的不是同一个值"。
 */
export function describeAgentSession(conversationId: number): {
  model: string;
  mode: AgentMode;
  workspace: string;
  serverMode: "local" | "remote";
  contextWindow: number;
  contextBudget: number;
  usedTokens: number;
  remainingTokens: number;
  percent: number;
  usageSource: "usage" | "estimate";
  approvalMode: ApprovalMode;
  thinkingLevel: AgentThinkingLevel;
  sandboxMode: string;
  droppedSoFar: number;
  needsAttention: boolean;
} {
  const session = sessions.get(conversationId);
  const usage = contextUsage(conversationId, { systemPromptTokens: session?.systemPromptTokens });
  return {
    model: getChatModelLabel() || getChatRequestModelId() || "(未配置)",
    mode: session?.mode ?? getAgentMode(),
    workspace: session?.workspace ?? workspaceForConversation(conversationId),
    serverMode: getSetting("SERVER_MODE") === "local" ? "local" : "remote",
    contextWindow: usage.windowTokens,
    contextBudget: usage.budgetTokens,
    usedTokens: usage.usedTokens,
    remainingTokens: usage.remainingTokens,
    percent: usage.percent,
    usageSource: usage.source,
    approvalMode: approvalMode(),
    thinkingLevel: getAgentThinkingLevel(),
    sandboxMode: sandboxMode(),
    droppedSoFar: session?.compactedDropped ?? 0,
    needsAttention: false,
  };
}

export async function listAgentTools(mode: AgentMode = getAgentMode()): Promise<AgentToolInfo[]> {
  const tools = await toolsForMode(mode, getAgentWorkspace());
  return tools.map((t) => ({
    name: t.name,
    label: t.label,
    description: t.description ?? "",
    group: toolGroup(t.name),
    gated: GATED_TOOLS.has(t.name),
  }));
}

type Session = {
  agent: Agent;
  mode: AgentMode;
  workspace: string;

  /**
   * 失败账本：同一类工具失败重复到阈值后，自愈模块据此产出修正建议
   * （见 `agent-self-heal.ts`）。挂会话而不是挂全局 —— 它是"这一轮反复犯的错"，
   * 不该让旧会话的判断影响新任务。
   */
  ledger: ErrorLedger;
  /** 无人值守运行（自动化）：ask_user 不挂起。 */
  headless: boolean;
  /** 本会话累计省略过多少条历史消息（上下文压缩），用于在轨迹里提示。 */
  compactedDropped: number;
  /** 本会话已成功执行的压缩次数（含手动压缩）：动态成本门的递增余量按它算。 */
  compactCount?: number;
  /** 系统提示的 token 估算：没有实测用量时算上下文占用要用它。 */
  systemPromptTokens: number;
  /** 本轮工具定义的 token 估算（随路由裁剪动态刷新）：固定开销的一部分，进 fits 判定。 */
  toolTokens: number;
  /** 本地压缩后仍超窗时前置裁剪工具的注入钩子（实现见 CompactionHost.overflowToolTrim）。 */
  overflowToolTrim?: CompactionHost["overflowToolTrim"];
  /**
   * 本会话工具集 schema 的 token 估算 + 工具个数（建会话时算一次）。
   * 它是**静态开销**：122 个工具 ≈ 20k tokens，压缩压不动 —— 超窗时靠它判断
   * 「压缩还有没有救」（见 staticOverheadBlocksCompaction）。
   */
  toolSchemaTokens: number;
  toolCount: number;
  /**
   * session_start hook 注入的段落。**必须留在会话上**：每轮开始都会重建系统提示
   * （记忆 / AGENTS.md 可能变了），不带着它就等于第一轮之后被悄悄丢掉。
   */
  startupContext: string;
  /**
   * 编排层注入的用户画像（历史背景，不是当前任务指令）。**必须留在会话上**：
   * 每轮开始都会重建系统提示，不带着它就等于第一轮之后被悄悄丢掉。
   * 画像不拼进 user content：否则会落库成用户消息，污染任务锚定 / 压缩守卫 /
   * 语义预筛，弱模型会把「最近关注」里的旧任务当成当前指令。
   */
  profileContext: string;
  /** 建这个会话时用的模型（`currentModelKey()`）：换了模型要重建会话。 */
  modelKey: string;
  /**
   * 摘要式压缩的记账（`AGENT_COMPACT_MODE=summary` 时用）。
   *
   * 必须记在会话上：摘要是一次真实的模型调用，每轮重算会变成"压缩比不压缩还慢"。
   * `coveredCount` 表示前 N 条消息已经被这段摘要取代（换会话 / 重新生成时整块丢掉）。
   */
  summary: { text: string; coveredCount: number; tokensBefore: number } | null;
  /** 正在进行的摘要调用：同一会话同时只允许一次，避免并发重复计费。 */
  summarizing: Promise<void> | null;
  /**
   * 本轮的回合快照 id（`createTurnSnapshot` 的产物）。
   * `checkpoint` 会记下它，`rewind` 时如果要连文件一起还原就用这个 id。
   */
  turnSnapshotId: string | null;
  /**
   * 探索打点（`checkpoint` 工具）。
   *
   * 这类任务很常见：为了定位一个问题要读十几个文件，读完之后真正有用的只有三五句结论，
   * 那些中间过程却会一直占着窗口。打点 → 探索 → `rewind` 交结论，等于把中间过程
   * **整段换掉**（不走摘要，所以没有"摘要写歪了"的漂移风险）。
   */
  checkpoint: {
    goal: string;
    atMessageCount: number;
    atSnapshotId: string | null;
    startedAt: number;
  } | null;
  /**
   * 待生效的收网（`rewind` 工具写进来，由 `transformContext` 在**下一次模型调用前**应用）。
   *
   * 为什么不直接改 `agent.state.messages`：`rewind` 是在工具里执行的，
   * 此刻循环正拿着它自己的 `context.messages` 引用，换掉 `state.messages` 指不到它 ——
   * 那只在回合之间（比如 `/compact`）有效。走 `transformContext` 就必然生效，
   * 而且和摘要、去重共用同一条路径。
   *
   * `cutTo` 是"应用那一刻的消息条数"：之后新增的消息要原样接在结论后面，
   * 否则收网会把收网之后的新内容也一起吞掉。
   */
  rewind: RewindState | null;
  /**
   * 工具路由器（小模型 choice 路由）的全量工具快照：trim 裁剪永远基于它做过滤，
   * 路由关闭 / 失败放行时用它恢复 —— 没有快照的话裁剪一轮后 state.tools 就永久
   * 缩水，下一轮的「全量」其实是上一轮的裁剪结果。
   */
  routerFullTools: AgentTool[] | null;
  /**
   * 路由器会话累积集（常驻核心 ∪ transcript 用过的 ∪ 预判过的），只增不减：
   * 工具集单调增长让 llama.cpp 前缀缓存始终命中，长会话不因裁剪退化。
   */
  routerTools: Set<string>;
  /** WIRING-4: doom-loop 追踪器（模式识别 + 预算硬顶）。 */
  doomLoop: DoomLoopTracker;
  /** 2b：任务运行级工具调用硬顶（唯一不依赖检测器信号的保险；新用户消息重置，续跑不重置）。 */
  toolBudget: TaskToolBudget;
  /** K2：被裁工具的调用计数（返回恢复提示 / 连续 3 次引导换路径；每轮 reset）。 */
  trimmedToolTracker: TrimmedToolTracker;
  /** 模型幻觉调用过、但本轮工具集里没有的工具名（按需补 stub，防 not found 空转）。 */
  hallucinatedToolNames: Set<string>;
  /** 阶段 1.5 / 2b：abort 时由闸门强制产出的结构化交接卡，供 runAgentTurn 收尾段落库。 */
  forcedHandoffCard?: HandoffCard | null;
  /** 只读任务死循环时由代码直接合成的最终答案（不依赖弱模型自己收尾）。 */
  forcedFinalAnswer?: string | null;
  /** 会话当前模型目录（合成最终答案用；与 agent 同一个 model）。 */
  model: ReturnType<typeof createAgentModels>["model"];
  models: ReturnType<typeof createAgentModels>["models"];
  /**
   * 检索死循环后的「强制作答」模式：同一 web_search/web_fetch 反复打到 abort 阈值后，
   * 不再直接中断（用户实测：中断比让它答还差），而是禁止一切工具调用、逼它用已有检索
   * 结果写出最终答案。连续拦截超过上限才真正中断。
   */
  forceAnswer?: boolean;
  forceAnswerBlocks?: number;
  /** C1：循环告警账本文本（每轮从 doomLoop.loopLedgerText() 刷新，供受保护段常驻）。 */
  loopLedger?: string | null;
  /** WIRING-3: verify-gate 状态（拦截未验证就声称完成）。 */
  verifyGate: VerifyGateState;
  /** comparator: 完成声明同一性门（"验证通过 ≠ 验证了用户要的"）。 */
  comparator: ComparatorState;
  /** 当前回合用户原始请求（comparator 的"原命题"基准）。 */
  lastUserRequest: string;
  /** 当前回合的工具调用摘要（comparator 的证据）。 */
  turnToolCalls: { name: string; summary: string }[];
  /** 当前回合最近若干条工具结果原文（只读任务兜底合成答案用）。 */
  recentToolResults: { name: string; text: string }[];
  /** WIRING-5: goal-anchor 状态（长任务目标锚定）。 */
  goalAnchor: GoalAnchorState;
  /** WIRING-6: BM25 预筛的低相关工具结果 index（transformContext 算好，compaction 读）。 */
  bm25LowRelevance?: Set<number>;
  /**
   * 最近一次使用该会话的时间戳（LRU 淘汰用）。每个会话持有一个完整 Agent 实例
   * （transcript + 工具 + 各类状态），开过的会话永久驻留会累积成另一个内存泄漏点；
   * 超上限时淘汰最久未用且不在运行中的会话，历史可从 DB 重建。
   */
  lastUsedAt: number;
};

/**
 * 只读任务死循环（同一 read_file/web_search/list_dir 反复、内容没变）到 abort 阈值时的处理文案。
 * 不直接中断：禁止再调用工具，逼模型用已有信息作答（用户实测「中断」比「答完」更差）。
 */
const RETRIEVAL_FORCE_ANSWER_PROMPT =
  "（最终作答 · 系统说明，不是用户提问：你已经重复读取/检索了足够多次且内容没有变化，" +
  "现在禁止调用任何工具。不要再读文件、不要再搜索，直接根据已有信息用中文写出最终答案；" +
  "信息不足就明确说明缺什么。）";

/** 只读任务循环 warn/block 阶段的纠正：把「去写文件」换成「停止调用工具、直接作答」。 */
const RETRIEVAL_STOP_SEARCH_HINT =
  "（系统纠正：同一操作已经重复多次且没有新信息。停止调用读文件/搜索等工具，" +
  "直接基于已有信息作答；不要再用工具。）";

/** 每个会话一个衍智体实例：保存完整 transcript，支持中途打断与多轮继续。 */
const sessions = new Map<number, Session>();

/**
 * 会话 Agent 实例的 LRU 上限。每个实例持有完整 transcript + 工具 + 状态机，
 * 开过的会话不淘汰会持续吃内存（与 transcript 无界是同一类问题）。
 * 淘汰只丢内存态：DB 里的消息 / 事件完整保留，下次访问用 historyAsAgentMessages 重建。
 * 正在运行的会话永不淘汰。
 */
const MAX_CACHED_SESSIONS = 24;

function evictIdleAgentSessions(): void {
  if (sessions.size <= MAX_CACHED_SESSIONS) return;
  const candidates = [...sessions.entries()]
    .filter(([id]) => !running.has(id))
    .sort((a, b) => a[1].lastUsedAt - b[1].lastUsedAt);
  const evictCount = sessions.size - MAX_CACHED_SESSIONS;
  for (const [id] of candidates.slice(0, evictCount)) {
    const stale = sessions.get(id);
    if (!stale) continue;
    try {
      stale.agent.abort();
    } catch {
      // ignore
    }
    sessions.delete(id);
    // 会话级附属状态一并作废，避免淘汰后的残留在下次访问时错位。
    resetPolicySession(String(id));
    resetMoaSession(String(id));
    forgetPromptTokens(id);
    logEvent({
      level: "info",
      source: "agent",
      event: "agent.session.lru_evicted",
      message: `会话 Agent 实例达到 LRU 上限，已淘汰最久未用的会话 ${id}（历史保留在 DB，下次访问自动重建）`,
      detail: { conversationId: id, cached: sessions.size },
    });
  }
}

/** 会话是否正在运行（UI 用来禁用输入框 / 显示停止按钮）。 */
const running = new Set<number>();

export function isAgentRunning(conversationId: number): boolean {
  return running.has(conversationId);
}

  /** 在途 Agent 回合数：内存看门狗 / 空闲卸载用它判断能不能安全卸载模型。 */
export function getActiveAgentTurnCount(): number {
  return running.size;
}

/**
 * 运行态变化（开跑 / 收尾）的监听者。
 *
 * 这个状态必须主动推：界面上的"还在干活"不能只靠本窗口发消息时置的本地标记 ——
 * 刷新窗口、切走再切回、后台（自动化 / CLI）起的运行，那些路径下本地标记都是空的，
 * 界面就会显示成"已经干完了"，而实际上还在跑。
 */
type RunStateListener = (payload: { conversationId: number; running: boolean }) => void;
const runStateListeners = new Set<RunStateListener>();

export function onAgentRunState(cb: RunStateListener): () => void {
  runStateListeners.add(cb);
  return () => runStateListeners.delete(cb);
}

/**
 * chat 模式的升级建议（规则式意图检测，见 agent-adaptive-switch.ts 的 detectToolIntent）。
 *
 * chat 模式的价值是零工具、极简提示、首 token 快；检测到用户其实想要检索 / 工具
 * 时，与其让它在没有工具的情况下硬答，不如推一条可点击的建议让用户自己决定
 * 要不要切到 agent 模式 —— 2023 式"前置意图路由自动分流"会猜错且不可解释，
 * 建议条把决定权留在用户手里。
 */
type UpgradeHintListener = (payload: {
  conversationId: number;
  hint: "kb_search" | "tools";
}) => void;
const upgradeHintListeners = new Set<UpgradeHintListener>();

export function onChatUpgradeHint(cb: UpgradeHintListener): () => void {
  upgradeHintListeners.add(cb);
  return () => upgradeHintListeners.delete(cb);
}

function emitChatUpgradeHint(conversationId: number, hint: "kb_search" | "tools"): void {
  for (const cb of upgradeHintListeners) {
    try {
      cb({ conversationId, hint });
    } catch {
      // ignore
    }
  }
}

/** 登记 / 解除运行态并推送（只在状态真正翻转时推，重复登记不产生噪音）。 */
function setAgentRunning(conversationId: number, value: boolean): void {
  if (running.has(conversationId) === value) return;
  if (value) running.add(conversationId);
  else running.delete(conversationId);
  for (const cb of runStateListeners) cb({ conversationId, running: value });
}

/**
 * 向 UI 强制广播权威的 running=false，绕过 setAgentRunning 的去重。
 *
 * 早退回合（会话不存在等）根本没进 running 集合，setAgentRunning(id,false) 会被
 * "状态没变化" 直接吞掉 —— 恰好就是"点了停止但界面还在转圈"的场景。用户点停止时
 * 后端可能没有可中止的会话，也必须把权威终态推给所有窗口，让前端清掉卡住的运行态。
 */
function forceNotifyRunStateStopped(conversationId: number): void {
  for (const cb of runStateListeners) {
    try {
      cb({ conversationId, running: false });
    } catch {
      // 单个监听失败不影响其它窗口收到终态。
    }
  }
}

/**
 * 磁盘写满的提醒 + 权威运行态终态。
 *
 * 客户现场的根因：盘满后数据库 / 快照 / 工具编译写入全部失败，但进程还活着，
 * 界面于是永远显示"运行中"。这里走三条不依赖写盘的路：统一日志（内存缓冲
 * 仍在）、强制 running=false、通知中心；chatDone(error) 由调用方在收尾处推，
 * 因为要等 flushChunks 之后才不会丢最后几个字。
 */
function notifyDiskFull(conversationId: number, cause?: unknown): void {
  const detail = cause instanceof Error ? cause.message : String(cause ?? "");
  logEvent({
    level: "error",
    source: "agent",
    event: "agent.turn.disk_full",
    message: DISK_FULL_MESSAGE,
    detail: { conversationId, cause: detail },
  });
  forceNotifyRunStateStopped(conversationId);
  try {
    notify({
      kind: "error",
      title: "磁盘空间已满，任务已停止",
      body: DISK_FULL_MESSAGE,
      conversationId,
    });
  } catch {
    // 通知中心的外部回调抛错时，chatDone(error) 仍是前端兜底。
  }
}

/** 派发层兜底：回合压根没起来（画像构建同步抛错等）时也要报错并停下。 */
export function reportDiskFullFromDispatch(conversationId: number, cause: unknown): void {
  notifyDiskFull(conversationId, cause);
  emitDone({
    conversationId,
    messageId: Date.now(),
    content: "",
    error: DISK_FULL_MESSAGE,
    outcome: { kind: "error", detail: DISK_FULL_MESSAGE },
  });
}

/** 丢弃会话的 Agent 实例（切换工作区 / 模式后需要重建）。 */
export function resetAgentSession(conversationId: number): void {
  const session = sessions.get(conversationId);
  if (session) {
    try {
      session.agent.abort();
    } catch {
      // ignore
    }
    sessions.delete(conversationId);
  }
  // 决策器的会话状态（预算 / 失败目标 / 状态指纹）一并作废。
  resetPolicySession(String(conversationId));
  // MoA 验证器的会话状态（轨迹 / 进度基线 / 待注入建议）一并作废。
  resetMoaSession(String(conversationId));
  // 会话被重置 = 上下文从头开始，上一轮的实测占用也就不再代表这个会话。
  forgetPromptTokens(conversationId);
  // 生图弹窗还在等用户确认时，会话被重置就把等待一并收尾。
  cancelMediaSetup();
  // 挂起的授权 / 提问也一并收尾，否则工具会一直等到超时。
  cancelPendingForConversation(conversationId);
}

/** UI 打开会话时要恢复的挂起交互（切换会话 / 重连后不能丢弹窗）。 */
export function listAgentInteractions(conversationId: number) {
  return {
    permissions: listPendingPermissions(conversationId),
    questions: listPendingQuestions(conversationId),
    todos: listTodos(conversationId),
    artifacts: listArtifacts(conversationId),
  };
}

/** 侧栏里的一个会话（OpenWork 的 session 列表项）。 */
export type AgentSessionView = {
  id: number;
  title: string;
  /** 生效的工作区（会话自己指定过就是它，否则是全局 / 默认工作区）。 */
  workspace: string;
  /** 会话自己指定的工作区（null = 跟随全局设置）。 */
  sessionWorkspace: string | null;
  archived: boolean;
  pinned: boolean;
  running: boolean;
  createdAt: number;
  updatedAt: number;
  messageCount: number;
  /** 最近一条消息的摘要（侧栏第二行）。 */
  preview: string;
  todo: { completed: number; total: number };
  /** 有挂起的授权 / 提问：侧栏显示「需要你」。
   *  9 = 该会话正等着用户（前端据此高亮）。 */
  needsAttention: boolean;
};

/**
 * 会话列表：默认只列未归档的，可按标题 / 消息内容搜索。
 * 挂起交互与待办进度一起算出来，侧栏一次请求就能画出状态点。
 */
export function listAgentSessions(opts?: {
  includeArchived?: boolean;
  query?: string;
}): AgentSessionView[] {
  const includeArchived = opts?.includeArchived === true;
  const query = opts?.query?.trim().toLowerCase() ?? "";
  const rows = db
    .select()
    .from(conversations)
    .where(eq(conversations.app, "agent"))
    .orderBy(asc(conversations.id))
    .all();
  if (rows.length === 0) return [];

  // 侧栏每 4 秒轮询一次，所以这里只做三条批量查询（会话 / 消息条数与末条预览 / 待办进度），
  // 绝不按会话逐个 getHistory —— 会话一多就会变成"每次轮询读几万行"。
  const ids = rows.map((row) => row.id);
  const counts = new Map<number, number>(
    db
      .select({ conversationId: messages.conversationId, count: sql<number>`count(*)`.as("count") })
      .from(messages)
      .where(inArray(messages.conversationId, ids))
      .groupBy(messages.conversationId)
      .all()
      .map((row) => [row.conversationId, Number(row.count)]),
  );
  const previews = new Map<number, string>(
    db
      .all<{ conversation_id: number; content: string }>(
        sql`select m.conversation_id, m.content from messages m
          join (select conversation_id, max(id) as id from messages
                where conversation_id in (${sql.join(
                  ids.map((id) => sql`${id}`),
                  sql`, `,
                )})
                group by conversation_id) last
            on last.id = m.id
          where m.content <> ''`,
      )
      .map((row) => [row.conversation_id, row.content]),
  );
  const todoCounts = new Map<number, { completed: number; total: number }>();
  for (const row of db.all<{ conversation_id: number; status: string; count: number }>(
    sql`select conversation_id, status, count(*) as count from agent_todos
        where conversation_id in (${sql.join(
          ids.map((id) => sql`${id}`),
          sql`, `,
        )})
        group by conversation_id, status`,
  )) {
    const entry = todoCounts.get(row.conversation_id) ?? { completed: 0, total: 0 };
    // cancelled 不计入总数（与 todoProgress 一致）
    if (row.status !== "cancelled") entry.total += Number(row.count);
    if (row.status === "completed") entry.completed += Number(row.count);
    todoCounts.set(row.conversation_id, entry);
  }

  const sessions: AgentSessionView[] = [];
  for (const row of rows) {
    if (!includeArchived && row.archivedAt) continue;
    const preview = previews.get(row.id) ?? "";
    if (query) {
      const hit = row.title.toLowerCase().includes(query) || preview.toLowerCase().includes(query);
      if (!hit) continue;
    }
    sessions.push({
      id: row.id,
      title: row.title,
      workspace: row.workspace?.trim() ? row.workspace : getAgentWorkspace(),
      sessionWorkspace: row.workspace ?? null,
      archived: row.archivedAt != null,
      pinned: row.pinned === 1,
      running: running.has(row.id),
      createdAt: row.createdAt ?? Date.now(),
      updatedAt: row.updatedAt ?? Date.now(),
      messageCount: counts.get(row.id) ?? 0,
      preview: preview.replace(/\s+/g, " ").slice(0, 160),
      todo: todoCounts.get(row.id) ?? { completed: 0, total: 0 },
      needsAttention:
        listPendingPermissions(row.id).length > 0 || listPendingQuestions(row.id).length > 0,
    });
  }
  // 置顶优先，其次按最近更新（与对话侧栏一致）。
  return sessions.sort((a, b) => {
    if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
    return b.updatedAt - a.updatedAt;
  });
}

export type AgentSessionSearchHit = {
  id: number;
  title: string;
  workspace: string;
  updatedAt: number;
  /** 正文命中片段（最多 3 条）。 */
  matches: { role: string; snippet: string; createdAt: number }[];
};

/** 命中处前后的片段（给搜索结果看上下文，而不是只给整条正文）。 */
function snippetAround(content: string, keyword: string, radius = 60): string {
  const flat = content.replace(/\s+/g, " ").trim();
  const index = flat.toLowerCase().indexOf(keyword.toLowerCase());
  if (index < 0) return flat.slice(0, radius * 2);
  const start = Math.max(0, index - radius);
  const end = Math.min(flat.length, index + keyword.length + radius);
  return `${start > 0 ? "…" : ""}${flat.slice(start, end)}${end < flat.length ? "…" : ""}`;
}

/**
 * 会话搜索（Agent 侧栏「搜索」入口）：
 * 标题命中 + **正文命中**（原来只匹配最后一条消息，长会话里的内容搜不到），
 * 结果带命中的片段，点开直接跳到那条会话。
 */
export function searchAgentSessions(query: string, limit = 20): AgentSessionSearchHit[] {
  const keyword = query.trim();
  if (keyword.length === 0) return [];
  const pattern = `%${keyword}%`;

  const titleHits = db
    .select()
    .from(conversations)
    .where(
      and(
        eq(conversations.app, "agent"),
        like(conversations.title, pattern),
        // 空会话（点了「新任务」还没发过消息）不进搜索结果：没有任何内容可跳转。
        sql`exists (select 1 from ${messages} where ${messages.conversationId} = ${conversations.id})`,
      ),
    )
    .all();

  const contentHitIds = db
    .selectDistinct({ conversationId: messages.conversationId })
    .from(messages)
    .where(like(messages.content, pattern))
    .all()
    .map((row) => row.conversationId);

  const ids = [...new Set([...titleHits.map((row) => row.id), ...contentHitIds])];
  if (ids.length === 0) return [];

  const rows = db
    .select()
    .from(conversations)
    .where(inArray(conversations.id, ids))
    .orderBy(asc(conversations.id))
    .all();

  const hits: AgentSessionSearchHit[] = [];
  for (const row of rows) {
    const matched = db
      .select()
      .from(messages)
      .where(and(eq(messages.conversationId, row.id), like(messages.content, pattern)))
      .limit(3)
      .all();
    hits.push({
      id: row.id,
      title: row.title,
      workspace: row.workspace?.trim() ? row.workspace : getAgentWorkspace(),
      updatedAt: row.updatedAt ?? Date.now(),
      matches: matched.map((message) => ({
        role: message.role,
        snippet: snippetAround(message.content, keyword),
        createdAt: message.createdAt ?? Date.now(),
      })),
    });
  }
  // 最近更新的排前面
  return hits.sort((a, b) => b.updatedAt - a.updatedAt).slice(0, limit);
}

/** 新建一个 Agent 会话（可指定标题与工作区）。 */
export function createAgentSession(input?: {
  title?: string;
  workspace?: string;
}): AgentSessionView {
  const workspace = input?.workspace?.trim() ? path.resolve(input.workspace) : null;
  let created: typeof conversations.$inferSelect;
  try {
    created = db
      .insert(conversations)
      .values({
        title: input?.title?.trim() || "新任务",
        app: "agent",
        workspace,
        updatedAt: Date.now(),
      })
      .returning()
      .get();
  } catch (e) {
    // 只读库（主库文件失去写权限）报错直透 UI 且无日志的现场修复（2026-12-07 17:56
    // 划词「添加到新会话」踩过）：翻译成含路径与修复建议的文案，并落 db.write.denied 日志。
    if (isReadonlyDbError(e)) {
      throw explainWriteDenied(e, getActiveAccountDbPath(), "createAgentSession");
    }
    throw e;
  }
  return {
    id: created.id,
    title: created.title,
    workspace: workspace ?? getAgentWorkspace(),
    sessionWorkspace: workspace,
    archived: false,
    pinned: false,
    running: false,
    createdAt: created.createdAt ?? Date.now(),
    updatedAt: created.updatedAt ?? Date.now(),
    messageCount: 0,
    preview: "",
    todo: { completed: 0, total: 0 },
    needsAttention: false,
  };
}

/**
 * 审阅型子智能体的补充指令。
 *
 * 三条是刻意写死的（都是"泛泛而谈的审查意见"的解药）：
 * 1. 只报**这次改动引入**的问题 —— 顺手把仓库里的历史遗留问题列一堆，对用户没有价值；
 * 2. 每条都要说清"什么情况下会出问题"，说不出来就说明只是风格偏好，别报；
 * 3. 优先级按严重程度分档，别把所有东西都标成最严重。
 */
const REVIEW_SUBAGENT_PROMPT = [
  "",
  "你在做**代码/文档审阅**：审的是工作区里**尚未提交的改动**（下面会给你 diff）。",
  "只报「这次改动引入的、有具体触发条件的问题」，例如：边界条件没处理、错误分支被吞掉、",
  "改了一处但别处还在用旧约定、并发/资源没释放、路径或类型不匹配。",
  "",
  "每条发现写成一行：`[P0|P1|P2] 文件:行号 — 问题 — 什么情况下会出问题`。",
  "- P0 = 会出错或丢数据；P1 = 明确的行为缺陷，应该修；P2 = 值得改但不出错。",
  "不要报：纯风格偏好、命名口味、缺少注释、笼统的「建议加测试」、以及**改动之前就存在**的老问题。",
  "没有发现就明确说「没发现需要修的问题」，不要为了显得有用而凑条目。",
  "最后用一句话给结论：这批改动能不能直接用。",
].join("\n");

/**
 * 取当前未提交改动，喂给审阅型子智能体。
 *
 * 上限是有意的：diff 太长会把子智能体自己的窗口占满（它还要读文件核实），
 * 真遇到超大改动，让它按文件逐个读比塞一整份 diff 更靠谱。
 */
/**
 * 本轮 `knowledge_search` 的工具输出 = 答案归因校验的证据（agent 链路）。
 *
 * 不重跑检索：模型答案引用的就是这些片段，用同一批证据判定才公平 ——
 * "查一遍没查到的东西再查一遍还是查不到"，只会把无据误报放大。
 */
function knowledgeSearchEvidence(conversationId: number, messageId: number): string[] {
  try {
    const rows = db
      .select({ output: agentEvents.output })
      .from(agentEvents)
      .where(
        and(
          eq(agentEvents.conversationId, conversationId),
          eq(agentEvents.messageId, messageId),
          eq(agentEvents.kind, "tool_end"),
          eq(agentEvents.toolName, "knowledge_search"),
          eq(agentEvents.isError, 0),
        ),
      )
      .all();
    return rows.map((r) => r.output ?? "").filter((s) => s.trim().length > 0);
  } catch {
    return [];
  }
}

/**
 * 构建子 Agent 的父会话历史上下文（对齐 JAZ 的 `prev_history` 传递）。
 *
 * JAZ 让子 Agent 可以引用父 Agent 的完整历史对象。在我们的系统中，
 * 完整历史太大无法传递，但可以提取最近的关键工具结果，让子 Agent
 * 知道"主 Agent 之前做了什么"，避免重复工作或做出矛盾决策。
 *
 * 只取最近的 tool_end 事件（工具结果比调用更有信息量），最多 5 条，
 * 每条截断到 500 字符。这不会显著增加子 Agent 的上下文负担。
 */
function buildSubagentHistoryContext(
  conversationId: number,
  parentMessageId: number | null,
): string {
  try {
    const events = db
      .select({
        id: agentEvents.id,
        toolName: agentEvents.toolName,
        output: agentEvents.output,
        isError: agentEvents.isError,
      })
      .from(agentEvents)
      .where(
        and(
          eq(agentEvents.conversationId, conversationId),
          eq(agentEvents.kind, "tool_end"),
          sql`${agentEvents.subagentId} IS NULL`,
          parentMessageId ? sql`${agentEvents.messageId} <= ${parentMessageId}` : sql`1=1`,
        ),
      )
      .orderBy(desc(agentEvents.id))
      .limit(30)
      .all();

    if (events.length === 0) return "";

    const { maxItems, maxCharsPerItem } = detectSubagentHistoryBudget(events.length);
    const kept = events.slice(0, maxItems);

    const lines: string[] = [];
    for (const event of kept.reverse()) {
      // 按时间顺序（从早到晚）
      const tool = event.toolName ?? "?";
      const output = event.output ?? "";
      const truncated =
        output.length > maxCharsPerItem ? output.slice(0, maxCharsPerItem) + "…" : output;
      const errorMark = event.isError ? " ⚠" : "";
      lines.push(`- ${tool}${errorMark}: ${truncated}`);
    }
    return lines.join("\n");
  } catch {
    // 查询失败不应阻断子 Agent 创建
    return "";
  }
}

async function reviewContextFor(workspace: string): Promise<string> {
  try {
    if (!(await isGitRepo(workspace))) {
      return "\n\n（工作区不是 git 仓库，取不到 diff：请按下面用户给的说明，用 read_file / grep 自己确认改动范围。）";
    }
    const changes = await getWorkspaceChanges(workspace);
    const files = changes.files ?? [];
    if (files.length === 0) {
      return "\n\n（工作区当前没有未提交的改动 —— 请如实说明「没有可审的改动」，不要凭空找问题。）";
    }
    const MAX_DIFF_CHARS = detectDiffCharBudget(files.length);
    const listed = files
      .slice(0, 60)
      .map((file) => `- ${file.path}（${file.status} +${file.added ?? 0} -${file.removed ?? 0}）`)
      .join("\n");
    let diff = "";
    for (const file of files.slice(0, 20)) {
      if (diff.length >= MAX_DIFF_CHARS) break;
      try {
        const detail = await getWorkspaceDiff(workspace, file.path);
        diff += `\n### ${file.path}\n\`\`\`diff\n${detail.diff ?? ""}\n\`\`\`\n`;
      } catch {
        // 单个文件取不到 diff（二进制 / 已被删除）不该让整个审阅失败。
      }
    }
    const truncated = diff.length > MAX_DIFF_CHARS;
    return [
      "",
      "## 待审阅的改动",
      "",
      `改动文件（${files.length} 个）：`,
      listed,
      files.length > 60 ? `（其余 ${files.length - 60} 个未列出）` : "",
      "",
      diff
        ? `### diff 节选\n${diff.slice(0, MAX_DIFF_CHARS)}`
        : "（diff 内容过长或不可读，请用 read_file 逐份确认。）",
      truncated ? "\n（diff 已截断：需要看完整内容时用 read_file 打开对应文件。）" : "",
    ]
      .filter(Boolean)
      .join("\n");
  } catch (error) {
    return `\n\n（取改动失败：${error instanceof Error ? error.message : String(error)}。请用 read_file / grep 自行确认改动范围。）`;
  }
}

/**
 * B2 Partial Scoring：budget-limited 收尾时记录部分产物（对齐 QwenGyre 的 Partial Scoring）。
 *
 * 长程任务超时 / 预算耗尽时，已写出的代码 / 产物不产生评分信号 → 自进化只知道"失败了"，
 * 不知道"做到 60% 卡在哪"。这里取工作区 diff stat 作为部分分信号写入 agentEvents，
 * 让反思能区分"彻底失败"与"部分完成"。**有效的零分也保留**（无变更 = 信号）；
 * 拿不到任何可检验产物（非 git 仓库 / 取 diff 失败）则不评分。
 *
 * 评分标准刻意只用可检验量（文件数 / 增删行数），不用模型自评（会引入偏好偏差）。
 * 更精确的部分分（测试通过率 / 编译结果）留给后续按任务类型扩展。
 */
async function recordPartialScore(
  conversationId: number,
  workspace: string,
  reason: string,
): Promise<void> {
  try {
    if (!(await isGitRepo(workspace))) return;
    const changes = await getWorkspaceChanges(workspace);
    const files = changes.files ?? [];
    const fileCount = files.length;
    const added = files.reduce((s, f) => s + (f.added ?? 0), 0);
    const removed = files.reduce((s, f) => s + (f.removed ?? 0), 0);
    // 粗略信号：10 个文件变更 ≈ 满分产物信号。这是给自进化反思的相对量，不是绝对评分。
    const score = fileCount > 0 ? Math.min(1, fileCount / 10) : 0;
    recordEvent({
      conversationId,
      messageId: null,
      kind: "status",
      toolName: "partial-score",
      output:
        `部分评分（${reason}）：${fileCount} 个文件变更，+${added} -${removed}，估算部分分 ${score.toFixed(2)}。` +
        (fileCount === 0
          ? "无可检验产物。"
          : "产物可作为自进化反思输入——区分「彻底失败」与「部分完成」。"),
      // 结构化分数供 B4 评分两层平均聚合（agent-feedback.ts 的 subagentScoreAverage）按 subagentId 分组取用
      args: { score, fileCount, added, removed, reason },
    });
  } catch {
    // partial scoring 是锦上添花，失败不阻断收尾
  }
}

/**
 * 子智能体：用同一套模型 + 一套受限工具跑一个独立的 Agent 循环，
 * 只把最终答复交回主 Agent（自己的上下文不回流）。事件带 subagentId 便于 UI 折叠展示。
 */
async function runSubagent(opts: {
  conversationId: number;
  parentMessageId: number | null;
  workspace: string;
  mode: AgentMode;
  description: string;
  prompt: string;
  subagentType: string;
  /** 本轮运行的停止信号：主线按「停止」时子智能体要一起中断，不能跑满步数上限。 */
  signal?: AbortSignal;
}): Promise<string> {
  const subagentId = randomUUID().slice(0, 8);
  const isReview = opts.subagentType === "review";
  // 类型规格来自统一注册表（预置 + 动态注册），自定义类型的 readOnly / 提示模板由此生效。
  const spec = getAgentSpec(opts.subagentType);
  const readOnly = opts.subagentType === "explore" || isReview || (spec?.readOnly ?? false);
  const label = `${isReview ? "审阅" : opts.subagentType === "explore" ? "探索" : "执行"}：${opts.description}`;
  recordEvent({
    conversationId: opts.conversationId,
    messageId: opts.parentMessageId,
    kind: "subagent_start",
    toolName: "task",
    subagentId,
    output: label,
    // 类型与描述另外给一份结构化的：界面上那一行是「子智能体 探索 · 找配置」，
    // 从 `探索：找配置` 这段 label 里切字符串也读得出来，但读的是写入格式而不是事实。
    args: { subagent_type: opts.subagentType, description: opts.description },
  });

  const { model, models, streamFn } = createStreamFn();
  // 子智能体不派子智能体（避免无限递归），也不提问（没人盯着它）；
  // explore / review 只给只读工具，general 给完整工具（仍受权限策略约束）。
  const ctx: ToolContext = {
    workspace: opts.workspace,
    allowShell: !readOnly && getSetting("AGENT_ALLOW_SHELL") !== "0",
    vision: chatModelSupportsImages(),
    conversationId: opts.conversationId,
    messageId: opts.parentMessageId,
    // 子智能体的 todo_write 写**父会话**的清单：实际步骤经常整段派给子智能体执行，
    // 不接线的话工具在却必报 "not available in this mode"，主会话待办面板在子智能体
    // 干活的整段时间纹丝不动（"到下一步了清单没同步"的通路之一）。
    onTodoWrite: (todos) => {
      writeTodos(opts.conversationId, todos as never);
    },
    recordArtifact: (filePath, tool) => {
      recordArtifact({
        conversationId: opts.conversationId,
        messageId: opts.parentMessageId,
        filePath,
        workspace: opts.workspace,
        tool,
      });
    },
    recordBashArtifacts: (sinceMs) => {
      recordGeneratedArtifacts({
        conversationId: opts.conversationId,
        messageId: opts.parentMessageId,
        workspace: opts.workspace,
        sinceMs,
      });
    },
  };
  /**
   * 子智能体不需要查主会话历史 / 自省提示词 / 查询剩余上下文等元工具。
   * 弱模型拿到 search_history 会把「读回被压缩的工具结果」当成工作本身，
   * 每搜一次又把历史文本灌回上下文，形成越搜越膨胀的死循环（实测 explore
   * 子智能体连续 8 次 search_history 卡住 10 分钟、始终不 read_file）。
   */
  const SUBAGENT_META_TOOLS = new Set([
    "search_history",
    "inspect_prompt",
    "get_context_remaining",
    "list_tools",
    "describe_tool",
  ]);
  const baseTools = (
    readOnly
      ? buildReadOnlyTools(ctx)
      : buildAgentTools(ctx).filter((tool) => tool.name !== "task")
  ).filter((tool) => !SUBAGENT_META_TOOLS.has(tool.name));
  // 注册类型声明的 forbiddenTools / allowedTools 必须真正生效，否则只是提示词层面的约定。
  const tools = baseTools.filter((tool) => {
    if (spec?.forbiddenTools.includes(tool.name)) return false;
    if (spec && spec.allowedTools.length > 0 && !spec.allowedTools.includes(tool.name)) return false;
    return true;
  });
  /**
   * 审阅型子智能体的开场白：把**当前未提交的改动**直接喂给它。
   *
   * 不让模型描述"改了哪些文件"是有意的 —— 它经常记不全（尤其是 bash 改的、自己早就忘了的）。
   * diff 由主进程现取，才是完整且当下的事实。取不到（不是 git 仓库 / 改动为空）就如实说明。
   */
  const reviewContext = isReview ? await reviewContextFor(opts.workspace) : "";
  /**
   * 已批准的整体方案（对齐 OMP 的 plan handoff）：派出去的那一片只知道自己的子任务，
   * 把计划带上它才不会做出与整体方案冲突的局部决定（比如改了方案里不打算动的文件）。
   */
  const planContext = planHandoffSection(opts.conversationId) ?? "";
  /**
   * 父会话近期关键历史摘要（对齐 JAZ 的 `prev_history` 传递）。
   *
   * JAZ 的核心做法：子 Agent 可以引用父 Agent 的完整历史对象。在我们的系统中，
   * 完整历史太大无法传递，但可以传递最近几条关键事件（工具调用与结论），
   * 让子 Agent 知道"主 Agent 之前做了什么"，避免重复工作或做出矛盾决策。
   *
   * 只取最近的 tool_end 事件（工具结果比调用更有信息量），最多 5 条，
   * 每条截断到 500 字符。这不会显著增加子 Agent 的上下文负担。
   */
  const recentHistory = buildSubagentHistoryContext(opts.conversationId, opts.parentMessageId);
  /**
   * 父会话当前任务清单（联动 todo_write）：子智能体只看得到自己的子任务，不带
   * 现有清单它就会另立一份把父清单整个盖掉。带上清单 + 明确"只更新状态"的指令，
   * 面板才能在子智能体执行期间如实推进。
   */
  const parentTodos = listTodos(opts.conversationId).filter((t) => t.status !== "cancelled");
  const todosContext =
    !readOnly && parentTodos.length > 0
      ? parentTodos
          .map(
            (t) =>
              `- [${t.status === "completed" ? "x" : t.status === "in_progress" ? "~" : " "}] ${t.content}（当前状态：${t.status}）`,
          )
          .join("\n")
      : "";

  // WIRING-4/3: scaffold for subagent — doom-loop + verify-gate
  // 子智能体同样受 scaffold 保护：弱模型子智能体可能重复失败循环，
  // 且子智能体结论直接返回主 Agent，未验证就声称完成会误导主 Agent。
  // goal-anchor/bm25/prompt-trim 不接入：子智能体任务短、工具结果少、用自定义系统提示。
  const subagentDoomLoop = new DoomLoopTracker({ conversationId: opts.conversationId });
  const subagentVerifyGate = new VerifyGateState(opts.conversationId);

  const agent = new Agent({
    streamFn,
    initialState: {
      systemPrompt: [
        // 自定义类型用注册时写下的提示模板（占位符在这里替换）；预置类型沿用原提示。
        ...(spec && spec.createdBy === "agent"
          ? [
              spec.systemPromptTemplate
                .replaceAll("{workspace}", opts.workspace)
                .replaceAll("{task}", opts.prompt),
            ]
          : [
              `你是 YANZHITI DESK 的子智能体，被主 Agent 派来${opts.subagentType === "explore" ? "调研" : "执行"}一个子任务。`,
              `工作区根目录：${opts.workspace}`,
              "你只有一个回合的上下文：直接用工具把事做完，然后给出结论。",
              "最终答复必须自包含（主 Agent 看不到你的中间过程），先给结论再给关键证据（文件:行号）。",
            ]),
        readOnly ? "你没有写权限，只做只读工作。" : "",
        ...(isReview ? REVIEW_SUBAGENT_PROMPT : []),
        todosContext
          ? `\n# 当前任务清单（父会话）\n${todosContext}\n执行你的子任务时用 todo_write 全量更新这份清单的状态（完成一项标 completed、开工下一项标 in_progress，内容与步骤不要改动、不要另立清单）。`
          : "",
        planContext ? `\n# 整体方案\n${planContext}` : "",
        recentHistory
          ? `\n# 主 Agent 近期操作\n以下是主 Agent 在派你之前做过的关键操作，供你参考（不要重复做已经完成的工作）：\n${recentHistory}`
          : "",
      ]
        .filter(Boolean)
        .join("\n"),
      model,
      tools,
      messages: [],
    },
    /**
     * 子智能体也要压上下文：它读几个大文件就可能顶到 8k 窗口，
     * 而"顶到之后开始胡言乱语"在子智能体里更难被发现（用户只看到 task 的结论）。
     * 记账放在这个局部对象上：子智能体跑完即散，不需要跨回合保留。
     */
    transformContext: makeContextTransform(
      { workspace: opts.workspace, summary: null, compactedDropped: 0 },
      opts.conversationId,
      { model, models, streamFn },
    ),
    beforeToolCall: async (context, signal) => {
      // 本轮快照必须先落定，子 Agent 才允许动工作区。
      await waitTurnSnapshotGate(opts.conversationId);
      const toolName = context.toolCall.name;
      const args = (context.args ?? {}) as Record<string, unknown>;
      // WIRING-4: doom-loop — 子智能体同样受模式识别 + 预算硬顶 + 分级纠正保护
      try {
        if (doomLoopMode() !== "off") {
          const doomSignal = subagentDoomLoop.check();
          if (doomSignal) {
            const isCorrection =
              ((doomSignal.type === "repeated_no_progress" &&
                (doomSignal.stage === "warn" || doomSignal.stage === "block")) ||
                doomSignal.type === "repeated_spilled");
            const terminate = doomSignal.action === "stop";
            logEvent({
              level: isCorrection ? "warn" : "error",
              source: "agent",
              event: isCorrection ? "agent.doom_loop.correction" : "agent.doom_loop.interrupt",
              message: doomSignal.reason,
              detail: {
                conversationId: opts.conversationId,
                subagent: true,
                stage: doomSignal.stage ?? null,
                streak: doomSignal.streak ?? null,
                ...(doomSignal.signature ? { signature: doomSignal.signature } : {}),
              },
            });
            if (!isCorrection) {
              subagentDoomLoop.markInterrupted(doomSignal.reason, doomSignal.signature);
            }
            return {
              block: true,
              reason: doomLoopBreakPrompt(doomSignal),
              terminate,
            };
          }
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.doom_loop.hook_error",
          message: `subagent doom-loop hook failed: ${e}`,
          detail: { conversationId: opts.conversationId },
        });
      }
      // 外置策略引擎：子智能体同样受策略约束。
      // fail-open：evaluatePolicy 内部 getSetting 可能因 DB 锁定抛异常，不卡子智能体回合。
      let policyDecision: ReturnType<typeof evaluatePolicy>;
      try {
        policyDecision = evaluatePolicy({
          tool: toolName,
          params: args,
          conversationId: opts.conversationId,
        });
      } catch (e) {
        logEvent({
          level: "warn",
          source: "agent",
          event: "policy.evaluate_error",
          message: `策略引擎评估异常，fail-open：${e instanceof Error ? e.message : String(e)}`,
        });
        policyDecision = { action: "allow", ruleId: null, message: null, matchedRule: null };
      }
      if (policyDecision.action === "deny") {
        return {
          block: true,
          reason: policyDecision.message ?? `策略引擎拦截：规则 ${policyDecision.ruleId}`,
        };
      }
      if (policyDecision.action === "modify" && policyDecision.modifiedParams) {
        if (args === context.args) {
          for (const k of Object.keys(args)) delete args[k];
          Object.assign(args, policyDecision.modifiedParams);
        } else {
          context.args = { ...policyDecision.modifiedParams };
        }
        logEvent({
          level: "info",
          source: "agent",
          event: "policy.modify",
          message: `策略引擎：规则 ${policyDecision.ruleId} 修改了子智能体 ${toolName} 的参数`,
          detail: { ruleId: policyDecision.ruleId, tool: toolName },
        });
      }
      const denial = await authorizeToolCall({
        conversationId: opts.conversationId,
        messageId: opts.parentMessageId,
        toolName,
        args,
        workspace: opts.workspace,
        argsPreview: describeArgs(args),
        forceAsk: policyDecision.action === "ask",
        signal,
        // 子智能体跟随父回合的无人值守标志：无人值守全部自动允许；前台走
        // 默认等待超时（600s/900s，超时按拒绝收尾让回合继续输出）。
        unattended: sessions.get(opts.conversationId)?.headless === true,
      });
      if (denial) return { block: true, reason: denial };
      return undefined;
    },
    // 子智能体读的几个大文件同样可能超限：转存 + 截断，主 Agent 拿到的结论里
    // 也能看到"原文在哪"（子会话的过程不入主上下文，但工具结果本身要能读回）。
    afterToolCall: async (ctx, _sig) => {
      // WIRING-4: doom-loop —— 记录调用结果用于模式识别
      try {
        if (doomLoopMode() !== "off") {
          subagentDoomLoop.recordCall(
            ctx.toolCall.name,
            (ctx.args as Record<string, unknown>) ?? {},
            ctx.isError,
            opts.workspace,
            fingerprintToolResult(ctx.result),
            isSpilledResult(ctx.result),
          );
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.doom_loop.record_error",
          message: `subagent doom-loop recordCall failed: ${e}`,
          detail: { conversationId: opts.conversationId },
        });
      }
      // WIRING-3: verify-gate — 追踪 verify 工具调用
      try {
        if (verifyGateMode() !== "off" && ctx.toolCall.name === "verify") {
          // verify 的 lint/test 失败是 textResult（不是 isError），失败信号在 details 里。
          const failed =
            ctx.isError === true ||
            (ctx.result as { details?: { verificationFailed?: boolean } } | undefined)?.details
              ?.verificationFailed === true;
          subagentVerifyGate.markVerifyCalled(!failed);
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.verify_gate.record_error",
          message: `subagent verify-gate record failed: ${e}`,
          detail: { conversationId: opts.conversationId },
        });
      }
      // KI 执行期关口（点2）：默认 off；非 off 时对纯数值产物做保守观测，只记录不阻断。
      try {
        if (kiGatesMode() !== "off") {
          const kiObs = observeToolCall({
            toolName: ctx.toolCall.name,
            artifact: extractNumericArtifact(ctx.result),
          });
          if (kiObs.suspicious) {
            logEvent({
              level: "info",
              source: "agent",
              event: "agent.ki.silent_error_suspect",
              message: `KI 判据发现可能的静默错误（子智能体工具 ${ctx.toolCall.name}）`,
              detail: {
                conversationId: opts.conversationId,
                tool: ctx.toolCall.name,
                symptoms: kiObs.report?.symptoms ?? [],
              },
            });
          }
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.ki.hook_error",
          message: `subagent KI gates hook failed: ${e}`,
          detail: { conversationId: opts.conversationId },
        });
      }
      return makeToolOutputHook(opts.conversationId)(ctx);
    },
    // WIRING-3: verify-gate — 拦截子智能体未验证就声称完成
    finishTurn: async (turn) => {
      try {
        const vgMode = verifyGateMode();
        if (vgMode === "off") return;
        const hasToolCalls = turn.message.content.some((c) => c.type === "toolCall");
        if (hasToolCalls) return;
        const turnText = turn.message.content
          .filter((c): c is { type: "text"; text: string } => c.type === "text")
          .map((c) => c.text)
          .join("");
        const signal = subagentVerifyGate.check(turnText, false);
        if (signal && vgMode === "on") {
          agent.steer({
            role: "user",
            content: [{ type: "text", text: verifyGatePrompt(signal) }],
            timestamp: Date.now(),
          });
          return { action: "continue" as const };
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.verify_gate.hook_error",
          message: `subagent verify-gate hook failed: ${e}`,
          detail: { conversationId: opts.conversationId },
        });
      }
    },
  });

  // 主线按「停止」→ 内核 abort 顺着 task 工具的 signal 传到这里，把子智能体
  // 一并中断。不接的话它会跑满自己的步数上限（最多 12 步真金白银的调用），
  // 主回合迟迟收不了尾 —— 停止的"秒级生效"就漏在这类长工具上。
  const abortSubagent = () => {
    try {
      agent.abort();
    } catch {
      // ignore
    }
  };
  opts.signal?.addEventListener("abort", abortSubagent, { once: true });
  // 已经中断过时 addEventListener 不会再触发，补一次（与 bash 工具同款兜底）。
  if (opts.signal?.aborted) abortSubagent();

  let text = "";
  let subagentSteps = 0;
  const maxSubagentSteps = Math.max(2, Number(getSetting("AGENT_SUBAGENT_MAX_STEPS")) || 12);
  const unsubscribe = agent.subscribe((event: AgentEvent) => {
    switch (event.type) {
      case "message_update": {
        const delta = deltaOf(event.assistantMessageEvent);
        if (delta?.kind === "content") text += delta.text;
        return;
      }
      case "turn_end": {
        subagentSteps += 1;
        // 子智能体的每一步同样是真金白银的调用，之前只数步数、usage 直接丢掉。
        const subUsage = (
          event.message as {
            usage?: { input?: number; output?: number; cacheRead?: number; cacheWrite?: number };
          }
        ).usage;
        recordTokenUsage({
          channel: "agent",
          model: model.name,
          usage: subUsage,
        });
        // WIRING-4: doom-loop token 预算——子智能体同样受 token 预算约束
        try {
          if (doomLoopMode() !== "off") {
            const measured =
              (subUsage?.input ?? 0) +
              (subUsage?.cacheRead ?? 0) +
              (subUsage?.cacheWrite ?? 0) +
              (subUsage?.output ?? 0);
            subagentDoomLoop.recordTokens(measured);
          }
        } catch (e) {
          logEvent({
            level: "error",
            source: "agent",
            event: "agent.doom_loop.record_tokens_error",
            message: `subagent doom-loop recordTokens failed: ${e}`,
            detail: { conversationId: opts.conversationId },
          });
        }
        return;
      }
      case "tool_execution_start": {
        recordEvent({
          conversationId: opts.conversationId,
          messageId: opts.parentMessageId,
          kind: "tool_start",
          toolName: event.toolName,
          args: event.args,
          output: describeArgs(event.args),
          subagentId,
          toolCallId: event.toolCallId,
        });
        return;
      }
      case "tool_execution_end": {
        recordEvent({
          conversationId: opts.conversationId,
          messageId: opts.parentMessageId,
          kind: "tool_end",
          toolName: event.toolName,
          output: resultText(event.result),
          isError: event.isError,
          subagentId,
          toolCallId: event.toolCallId,
        });
        return;
      }
      default:
        return;
    }
  });

  try {
    // 按轮数封顶，而不是"只跑一轮"：子智能体通常要先调研再写结论，
    // 一轮就掐断会让它永远交不出结论 —— 主线拿到的是「（无输出）」。
    // 空回合同样要提醒：子智能体的失败在主线上只表现为「（无输出）」，最难查。
    attachTurnRecovery(agent, {
      steps: () => subagentSteps,
      maxSteps: maxSubagentSteps,
      budget: retryAttempts(),
      onNudge: (attempt) =>
        recordEvent({
          conversationId: opts.conversationId,
          messageId: opts.parentMessageId,
          kind: "status",
          toolName: "task",
          subagentId,
          output: `子智能体空回合，已提醒它继续（第 ${attempt} 次）。`,
        }),
    });
    await agent.prompt(opts.prompt + reviewContext);
    recordEvent({
      conversationId: opts.conversationId,
      messageId: opts.parentMessageId,
      kind: "subagent_end",
      toolName: "task",
      subagentId,
      output: text.trim()
        ? `完成：${text.trim().slice(0, 400)}`
        : `已停止（达到子任务步数上限 ${maxSubagentSteps}，未给出结论）`,
      isError: !text.trim(),
    });
    return text.trim();
  } catch (e) {
    const message = e instanceof Error ? e.message : String(e);
    recordEvent({
      conversationId: opts.conversationId,
      messageId: opts.parentMessageId,
      kind: "subagent_end",
      toolName: "task",
      subagentId,
      output: `失败：${message}`,
      isError: true,
    });
    throw e;
  } finally {
    unsubscribe();
  }
}

/**
 * 把库里的历史消息连同**工具调用与结果**回填成衍智体的 transcript。
 *
 * 只回填正文的话，换模型 / 换工作区 / 重开会话后模型不记得自己做过什么，
 * 会把同一批文件再读一遍、同一条命令再跑一遍。工具调用的事实来源是 `agent_events`，
 * 配对与截断规则见 `agent-history.ts`（那边是纯函数，有单测）。
 *
 * `dropTrailingUser`：建会话的这一刻，库里最后那条用户消息**就是本轮即将作为 prompt
 * 发出去的那一条**（`runAgentTurn` 先落库、再建会话）。不摘掉的话，模型会在每个
 * "会话刚建立"的回合里看到同一段任务两遍 —— 首轮、换模型 / 换工作区之后的第一轮、
 * 重新生成都属于这一类；任务描述里还捎着时间提醒、召回的记忆、hook 上下文与附件路径，
 * 整段都会翻倍。一句话：**历史只该包含已经结束的回合，当前这一轮由 prompt 承载**。
 *
 * 这个缺陷是 `agent-resilience-smoke` 在检查"重发是接着发、不是重开一轮"时暴露的
 * （它数了请求里任务陈述出现的次数）—— 单测和单点场景都看不见。
 */
function historyAsAgentMessages(
  conversationId: number,
  opts: { dropTrailingUser?: boolean } = {},
): AgentMessage[] {
  const rows = getHistory(conversationId).filter((m) => m.content.trim().length > 0);
  // 占位的空助手消息（本轮正在跑的那条）已经被上面的过滤去掉了，
  // 所以这里要判断的是"末尾是不是本轮的提问"（见 agent-history.ts 的说明）。
  const history = opts.dropTrailingUser ? dropCurrentPrompt(rows) : rows;
  const events = listAgentEvents(conversationId);
  return buildHistoryMessages(history, events, {
    model: getChatModelLabel(),
    provider: "yanzhiti-desk",
    api: "openai-completions",
  }) as unknown as AgentMessage[];
}

/**
 * `checkpoint` 工具的落点：记下"探索从哪开始"。
 *
 * 记的是**消息条数**而不是内容：探索过程中消息只会往后追加，所以这个下标始终指向
 * "打点那一刻的最后一条"，收网时切到这里就等于把探索过程整段摘掉。
 */
function beginCheckpoint(session: Session, conversationId: number, goal: string): ToolOutcome {
  const trimmed = goal.trim();
  if (session.checkpoint) {
    return errorResult(
      `已经有一个打点还开着（目标：${session.checkpoint.goal}）。先用 rewind 收网，不要重复打点。`,
    );
  }
  if (!trimmed) {
    return errorResult("checkpoint 需要一个 goal：这次要查什么？");
  }
  session.checkpoint = {
    goal: trimmed,
    atMessageCount: session.agent.state.messages.length,
    atSnapshotId: session.turnSnapshotId,
    startedAt: Date.now(),
  };
  recordEvent({
    conversationId,
    messageId: currentMessageId(conversationId),
    kind: "status",
    toolName: "checkpoint",
    output: `探索打点：${trimmed}（打完点之后的中间过程会在 rewind 时被结论替换）。`,
  });
  return textResult(
    `已打点：${trimmed}。现在放开去查；查完**必须**调用 rewind，用一份自包含的结论` +
      "（结论 + 证据，含 文件:行号）把中间过程替换掉。",
  );
}

/** `rewind` 工具的落点：把结论写进会话，交给 `transformContext` 在下一次调用前生效。 */
async function finishRewind(
  session: Session,
  conversationId: number,
  input: { report: string; revertFiles: boolean },
): Promise<ToolOutcome> {
  const checkpoint = session.checkpoint;
  if (!checkpoint) {
    return errorResult("没有开着的打点，rewind 无事可做（只有先 checkpoint 过才需要收网）。");
  }
  const report = input.report.trim();
  if (!report) {
    return errorResult(
      "rewind 的 report 不能为空：它是收网后**唯一**留下来的东西，必须自包含（结论 + 证据 + 文件:行号）。",
    );
  }

  // InfiAgent 的错误传播警告落地（见 agent-handoff.ts）：收网结论是收网后唯一的
  // "权威状态"，写错会跨步传播。这里做确定性核验（fail-open：只提醒不阻断）——
  // 引用了不存在的路径 / 结论过短，都在收网的这一刻提醒模型，而不是等下游踩坑。
  let reportCaution = "";
  try {
    const caution = verifyRewindReport(report, workspaceForConversation(conversationId));
    if (caution) reportCaution = `\n\n⚠️ 收网核验提醒：\n${caution}`;
  } catch {
    // 核验失败不阻断收网（fail-open）。
  }

  session.rewind = { at: checkpoint.atMessageCount, report, cutTo: null };
  // 摘要记账覆盖的是收网前的下标，和收网后的上下文对不上 —— 作废，让它按新历史重新判断。
  session.summary = null;
  session.checkpoint = null;

  let fileNote = "工作区文件未改动";
  if (input.revertFiles) {
    if (!checkpoint.atSnapshotId) {
      fileNote = "没能还原文件（本轮没有可用快照——快照功能可能关着，或工作区不是 git 仓库）";
    } else {
      try {
        const reverted = await revertToSnapshot(checkpoint.atSnapshotId);
        fileNote = reverted.ok
          ? `已还原工作区到打点时的状态（还原 ${reverted.restored.length} 个、删除 ${reverted.removed.length} 个文件）`
          : `还原工作区失败：${reverted.error}`;
      } catch (error) {
        fileNote = `还原工作区失败：${error instanceof Error ? error.message : String(error)}`;
      }
    }
  }

  recordEvent({
    conversationId,
    messageId: currentMessageId(conversationId),
    kind: "status",
    toolName: "rewind",
    output: `探索收网：${checkpoint.goal} —— 打点后的中间过程已由 ${report.length} 字结论替代；${fileNote}。`,
  });
  return textResult(
    `已收网。打点之后的查询与工具输出将在下一次模型调用前被你的结论替换掉；${fileNote}。` +
      "接下来直接用这份结论继续干活（结论里没写的东西，需要时重新查）。" +
      reportCaution,
  );
}

/**
 * `goal` 工具的落点：目标操作落库 + 写轨迹。
 *
 * 目标是**跨回合**的东西（Goal 模式会自动续跑），所以这一层只管落库与回报，
 * 不在这里做"要不要继续"的判断 —— 那个在回合收尾处统一决定（见 `maybeContinueGoal`）。
 */
function handleGoalOp(
  conversationId: number,
  input: { op: string; objective?: string; acceptance?: string; outcome?: string },
): ToolOutcome {
  const op = input.op?.trim();
  const record = (output: string) => {
    recordEvent({
      conversationId,
      messageId: currentMessageId(conversationId),
      kind: "status",
      toolName: "goal",
      output,
    });
  };
  if (op === "create") {
    const objective = input.objective?.trim();
    if (!objective) return errorResult("create 需要 objective：这次要达成什么？");
    const goal = createGoal(conversationId, { objective, acceptance: input.acceptance ?? null });
    record(
      `目标已立项：${goal.objective}${goal.acceptance ? `（验收标准：${goal.acceptance}）` : ""}`,
    );
    return textResult(
      [
        `目标已记录：${goal.objective}`,
        goal.acceptance
          ? `验收标准：${goal.acceptance}`
          : "**验收标准还是空的** —— 现在就用 ask_user 与用户对齐「怎么算完成」，再用 goal 的 create 把它补上。",
        "",
        "接下来自主推进；每轮都会自动继续，直到达成（调用 complete 并给出证据）或撞上预算。",
      ].join("\n"),
    );
  }
  if (op === "get") {
    const goal = getGoal(conversationId);
    if (!goal)
      return textResult("当前没有目标。要立一个就用 goal 的 create（先与用户对齐验收标准）。");
    return textResult(
      [
        describeGoal(goal),
        goal.acceptance ? `验收标准：${goal.acceptance}` : "验收标准：（未设定）",
      ].join("\n"),
    );
  }
  if (op === "complete") {
    const outcome = input.outcome?.trim();
    if (!outcome)
      return errorResult(
        "complete 需要 outcome：把证据写清楚（改了什么文件 / 跑了什么命令 / 看到什么输出）。",
      );
    const goal = setGoalStatus(conversationId, "complete", outcome);
    if (!goal) return errorResult("当前没有目标，没什么可完成的。");
    record(`目标完成：${goal.objective} —— ${outcome.slice(0, 200)}`);
    return textResult("目标已标记完成。收起本节；如果用户还有后续需求，等他发话。");
  }
  if (op === "abandon") {
    const outcome = input.outcome?.trim();
    if (!outcome)
      return errorResult(
        "abandon 需要 outcome：说明卡在哪里（缺什么权限 / 缺什么信息 / 哪一步做不到）。",
      );
    const goal = setGoalStatus(conversationId, "dropped", outcome);
    if (!goal) return errorResult("当前没有目标，没什么可放弃的。");
    record(`目标放弃：${goal.objective} —— ${outcome.slice(0, 200)}`);
    return textResult("已标记放弃。把卡住的原因如实告诉用户，不要假装完成。");
  }
  return errorResult(
    `goal 不认识的操作：${op || "(空)"}。可用：create / get / complete / abandon。`,
  );
}

/** `write_plan` 工具的落点：方案落盘（数据目录）+ 登记产出物 + 轨迹。 */
function handleWritePlan(
  conversationId: number,
  workspace: string,
  messageId: number | null,
  content: string,
): ToolOutcome {
  const plan = savePlan(conversationId, { content, messageId, workspace });
  recordEvent({
    conversationId,
    messageId,
    kind: "status",
    toolName: "write_plan",
    output: `方案已写入：${plan.filePath}（${plan.content.length} 字，等用户批准）`,
  });
  return textResult(
    [
      `方案已保存（${plan.content.length} 字），用户可以在右侧「产出物」里看到，也可以点「批准并执行」让你动手。`,
      "",
      "现在**停下来**：在回复里用三五句话说明这份方案的关键取舍，不要再开始做别的。",
      "用户会批准、或者让你改；在得到批准之前不要改工作区里的任何东西。",
    ].join("\n"),
  );
}

/** `createStreamFn()` 的返回值：摘要调用要复用同一套 provider / model。 */
type ModelBundle = ReturnType<typeof createStreamFn>;

/** 摘要在实际上下文里的那条消息（已有摘要时每轮都要放回去）。
 *  `anchor`：压缩守卫已补回指令的锚定区（keyInstructionAnchor），拼在摘要正文之后
 *  一起受保护 —— 没有它，摘要路径每轮都会把同一批原始指令"弄丢"一次。 */
function summaryMessage(
  summary: { text: string; coveredCount: number },
  anchor = "",
): {
  role: "user";
  content: { type: "text"; text: string }[];
  timestamp: number;
} {
  const text = summaryMessageText(summary.text, summary.coveredCount, "auto");
  return {
    role: "user",
    content: [{ type: "text", text: anchor ? `${text}\n\n${anchor}` : text }],
    timestamp: Date.now(),
  };
}

/**
 * 请求前的上下文整理：三步，成本从低到高，后一步兜住前一步的失败。
 *
 * 1. **去重**（零模型调用）：同一份文件更早的读取结果换成占位；
 * 2. **摘要**（一次模型调用，`AGENT_COMPACT_MODE=summary` 默认开）：顶到预算时把旧历史
 *    压成一段结构化摘要。失败 / 超时 / 模型返回空 —— 都只是记一条轨迹然后往下走；
 * 3. **裁剪**（零模型调用，永不失败）：还是超预算就按确定性裁剪砍掉中间。
 *
 * `AGENT_COMPACT_MODE=summary-strict`（纯摘要化实验）改动两处：第 2 步失败不走
 * 「退回裁剪 + 熔断」，改走保障链（缩减输入重试 → 机械摘要器，产物仍必须是摘要，
 * 见 agent-mechanical-summary.ts）；第 3 步跳过（预算超了也保留原文 —— 这正是
 * strict 的实验语义）。窗口硬约束在任何模式下都由第 6 步收口保证。
 *
 * 摘要的记账（正文 + 覆盖到第几条）挂在会话上：不记的话每轮都要重摘一遍，
 * 那比不压缩还慢。换模型 / 换工作区会重建会话，记账跟着作废。
 */
/**
 * 压缩记账挂在哪里（会话 / 子智能体的临时对象都满足这个形状）。
 * 只声明真正用到的字段，避免把整个 Session 拖进这个纯逻辑里。
 */
export type CompactionHost = {
  workspace: string;
  summary: { text: string; coveredCount: number; tokensBefore: number } | null;
  compactedDropped: number;
  /**
   * 本会话已成功执行的压缩次数（含手动压缩，见 agent-compaction-timing.ts）。
   * 动态成本门的递增余量按它算：压得越多，下一次的门限越高。
   */
  compactCount?: number;
  /**
   * 摘要压缩熔断计数（连续失败次数，见 agent-summary-circuit.ts）。
   * ≥ 3 次熔断打开：本会话暂停摘要尝试、只走确定性裁剪，成功一次即复位。
   */
  summaryFailCount?: number;
  /**
   * 第十二批 F2：摘要为空兜底时要注入压缩后上下文的系统消息（路径 + 工具结果条数）。
   * 由摘要失败分支落盘后写入，在 guarded 装配完成后注入；摘要正常时不设置。
   */
  compactionFallbackNotice?: string;
  /** 探索打点 / 收网的状态（子智能体不参与，传 null）。 */
  checkpoint?: {
    goal: string;
    atMessageCount: number;
    atSnapshotId: string | null;
    startedAt: number;
  } | null;
  rewind?: RewindState | null;
  /**
   * 失败账本（自愈用，见 agent-self-heal.ts）。
   * **可选**：压缩流水线的单测只喂一个最小 host，没有账本就整步跳过 —— 自愈是
   * 附加能力，不能因为没有账本就让压缩本身失败。
   */
  ledger?: ErrorLedger;
  /**
   * BM25 预筛的低相关工具结果 index（由 transformContext 外层在 compaction 前算好传入）。
   * 分数为 0 = 查询词项完全未命中，是保守的"不相关"信号。compaction 在预算紧张时优先裁这些。
   */
  bm25LowRelevance?: Set<number>;
  /**
   * 压缩守卫已补回过的关键指令（见 agent-compaction-guard.ts）。
   * 摘要路径会把任务陈述整段改写掉，守卫每轮都会重新发现同一条"丢失"：
   * 补回必须每轮做（不在上下文里模型就真看不见），但**报警与反馈闭环只记首次**。
   * 已补回的指令并进摘要消息的锚定区（summaryMessage + keyInstructionAnchor），
   * 守卫比对时自然命中、不再重复报警 —— 没有这个台账，长会话里每轮请求都会
   * 刷一条 guard_recovered（2026-11-19 用户日志：12 分钟 10 条，全是同一对）。
   */
  recoveredInstructions?: KeyInstruction[];
  /**
   * 跨轮累积的工作区事实快照（见 agent-working-state 常驻总结）。每轮裁剪从被裁段
   * 提取新事实并累积到这里，供受保护段的结构化任务总结渲染 —— 历史可以丢，事实
   * 沉淀不丢。会话级、有字符上限，换会话重建。
   */
  stickySnapshot?: string;
  /**
   * 循环告警账本（DoomLoopTracker.loopLedgerText）：每轮压缩前从会话 doomLoop 刷新，
   * 由受保护段的确定性任务总结渲染，跨压缩存活。子会话短命、不跨回合保留，可不填。
   */
  loopLedger?: string | null;
  /**
   * 系统提示 token 估算。主会话直接把 Session 当 host 传，Session 自带此字段；
   * 单测 / 子智能体最小 host 可不填（默认 0）。
   */
  systemPromptTokens?: number;
  /**
   * 本轮工具定义的 token 估算（与 system 一起构成「压缩砍不掉的固定开销」）。
   * 必须算进 fitContextToWindow 的「能否放下」判定 —— 否则按 messages-only
   * 估算会误判放得下、服务端却超窗。默认 0：最小 host 不带，保持原语义。
   */
  toolTokens?: number;
  /**
   * 本地压缩后仍超窗（fits=false）时的确定性工具兜底裁剪钩子。
   * 由 session 层注入：传全量工具快照 + 本轮已用工具名，返回裁剪结果由调用方写回。
   * 以前这一步只在服务端 400 重试分支做，本地估算判定放不下时傻等服务端拒绝，
   * 实测 136 次 overflow 中 0 次生效；前移到 fits=false 就地触发。
   * 可选：最小 host（单测 / 子智能体）不带则跳过，保持原语义。
   */
  overflowToolTrim?: {
    tools: { name: string }[];
    usedToolNames: Set<string>;
    apply: (kept: { name: string }[]) => void;
  };
};

/**
 * 导出仅供单测：这个函数的**全部内容就是几步的顺序**（收网 → 去重 → 摘要 → 裁剪），
 * 而顺序错了在界面上看不出来 —— 收网之后不再压缩、或收网把新内容吞掉，都只会在长会话里
 * 慢慢表现为"越来越卡"或"模型忘了刚做的事"。所以顺序本身要被钉住。
 */
export function makeContextTransform(
  host: CompactionHost,
  conversationId: number,
  bundle: ModelBundle,
): (messages: AgentMessage[], signal?: AbortSignal) => Promise<AgentMessage[]> {
  return async (messages, signal) => {
    const contextWindow = contextWindowTokens();
    // 弱模型（≤30B / 路由不可用）更依赖「最近一条用户指令」。压缩后重贴任务锚点，
    // 平时也重贴（见下方任务再锚定），否则它很容易被工具结果 / 系统说明带跑。
    const weakModel = detectModelTier() === "weak";
    // 活跃上下文预算：窗口的 60%，但小窗口会被收紧到 ~16K（见
    // agent-context.ts 的 effectiveActiveBudget）—— 标称 32K/64K 的本地小模型
    // 有效注意力远小于窗口，撑满再压只会「没触发压缩也失忆」。
    // 其余部分留给系统提示 / 工具定义 / 模型输出。
    const overflow = contextOverflowCountOf(conversationId);
    const estimatedNow = estimateMessagesTokens(messages as never);
    const measured = getPromptTokens(conversationId);
    // scale = 实测 / 估算，补偿 estimateTokens 对源码/符号密集文本的系统性低估
    // （英文按 1 token/4 字符估，Qwen tokenizer 对代码实际可达 ~1 token/2 字符 → 差近一倍）。
    // 旧门槛要求 measured > active budget（≈窗口 60%）才校准，于是实测 2 万、估算 1 万时
    // 因没越过 active budget 被忽略，压缩仍按低估的估算算预算 → 压完照样超窗。
    // 现在只要有可信实测且实测 > 估算就校准，封顶 8 倍防切模型/缓存切换的异常值。
    // 冷启动（measured=0）不再盲放为 1，改用保守先验（默认 2.5，AGENT_SCALE_PRIOR 可配），
    // 因为本地估算系统性低估 2.4 倍以上，scale=1 会让 fitWindow 虚胖到接近整窗 → 首轮超窗。
    const priorRaw = Number(getSetting("AGENT_SCALE_PRIOR"));
    const scalePrior = Number.isFinite(priorRaw) && priorRaw > 1 ? priorRaw : DEFAULT_SCALE_PRIOR;
    // 实测 prompt_tokens 含 system + 工具定义，必须和完整估算（消息 + 固定开销）比，
    // 否则工具多时 measured/estimated 被高估到 8 倍，fitWindow 从 24k 塌到 3k。
    const scale = resolveBudgetScaleFromPrompt(
      measured,
      estimatedNow,
      host.systemPromptTokens ?? 0,
      host.toolTokens ?? 0,
      scalePrior,
    );
    const compactionStrategy = predictCompactionStrategy(
      overflow,
      estimatedNow,
      contextWindow,
      messages.length,
      scale,
      host.summary != null,
      messages.filter((m) => m.role === "toolResult").length / Math.max(1, messages.length),
      estimatedNow / Math.max(1, effectiveActiveBudget(contextWindow)),
    );
    const baseBudget = effectiveActiveBudget(
      contextWindow,
      overflow > 0 ? compactionStrategy.budgetRatio : 0.6,
    );
    const pressure = overflow > 0 ? compactionStrategy.pressureDecay ** overflow : 1;
    const budget = Math.max(256, Math.floor((baseBudget / scale) * pressure));
    // 硬收口窗口必须给模型输出留空间：pi-ai 的 clamp = 窗口 − prompt − 4096，
    // prompt 顶满窗口时输出被钳到极小，thinking 模型把预算全烧进 reasoning → 正文 0
    // （空回合，见 agent.turn.empty）。保留 min(窗口/4, 8192) 给输出，且和 budget 同口径
    // 除以 scale —— 之前 fitWindow 不除 scale、判定偏松，压缩到 2 万仍被判"放得下"。
    const rawFitWindow = computeFitWindow(contextWindow, scale, pressure);
    // 固定开销（system 提示 + 工具定义）：每轮都发、压缩 messages 砍不掉。
    // 它们与 fitWindow 同口径 —— fitWindow 是「除以 scale 后的估算额度」，
    // 固定开销也必须除以 scale（实测 token → 估算 token）。scale 无实测时=1，
    // 此时固定开销按估算口径原值计入，依旧远大于 0，绝不再误判「放得下」。
    const fixedOverheadTokens = Math.floor(
      ((host.systemPromptTokens ?? 0) + (host.toolTokens ?? 0)) / scale,
    );
    // 溢出压力不能把 fitWindow 压到固定开销以下：messagesBudget = fitWindow - fixedOverheadTokens
    // 会变成 0，压缩再怎么删历史都放不进，形成「单条消息就超窗 → 400 → 压力加倍 → 更超窗」
    // 的死循环（实测 462：fixedOverhead 7428 > fitWindow 6144，连续 6 次超窗重试全废）。
    // 下限至少留 1024 tokens 给任务锚点 + 最近几条工具结果，且不超过无压力时的 fitWindow。
    const fitWindow = Math.min(
      computeFitWindow(contextWindow, scale, 1),
      Math.max(rawFitWindow, fixedOverheadTokens + 1024),
    );
    const keepRecent = Math.max(128, Math.floor(fitWindow * compactionStrategy.keepRecentRatio));

    const record = (toolName: string, output: string) => {
      recordEvent({
        conversationId,
        messageId: currentMessageId(conversationId),
        kind: "status",
        toolName,
        output,
      });
    };

    if (overflow > 0) {
      record(
        "compact",
        `超窗自愈：前一轮请求被服务端以超窗拒绝（连续 ${overflow} 次），压缩预算已收紧到 ${budget} tokens（正常线 ${baseBudget}）。`,
      );
    }

    // ── 0. 收网（`rewind`，零成本）──────────────────────────────────
    // 打点之后的探索过程整段换成模型自己写的那份结论。不做摘要，所以没有"摘要写歪"
    // 的漂移风险；只在模型真的调了 rewind 时才生效。
    //
    // 收网**不是流水线的终点**：它只是把历史换成「结论 + 收网之后的新内容」，之后照样要
    // 进去重 / 摘要 / 裁剪。以前这里直接 return，于是收网过的会话从下一次请求起永远走不到
    // 后面几步 —— 历史重新涨过窗口时（8k 窗口下几轮就够）没有任何兜底，而 finishRewind
    // 还刚刚把旧摘要作废了，等于"再也压不动"。
    let base: AgentMessage[] = messages;
    if (host.rewind) {
      if (!host.rewind.logged) {
        host.rewind.logged = true;
        record(
          "rewind",
          `探索收网：打点之后的中间过程已由结论替代（保留 ${host.rewind.at} 条 + 新内容）。`,
        );
      }
      base = applyRewind(base, host.rewind) as typeof messages;
    }

    // ── 1. 去重（零成本）─────────────────────────────────────────────
    // 8k 窗口下 Agent 常常把同一文件读三四遍，这些旧副本是窗口开销的大头，
    // 而它们的信息已经被后面那次完整读取覆盖了。
    const pruned = pruneSupersededReads(
      base as { role?: string; content?: unknown }[],
      (path) => `（已省略：${path} 在这次之前被读取的结果，后来又被完整读过，已由最新一次取代。）`,
    );
    let current = pruned.messages;
    if (pruned.pruned > 0) {
      record(
        "prune",
        `上下文去重：省略 ${pruned.pruned} 条被重复读取取代的工具结果（约省 ${pruned.tokensSaved} tokens）。`,
      );
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.compact.prune",
        message: `上下文去重：省略 ${pruned.pruned} 条重复读取，省 ${pruned.tokensSaved} tokens`,
        detail: { conversationId, pruned: pruned.pruned, tokensSaved: pruned.tokensSaved },
      });
    }

    // ── 1.5 语义相关性预筛（零成本，对齐 LSA "先廉价找相关再做昂贵注意力"）─────
    // 用词袋余弦相似度对历史消息打分（不调模型、不调 embedding API），低相关的
    // 消息在后续裁剪时优先被丢弃。这样有限的上下文预算花在与当前任务相关的信息上。
    // 预筛此刻只是打标记、还没丢任何东西，不进 UI 轨迹（每轮都发会把"过程"组刷成
    // 噪音）；只进 app.log，排查"它怎么忘了早期内容"时有据可查。真正因低相关被
    // 丢弃时才会在第 3 步裁剪后向用户显示一条（见 compactMessages 调用点）。
    const relevance = rankBySemanticRelevance(current as { role?: string; content?: unknown }[]);
    if (relevance.lowRelevanceIndices.size >= 3 && relevance.anchorIndex >= 0) {
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.compact.semantic_prescreen",
        message: `语义预筛：${relevance.lowRelevanceIndices.size} 条历史消息低相关（词袋余弦 < ${DEFAULT_RELEVANCE_THRESHOLD}），已标记为裁剪优先丢弃候选`,
        detail: {
          conversationId,
          lowRelevance: relevance.lowRelevanceIndices.size,
          threshold: DEFAULT_RELEVANCE_THRESHOLD,
          anchorIndex: relevance.anchorIndex,
        },
      });
    }
    // BM25 预筛低相关工具结果并入（由 transformContext 外层在 compaction 前算好）。
    // 分数为 0 = 查询词项完全未命中工具结果，compaction 在预算已用 80%+ 时优先裁这些。
    // 与语义预筛同一口径：打标记阶段只进 app.log 不进 UI（真正丢弃时才在裁剪后显示）。
    if (host.bm25LowRelevance && host.bm25LowRelevance.size > 0) {
      for (const idx of host.bm25LowRelevance) relevance.lowRelevanceIndices.add(idx);
      if (host.bm25LowRelevance.size >= 3) {
        logEvent({
          level: "info",
          source: "agent",
          event: "agent.compact.bm25_prescreen",
          message: `BM25 预筛：${host.bm25LowRelevance.size} 条工具结果与当前目标零相关（查询词项完全未命中），已标记为裁剪优先丢弃候选`,
          detail: {
            conversationId,
            zeroRelevance: host.bm25LowRelevance.size,
          },
        });
      }
    }

    // 会话上记着的摘要如果比当前消息还长，说明这批消息被换过了（重新生成 / 换模型），作废。
    if (host.summary && host.summary.coveredCount > current.length) host.summary = null;

    // ── 2. 摘要（一次模型调用）────────────────────────────────────────
    // summary-strict（纯摘要化实验）：压缩产物必须是摘要，不允许「已省略 N 条」
    // 占位 —— 摘要失败走保障链（缩减输入重试 → 机械摘要器，见
    // agent-mechanical-summary.ts），熔断停用，第 3 步兜底裁剪跳过；窗口硬约束仍由第 6 步收口。
    const compactMode = getSetting("AGENT_COMPACT_MODE");
    const summaryEnabled = compactMode !== "trim";
    // strict 模式下强制关闭 defer：strict 要求产物必为摘要，defer 放过压缩与之语义冲突；
    // 且 strict 已跳过兜底裁剪，无需 defer 再跳过。
    const strictMode = compactMode === "summary-strict";
    // 成本门 defer 时是否连步骤 3 兜底裁剪一起跳过（块外也要读，故提到这里声明）。
    let trimDeferred = false;
    if (summaryEnabled) {
      const effective = host.summary
        ? [summaryMessage(host.summary), ...current.slice(host.summary.coveredCount)]
        : current;
      const estimatedEffective = estimateMessagesTokens(effective as never);
      // 熔断（agent-summary-circuit.ts）：连续失败 ≥3 次后暂停摘要尝试，只走确定性裁剪。
      // 打开当天已记过事件，这里静默跳过，不刷屏。
      // 熔断半开：熔断开着时，每隔冷却窗口放行一次探针重试，让"成功即复位"真正成立，
      // 不再因为一次模型抖动就把整段会话永久锁死在裸裁剪（见 agent-summary-circuit.ts）。
      const summaryProbeAllowed =
        !summaryCircuitOpen(host) || summaryCircuitHalfOpenProbe(host);
      // 成本门 defer 时是否连兜底裁剪一起跳过（见步骤 3）：只有"确实有余量"才跳过，
      // 否则 defer 不发摘要、裁剪又被跳过 = 超预算历史直接发给模型 → 服务端超窗。
      if (estimatedEffective > budget && summaryProbeAllowed) {
        // 压缩成本门（P4）：压缩改写前缀 → prompt 缓存全失效，保留段要按全价重新
        // prefill 一次。省下的量不够付这笔一次性成本时，推迟这一轮再压。
        // 三种模式（AGENT_COMPACT_COST_GUARD）：
        // - "0"：关门（只要超预算就压 —— 最老的行为，紧急逃生口）；
        // - "1"：静态门（老规则：超预算量 < keepRecent 且未顶到窗口就推迟）；
        // - 其余/未设：**动态门（默认）** —— 门限随已压缩次数递增、按缓存价格比缩放、
        //   计划步边界减半（见 agent-compaction-timing.ts）。
        const overflowTokens = estimatedEffective - budget;
        const guardMode = getSetting("AGENT_COMPACT_COST_GUARD").trim();
        let deferredReason = "";
        if (guardMode !== "0") {
          if (guardMode === "1") {
            if (estimatedEffective < contextWindow && overflowTokens < keepRecent) {
              deferredReason = `推迟压缩：超预算 ${overflowTokens} tokens < 保留段约 ${keepRecent} tokens，re-prefill 代价超过省下的量，窗口尚有余量先放过这一轮。`;
            }
          } else {
            // 边界判定要查 todo/goal 状态：查不到（库没起 / 子智能体无清单）按
            // "非边界"处理，且门限判不出就**压**——推迟是优化，压缩才是安全方向。
            try {
              const atBoundary = isAtStepBoundary({
                todos: listTodos(conversationId),
                goal: getGoal(conversationId),
              });
              const margin = compactionMargin(keepRecent, host.compactCount ?? 0, { atBoundary });
              const gate = evaluateCompactionGate({
                estimatedEffective,
                contextWindow,
                overflowTokens,
                margin,
                serverOverflowCount: overflow,
              });
              if (gate.defer) {
                deferredReason =
                  gate.reason + (atBoundary ? "（当前处于计划步边界，门限已减半仍未达到。）" : "");
              }
            } catch {
              // 保守放行压缩
            }
          }
        }
        if (deferredReason) {
          record("compact", deferredReason);
          // 关键修复（2026-12-04）：defer 必须真的"放过这一轮"。旧代码只跳过摘要，
          // 步骤 3 的兜底裁剪照常执行 → 每轮都在裸裁剪、摘要从此再没机会跑，弱模型
          // 失忆重写 todo → doom-loop。只有窗口确实有余量（未顶 90% 且服务端没超窗
          // 拒绝过）才跳过裁剪；一旦逼近窗口就必须压，绝不让超预算历史发给模型。
          if (shouldSkipTrimOnDefer(true, overflow, estimatedEffective, contextWindow)) {
            trimDeferred = true;
          }
        } else {
          const covered = host.summary?.coveredCount ?? 0;
          const cut = findSummaryCut(
            current,
            keepRecent,
            (slice) => estimateMessagesTokens(slice as never),
            2,
          );
          if (cut !== null && cut > covered) {
            // A2 Rolling Drop 搭摘要的车：摘要本来就破坏缓存，同次请求里把 rolling drop
            // 顺手做了不额外增加失效次数。保留全部 assistant + 最近 N 条工具响应原文，
            // 更早的替换为占位 → 摘要输入更干净，省下的 token 直接减少 prefill 量。
            const rollingN = Number(getSetting("AGENT_ROLLING_DROP_N"));
            if (Number.isFinite(rollingN) && rollingN > 0) {
              const rolled = rollingDropToolResults(
                current,
                Math.floor(rollingN),
                (name) =>
                  `（已省略：此前的 ${name} 工具响应已由 rolling drop 丢弃，仅保留最近 ${Math.floor(rollingN)} 条工具响应。）`,
              );
              if (rolled.dropped > 0) {
                current = rolled.messages as typeof current;
                record(
                  "rolling-drop",
                  `工具响应滚动丢弃：保留最近 ${Math.floor(rollingN)} 条，更早的 ${rolled.dropped} 条已替换为占位（约省 ${rolled.tokensSaved} tokens）。`,
                );
                // skippedProtected = 保护窗内（最近用户指令之后）+ 白名单外（副作用工具）
                // 而被留下不丢的条数 —— 大于 0 说明保护机制在工作，也要进审计。
                logEvent({
                  level: "info",
                  source: "agent",
                  event: "agent.compact.rolling_drop",
                  message: `rolling drop：丢弃 ${rolled.dropped} 条旧工具响应（省 ${rolled.tokensSaved} tokens），保护窗/白名单拦下 ${rolled.skippedProtected} 条`,
                  detail: {
                    conversationId,
                    dropped: rolled.dropped,
                    skippedProtected: rolled.skippedProtected,
                    tokensSaved: rolled.tokensSaved,
                    keepN: Math.floor(rollingN),
                  },
                });
              }
            }
            // 摘要输入里带上"这段历史里提到的事"召回的记忆：压缩后上下文才不会断片
            // （摘要是模型写的，它没看过记忆库；不喂给它，记忆就只存在于压缩之前）。
            const query = lastUserText(current.slice(covered, cut)) ?? "";
            const recalled = query
              ? await memoryRecallSection(query, { scope: host.workspace }).catch((e) => {
                  logEvent({
                    level: "warn",
                    source: "memory",
                    event: "memory.recall.failed",
                    message: `记忆召回失败（压缩路径）：${e instanceof Error ? e.message : String(e)}`,
                  });
                  return null;
                })
              : null;
            // 压缩耗时埋点（M3 评估用）：覆盖模型摘要 + 保障链全程。
            const summaryStartedAt = performance.now();
            const outcome = await summarizeHistory({
              messages: current,
              from: covered,
              cut,
              models: bundle.models,
              model: bundle.model,
              previousSummary: host.summary?.text ?? null,
              recalled,
              // P2（治根）：流 signal 在两次模型调用之间往往已 aborted，直接复用会让摘要请求
              // 在 pi-ai setup 阶段就报 "The operation was aborted."（0 token / 1ms 假 reply）。
              // 已 aborted 就换成 undefined → 摘要用独立纯 timeout，请求才真正发得出去；
              // 未 aborted 时原样传，保留用户主动停止的取消能力。
              signal: summarySignalOrFresh(signal),
              // 最后一档救援：整段 + 分块都空时用极简三段提示再试一次，弱模型 / 关思考
              // 模型下宁可救回几句大白话，也别退化成裸裁剪（见 agent-summary.ts）。
              minimalFallback: true,
              // 思考型模型会把小上限整个烧在 reasoning 上（实测 2048 → reasoning=2047、
              // 正文 0 → 空摘要 → 每次压缩都退回粗暴裁剪）。glm-5.3-flash 摘要场景下
              // reasoning 偶尔超过 8192（输入 30k+ tokens 的历史），上限提到 16384。
              maxTokens: Math.min(
                16384,
                Math.max(512, Math.floor(contextWindow * compactionStrategy.summaryRatio)),
              ),
              // 第四批 H4/I1（根因 X1+G1）：reasoning 预留预算，默认 8192，可配置。
              // thinking 非 off 时 reasoning 从 maxTokens 扣；扩预算保证烧完还有正文空间。
              reasoningReserve: Number(getSetting("AGENT_SUMMARY_REASONING_RESERVE")),
            });
            if (outcome.ok) {
              // 熔断复位：失败计数清零；如果熔断之前是打开的，记一次复位事件。
              if (recordSummarySuccess(host)) {
                logEvent({
                  level: "info",
                  source: "agent",
                  event: "agent.compact.summary_circuit_reset",
                  message: "摘要压缩成功，熔断已复位（恢复摘要尝试）。",
                  detail: { conversationId },
                });
              }
              host.summary = {
                text: outcome.summary,
                coveredCount: outcome.coveredCount,
                tokensBefore: outcome.tokensBefore,
              };
              // 动态成本门的递增余量按它算：每次成功压缩都让下一次的门限更高（见
              // agent-compaction-timing.ts），把频繁的小压缩合并成少数次大压缩。
              host.compactCount = (host.compactCount ?? 0) + 1;
              record(
                "compact",
                `上下文摘要：前 ${outcome.coveredCount} 条历史（约 ${outcome.tokensBefore} tokens）已压缩成摘要` +
                  `${covered > 0 ? "（在已有摘要上续写）" : ""}。`,
              );
              // 结构化决策日志（对齐 agentkernel 的压缩审计）：app.log 里能直接看到
              // 每次压缩省了多少，出问题时不用再靠 UI 轨迹猜。
              logEvent({
                level: "info",
                source: "agent",
                event: "agent.compact.summary_ok",
                message: `摘要压缩完成：covered=${outcome.coveredCount} tokensBefore=${outcome.tokensBefore} summaryChars=${outcome.summary.length}`,
                detail: {
                  conversationId,
                  covered: outcome.coveredCount,
                  tokensBefore: outcome.tokensBefore,
                  compactCount: host.compactCount,
                  durationMs: Math.round(performance.now() - summaryStartedAt),
                },
              });
            } else if (strictMode) {
              // strict：不允许「已省略 N 条」占位 —— 走保障链，产物仍必须是摘要。
              // 熔断在 strict 下停用（其语义「失败 → 只走裁剪」不成立）：失败计数
              // **不进** summaryFailCount（否则 circuitOpen 会把摘要尝试整个跳过），
              // 改记 strict 专用事件，实验评估按事件序列归因。
              const fallback = await strictSummaryFallback({
                messages: current,
                covered,
                cut,
                models: bundle.models,
                model: bundle.model,
                previousSummary: host.summary?.text ?? null,
                recalled,
                signal,
                maxTokens: Math.min(
                  16384,
                  Math.max(512, Math.floor(contextWindow * compactionStrategy.summaryRatio)),
                ),
              });
              if (fallback) {
                host.summary = {
                  text: fallback.text,
                  coveredCount: cut,
                  tokensBefore: estimateMessagesTokens(current.slice(covered, cut) as never),
                };
                // 与摘要成功同一口径：compactCount 让动态成本门的门限递增。
                host.compactCount = (host.compactCount ?? 0) + 1;
                record(
                  "compact",
                  `纯摘要化保障链（${fallback.mode === "retry" ? "缩减输入重试" : "机械摘要"}）：` +
                    `前 ${cut} 条历史已摘要替代（模型摘要失败：${outcome.reason}）。`,
                );
                logEvent({
                  level: "warn",
                  source: "agent",
                  event: "agent.compact.strict_fallback",
                  message: `summary-strict 保障链生效（${fallback.mode}）：模型摘要失败（${outcome.reason}），产物仍为摘要`,
                  detail: {
                    conversationId,
                    mode: fallback.mode,
                    covered: cut,
                    reason: outcome.reason,
                    summaryChars: fallback.text.length,
                    durationMs: Math.round(performance.now() - summaryStartedAt),
                  },
                });
              } else {
                // 理论上不可达（区域非空时机械摘要器总能产出）。不伪造占位：
                // 放弃本次压缩、保留原上下文，窗口硬约束由第 6 步收口兜。
                logEvent({
                  level: "warn",
                  source: "agent",
                  event: "agent.compact.strict_exhausted",
                  message: `summary-strict 保障链无产物（区域 ${covered}→${cut} 条），放弃本次压缩`,
                  detail: { conversationId, reason: outcome.reason },
                });
              }
            } else {
              // 摘要是"锦上添花"：失败就退回确定性裁剪，这一轮必须照常发出去。
              // 熔断计数（agent-summary-circuit.ts）：连续 ≥3 次失败后暂停摘要尝试，
              // 不再把模型调用反复烧进同一个坑。
              // 2c-② 可观测性：这次失败是否是一次「半开探针」（熔断打开时仍尝试摘要）。
              // 必须在 recordSummaryFailure 之前判定——探针放行用的是调用摘要前的 failCount
              //（如 failCount=6 放行，失败后变 7；事后判定会漏标）。
              const wasProbe = summaryCircuitOpen(host) && summaryCircuitHalfOpenProbe(host);
              // P1：请求层失败（stop=error，如 signal aborted）不是「模型写不出摘要」，
              // 不计入空摘要熔断——否则一次外部 abort 会连带毒化后续所有压缩尝试。
              // 仍照常退回确定性裁剪并记 summary_failed（见下），本轮不阻断。
              const isRequestError = outcome.reason === "摘要请求失败（请求层错误）";
              const circuitState = isRequestError ? "open" : recordSummaryFailure(host);
              logEvent({
                level: "warn",
                source: "agent",
                event: "agent.compact.summary_failed",
                message: `摘要式压缩失败，退回确定性裁剪：${outcome.reason}（连续失败 ${host.summaryFailCount} 次）`,
                detail: {
                  conversationId,
                  failCount: host.summaryFailCount,
                  reason: outcome.reason,
                    // 2c-② 原始返回值截断：空摘要成因可直接取证。
                    rawSummary: outcome.rawSummary,
                    isProbe: wasProbe,
                    durationMs: Math.round(performance.now() - summaryStartedAt),
                },
              });
              // 2c-② 每次探针单独记一条结构化事件（成/败配对可追踪），不改熔断策略。
              if (wasProbe) {
                logEvent({
                  level: "warn",
                  source: "agent",
                  event: "agent.compact.summary_probe_failed",
                  message: `半开探针失败：failCount=${host.summaryFailCount}，原始返回=${JSON.stringify(outcome.rawSummary ?? "")}（截断存储）`,
                  detail: {
                    conversationId,
                    failCount: host.summaryFailCount,
                    rawSummary: outcome.rawSummary ?? "",
                    circuitStillOpen: summaryCircuitOpen(host),
                  },
                });
              }
              if (circuitState === "just_opened") {
                logEvent({
                  level: "warn",
                  source: "agent",
                  event: "agent.compact.summary_circuit_open",
                  message:
                    "摘要压缩连续失败达到阈值，熔断打开：后续轮次暂停摘要尝试，只走确定性裁剪（成功一次即复位）。",
                  detail: { conversationId, threshold: 3 },
                });
                record(
                  "compact",
                  "摘要连续失败已熔断：暂停摘要尝试，改用确定性裁剪（成功一次会自动恢复）。",
                );
              }
              record("compact", `摘要式压缩失败（${outcome.reason}），本轮改用确定性裁剪。`);

              // 第十二批 F2（依赖 S2）：摘要正文为空且请求内重试已耗尽时，不丢弃历史。
              // 摘要请求本身已重试 1 次（agent-summary.ts 的 for attempt<2，13107→19660），
              // 这里判"仍为空"（reason=模型返回了空摘要）——把本次被压缩的历史段完整落盘，
              // 并在压缩后的上下文注入系统消息注明路径与工具结果条数，记结构化日志。
              // 摘要正常（outcome.ok）不会走到这个 else，天然不走兜底。
              if (outcome.reason === "模型返回了空摘要") {
                const fallbackSeq = (host.compactCount ?? 0) + 1;
                const droppedMessages = current.slice(covered, cut) as {
                  role?: string;
                  content?: unknown;
                }[];
                const built = buildCompactionFallback({
                  conversationId,
                  seq: fallbackSeq,
                  messages: droppedMessages,
                });
                const absPath = writeCompactionFallback({ workspace: host.workspace, built });
                // 写盘成功才注入通报（写失败时 absPath=null，落盘失败不阻断压缩链路）。
                if (absPath) {
                  host.compactionFallbackNotice = built.notice;
                }
                logEvent(
                  buildCompactionFallbackLog({
                    conversationId,
                    filePath: built.filePath,
                    absPath,
                    toolResultCount: built.toolResultCount,
                    attempts: 2,
                    dropped: droppedMessages.length,
                  }),
                );
              }
            }
          }
        }
      }
    }
    // 守卫锚定区拼进摘要消息正文：已补回过的指令随保护头每轮在场（受保护区），
    // 守卫比对自然命中，不再每轮重复报警（见 CompactionHost.recoveredInstructions）。
    const guardAnchor = keyInstructionAnchor(host.recoveredInstructions);
    let withMemo: { role?: string; content?: unknown; timestamp?: number }[] =
      host.summary && summaryEnabled
        ? [summaryMessage(host.summary, guardAnchor), ...current.slice(host.summary.coveredCount)]
        : current;

    // ── 2.5 工作台账（结构化、压缩不丢）──────────────────────────────
    // 小模型压缩后最容易忘的不是「指令」（那是压缩守卫管的），而是**自己做到哪了**：
    // 目标、验收标准、清单里哪些打了勾。自由摘要会漂移，所以把 DB 里的权威状态
    // 每轮重新钉在任务陈述之后 —— 与任务陈述一起受保护，不参与摘要改写、不被
    // 裁剪 / 收口卸掉。详见 agent-working-state.ts。
    const activeGoal = (() => {
      const goal = getGoal(conversationId);
      return goal && !isTerminal(goal.status) ? goal : null;
    })();
    const todosForLedger = listTodos(conversationId);
    const workingState = renderWorkingState({
      objective: activeGoal?.objective ?? null,
      acceptance: activeGoal?.acceptance ?? null,
      todos: todosForLedger,
    });
    // 「经常总结、不暴力裁剪」的核心（对齐 Cat / AgentFold / ACON）：受保护段里除紧凑
    // 台账外，再钉一条五段式结构化任务总结（目标/验收/已完成/关键结论/文件/下一步）。
    // 权威状态每轮从 DB 实时读、快照跨轮累积在 host.stickySnapshot —— 都不靠模型摘要，
    // 摘要失败/熔断/从未成功时照样在场，模型每轮都看得到"做到哪了、关键结论是什么"，
    // 不再因看不到而失忆重写 todo → doom-loop。零模型调用、永不失败、不漂移。
    const stickySummary = renderDeterministicTaskSummary({
      objective: activeGoal?.objective ?? null,
      acceptance: activeGoal?.acceptance ?? null,
      todos: todosForLedger,
      workspaceSnapshot: host.stickySnapshot ?? "",
      loopLedger: host.loopLedger ?? null,
      droppedCount: host.compactedDropped ?? 0,
      hasModelSummary: !!host.summary,
      maxChars: 800,
    });
    // 空台账门控：workingState 与 stickySummary 都可能为空串（无 goal/todo/结论时），
    // 用 filter 去掉空段，避免拼出尾部空行；两者都空则 ledgerText 为空，下方不注入。
    // P2 IMPL-4（D6=(a)）：结构化摘要经供给策略函数——熔断打开时仍由常驻台账供给（不调模型），
    // 空串回退仅裁剪（约束⑥）。行为与直用 stickySummary 等价，injectText 只进 prompt、不进判据（约束⑤）。
    const summarySupply = supplyCircuitSummary({
      structuredSummary: stickySummary,
      circuitOpen: summaryCircuitOpen(host),
    });
    const ledgerText = [workingState, summarySupply.injectText].filter(Boolean).join("\n\n");
    // 有台账时把它插到 messages[0]（任务陈述）之后，两者一起受保护。
    const assembly: { role?: string; content?: unknown; timestamp?: number }[] =
      ledgerText && withMemo.length > 0
        ? [
            withMemo[0]!,
            {
              role: "user",
              content: [{ type: "text", text: ledgerText }],
              timestamp: Date.now(),
            },
            ...withMemo.slice(1),
          ]
        : withMemo;
    const protectedCount = assembly === withMemo ? 1 : 2;

    // ── 3. 兜底裁剪（永不失败）───────────────────────────────────────
    // 占位闭包提出来共用：第 6 步收口再卸货时，要用同一个文案更正"已省略 N 条"。
    // 快照缓存：compactMessages 会带着被裁消息段调用本闭包（快照在那时提取一次）；
    // 第 6 步 fitContextToWindow 只带条数重建占位，复用已提取的快照，不丢事实。
    let snapshotCache: string | null = null;
    const makePlaceholder = (
      dropped: number,
      droppedMessages?: { role?: string; content?: unknown }[],
    ) => {
      if (droppedMessages && droppedMessages.length > 0) {
        snapshotCache = extractWorkspaceSnapshot(droppedMessages);
        // 跨轮累积工作区事实到 host：受保护段的结构化总结每轮都从这里取最新快照。
        // 只追加确实新增的行、按字符封顶，避免快照自己撑爆窗口（受保护段常驻）。
        if (snapshotCache) {
          const merged = mergeStickySnapshot(host.stickySnapshot ?? "", snapshotCache);
          host.stickySnapshot = merged;
        }
      }
      // 对齐 JAZ 的交接思路：裁剪不是丢弃，历史仍可检索。
      // 占位消息明确告诉模型：省略的历史可以用 search_history 搜索找回。
      const handoff = handoffMessage(dropped, !!host.summary);
      // summary-strict：占位升级为机械摘要 —— 压缩产物必须是摘要，不允许裸占位。
      // 事实来源优先用本次被卸的消息段（机械摘要器，含任务陈述与结论），其次复用
      // 第 3 步裁剪时提取过的快照缓存。
      if (strictMode) {
        const mechanical =
          droppedMessages && droppedMessages.length > 0
            ? mechanicalSummary(droppedMessages)
            : null;
        const factsText = mechanical ?? snapshotCache;
        if (factsText) {
          return {
            role: "user",
            content: [
              {
                type: "text",
                text:
                  `（上下文自动压缩：为节省窗口，较早的 ${dropped} 条历史已压缩为下方事实摘要。` +
                  `${handoff ? ` ${handoff}` : ""}）\n\n${factsText}`,
              },
            ],
            timestamp: Date.now(),
          };
        }
        // 机械摘要器提不出事实（极端）：落到下方普通占位文案，信息量与现状一致。
      }
      const handoffText = handoff ? ` ${handoff}` : "需要细节时请重新读取文件或重新执行命令。";

      // 五段式结构化总结已放在受保护段常驻（步骤 2.5），这里不再重复渲染。
      // 占位只保留本段工作区快照作为补充（InfiAgent 状态快照：文件/命令/错误证据沉淀，
      // 模型不必重读文件、重跑命令）；全局权威状态看常驻台账。
      const snapshotText = snapshotCache ? ` ${snapshotCache}` : "";
      const baseText =
        `（上下文自动压缩：为节省窗口，已省略中间 ${dropped} 条历史消息，` +
        "只保留任务陈述与最近的进展。";
      return {
        role: "user",
        content: [
          {
            type: "text",
            text:
              baseText +
              snapshotText +
              handoffText +
              "这是系统压缩说明，不是用户提问，请忽略本条并继续执行最初的任务。）",
          },
        ],
        timestamp: Date.now(),
      };
    };
    // 压缩跳过判定（优先级）：
    // ① summary-strict：产物已全是摘要，预算超了也保留原文，跳过兜底裁剪（窗口硬约束由第 6 步收口）。
    // ② 成本门 defer 且窗口有余量：真正放过这一轮，连兜底裁剪一起跳过，让历史攒够后一次性摘要。
    //    顶到 90% 窗口 / 服务端已超窗时 trimDeferred=false，必走裁剪兜底，绝不放超窗历史。
    const trimmed: CompactionResult<(typeof assembly)[number]> = strictMode
      ? {
          messages: assembly as never[],
          dropped: 0,
          droppedLowRelevance: 0,
          droppedLowRelevanceIndices: [] as number[],
          tokensBefore: estimateMessagesTokens(assembly as never[]),
          tokensAfter: estimateMessagesTokens(assembly as never[]),
        }
      : trimDeferred
        ? {
            messages: assembly,
            dropped: 0,
            droppedLowRelevance: 0,
            droppedLowRelevanceIndices: [] as number[],
            tokensBefore: estimatedNow,
            tokensAfter: estimatedNow,
          }
      : compactMessages(
          assembly as never[],
          budget,
          makePlaceholder,
          protectedCount,
          relevance.lowRelevanceIndices,
          3, // M3：保留最近 3 条负面结论工具结果（Not found/失败/error），防止模型丢失"已试过"记忆
        );
    if (trimmed.dropped > 0) {
      host.compactedDropped += trimmed.dropped;
      record(
        "compact",
        `上下文压缩：省略 ${trimmed.dropped} 条历史消息（约 ${trimmed.tokensBefore} → ${trimmed.tokensAfter} tokens，` +
          `上下文预算 ${budget}）。`,
      );
      // 语义/BM25 预筛只在**真的丢掉消息**时才向用户显示：上面这条说"丢了多少"，
      // 这条解释"为什么丢这几条"。预筛只是打标记、没丢东西的轮次不刷屏。
      // 归因按原始下标交集算：BM25 的下标并入过 lowRelevanceIndices（同一坐标系），
      // 同时在两个集合里的按 BM25 计（BM25 是更强的判据）。
      if (trimmed.droppedLowRelevance > 0) {
        const bm25Set = host.bm25LowRelevance;
        const bm25Dropped = bm25Set
          ? trimmed.droppedLowRelevanceIndices.filter((idx) => bm25Set.has(idx)).length
          : 0;
        const semanticDropped = trimmed.droppedLowRelevance - bm25Dropped;
        const breakdown = [
          semanticDropped > 0
            ? `词袋余弦 < ${DEFAULT_RELEVANCE_THRESHOLD} 的 ${semanticDropped} 条`
            : "",
          bm25Dropped > 0 ? `BM25 判定零相关的 ${bm25Dropped} 条` : "",
        ]
          .filter(Boolean)
          .join(" + ");
        record(
          "semantic-prescreen",
          `预筛生效：丢弃的 ${trimmed.dropped} 条中有 ${trimmed.droppedLowRelevance} 条与当前任务相关性较低（${breakdown}），被优先丢弃。`,
        );
      }
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.compact.trim",
        message: `确定性裁剪：省略 ${trimmed.dropped} 条（${trimmed.tokensBefore} → ${trimmed.tokensAfter} tokens，预算 ${budget}）`,
        detail: {
          conversationId,
          dropped: trimmed.dropped,
          droppedLowRelevance: trimmed.droppedLowRelevance,
          tokensBefore: trimmed.tokensBefore,
          tokensAfter: trimmed.tokensAfter,
          budget,
        },
      });
    }
    // ── 4. 压缩守卫：压缩把关键指令吃掉了吗？──────────────────────────
    // 压缩是"丢信息换窗口"，而最不该丢的是**用户的原始任务与硬性约束**
    // （"只在 src/ 下改"、"别动数据库"）。丢了模型自己不会察觉，只会越跑越偏，
    // 用户端的观感就是"它又忘了"。这里比对压缩前后，缺什么就把什么原样补回去
    // —— 详见 agent-compaction-guard.ts。
    // 压缩守卫与失败自愈补回去的消息带 timestamp，所以这里比 withMemo 多一个可选字段。
    let guarded: { role?: string; content?: unknown; timestamp?: number }[] =
      trimmed.messages as typeof withMemo;
    const missing = findMissingInstructions(
      messages as { role?: string; content?: unknown }[],
      guarded,
    );
    const reminder = keyInstructionReminder(missing);
    // 首次丢失才报警 / 进反馈闭环：已补回过的（锚定区被裁剪路径吃掉时仍会出现在
    // missing 里）每轮重报只会把"压缩丢指令"的信号稀释成噪音。
    const newlyLost = newlyLostInstructions(missing, host.recoveredInstructions);
    if (newlyLost.length > 0) {
      host.recoveredInstructions = mergeRecoveredInstructions(host.recoveredInstructions, missing);
      record(
        "compact_guard",
        `压缩守卫：压缩后上下文里已经找不到 ${missing.length} 条原始指令（首次丢失 ${newlyLost.length} 条），已原样补回并锚定` +
          `（${newlyLost.map((item) => (item.kind === "task" ? "任务陈述" : "约束")).join("、")}）。`,
      );
      // 守卫补回 = 压缩确实丢了指令。这个信号要进 app.log（不只是 UI 轨迹）：
      // 丢得多了说明压缩策略/预算有问题，下次排查"它怎么又忘了"直接看这里。
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.compact.guard_recovered",
        message: `压缩守卫补回 ${newlyLost.length} 条丢失的原始指令（${newlyLost.map((item) => item.kind).join("、")}）`,
        detail: {
          conversationId,
          missing: missing.length,
          newlyLost: newlyLost.length,
          kinds: newlyLost.map((item) => item.kind),
        },
      });
      // 补回来只是止血，"压缩会丢指令"这件事本身要进反馈闭环 —— 丢得多了就说明
      // 压缩策略/预算有问题，自进化下一轮会把它当成待改进项（B1 通道）。
      // 只记首次丢失：同一批指令每轮重记会把反馈信号放大成每请求一条。
      recordCompactionLoss({
        lost: newlyLost.map((item) => item.text),
        conversationId,
      });
    }
    /** 守卫提醒要同步算进保护区与核心区（见下面收口参数）。 */
    let reminderCount = 0;
    if (reminder) {
      // 插在保护头之后、而不是追加到末尾：摘要路径里保护头是摘要消息，原始任务
      // 整段被换掉，补回的提醒若排在末尾会被收口当"附加提示"卸掉 —— 守卫恰好在
      // 它最该起作用的场景（小窗口 + 摘要）失效，模型真的看不到原始任务了。
      // 插进保护头之后它就属于核心区，收口只卸保留区里更老的历史。
      // 摘要路径下锚定区（guardAnchor）会覆盖已补回过的指令，这里只剩首次丢失；
      // 裁剪路径没有摘要消息可拼锚定区，提醒每轮照常注入（这是模型看见指令的唯一通道）。
      guarded = [
        ...guarded.slice(0, protectedCount),
        { role: "user", content: [{ type: "text", text: reminder }], timestamp: Date.now() },
        ...guarded.slice(protectedCount),
      ];
      reminderCount = 1;
    }

    // ── 5. 失败自愈：同类错误重复够了就给模型一条修正建议──────────────
    // 模型看到的是一条孤立报错，看不到"这一类错我已经犯过 N 次"，于是原样重试到
    // 步数烧光。这里把聚类后的根因与建议注入上下文；同一指纹只注入一次（详见
    // agent-self-heal.ts 的 ErrorLedger.adopt）。
    // 没有账本（压缩流水线的单测只喂最小 host）就整步跳过：自愈是附加能力。
    const healCandidates = host.ledger?.candidates() ?? [];
    const healText = healingHintText(healCandidates);
    if (healText) {
      for (const candidate of healCandidates) host.ledger?.adopt(candidate.fingerprint);
      guarded = [
        ...guarded,
        { role: "user", content: [{ type: "text", text: healText }], timestamp: Date.now() },
      ];
      record(
        "self_heal",
        `失败自愈：${healCandidates.map((item) => `${item.toolName}（${item.rootCause}）×${item.occurrences}`).join("；")} —— 已把修正建议放进上下文。`,
      );
      // 模块A：自愈触发 = 同类错误重复出现 → 触发 self_heal 反思（下次同类任务提前避坑）。
      try {
        const intentText = precedingUserMessage(conversationId, null);
        if (intentText) {
          triggerReflection({
            intentText,
            failureKind: "self_heal",
            failureDetail: healCandidates
              .map((item) => `${item.toolName}：${item.rootCause}（×${item.occurrences}）`)
              .join("；"),
            conversationId,
          });
        }
      } catch {
        /* no_raise：反思失败不影响自愈本身 */
      }
    }

    // ── 5.5 上下文交接指南（对齐 JAZ 的 `__history__` 可编程接口）────────
    // 压缩发生后，模型不知道被裁剪掉的信息仍然可检索。注入一段简短指南，
    // 教会模型用 search_history 工具找回被压缩掉的历史。
    // 只在会话经历过压缩后才注入，避免在会话刚开始时浪费窗口。
    if (shouldInjectHandoffGuide(host.compactedDropped)) {
      guarded = [
        ...guarded,
        {
          role: "user",
          content: [{ type: "text", text: HANDOFF_SYSTEM_SECTION }],
          timestamp: Date.now(),
        },
      ];
    }

    // 打点还开着就每轮提醒一次：模型很容易探索完就直接去干别的，把中间过程一直挂在窗口里。
    // 先追加、再收口——提醒本身也是可卸的追加物，放不下时优先卸它。
    if (host.checkpoint) {
      guarded = [
        ...guarded,
        {
          role: "user",
          content: [{ type: "text", text: checkpointReminderText(host.checkpoint.goal) }],
          timestamp: Date.now(),
        },
      ];
    }

    // 第十二批 F2：摘要为空兜底的系统消息——告诉模型被压缩历史已完整落盘、
    // 可用 read_file 分页读取，避免它以为探查过的目录/文件清单凭空消失。
    // 只在摘要失败分支落盘成功后设置 host.compactionFallbackNotice；摘要正常时无此消息。
    if (host.compactionFallbackNotice) {
      guarded = [
        ...guarded,
        {
          role: "system",
          content: [{ type: "text", text: host.compactionFallbackNotice }],
          timestamp: Date.now(),
        },
      ];
    }

    // ── 6. 硬约束收口：发给模型的东西必须放得进窗口 ────────────────────
    // min-4 保留、压缩守卫、交接指南、checkpoint 提醒全都不经过预算，装配结果可能
    // 直接顶出窗口（window=512 实测 671 > 512）——请求发出去只会被服务端以
    // context length exceeded 拒掉，**整轮失败**，用户看到的是一个错。
    // 开源实现的共识也是窗口优先：OpenCode 装不下就丢最老的消息（带警告）而不是
    // 让请求失败；Claude Code 在 prompt-too-long 重试时丢最老的完整消息组。
    // 所以按"最舍不得的反序"卸：流水线追加物 → 保留区里最老的历史；
    // 任务陈述、占位说明、最后一条（当前轮次 / 收网结论）永远保留。
    const fitted = fitContextToWindow(
      {
        messages: guarded,
        // 守卫提醒插在了保护头之后，占位下标与核心区长度都要跟着 +1。
        coreLength: trimmed.messages.length + reminderCount,
        placeholderIndex: trimmed.dropped > 0 ? protectedCount + reminderCount : -1,
        dropped: trimmed.dropped,
        // 任务陈述 + 工作台账（若有）+ 守卫补回的提醒，收口时都不能被卸掉。
        protectedHead: protectedCount + reminderCount,
      },
      fitWindow,
      makePlaceholder,
      fixedOverheadTokens,
    );
    if (fitted.droppedExtra > 0) {
      // 收口也卸了历史：后续轮次的交接指南判定要认这笔账。
      host.compactedDropped += fitted.droppedExtra;
      record(
        "compact",
        `上下文收口：压缩后仍超出窗口（${fitWindow} tokens），保留区再省略 ${fitted.droppedExtra} 条最老的历史。`,
      );
    }
    if (fitted.removedInjections > 0) {
      record("compact", `上下文收口：为放进窗口，卸掉了 ${fitted.removedInjections} 条附加提示。`);
    }
    if (fitted.truncated > 0) {
      const truncationDetail = {
        conversationId,
        truncated: fitted.truncated,
        fits: fitted.fits,
        windowTokens: fitWindow,
      };
      record(
        "compact",
        `上下文收口：对 ${fitted.truncated} 条超大工具结果就地截断（保留头尾、省略中段）以放进窗口。`,
      );
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.compact.tool_result_truncated",
        message: `超大工具结果就地截断 ${fitted.truncated} 条`,
        detail: truncationDetail,
      });
    }
    if (!fitted.fits) {
      // 只剩核心也放不下 = 单条消息就超窗。估算可能偏乐观，照样发（尽力），
      // 但必须留痕：真被服务端拒了，这条警告就是根因线索。
      // H3（第三批 / 修 F1 缺陷）：cause 纯增量字段，标成因、不参与 fits 判定。
      const overflowCause = classifyOverflowCause(estimatedNow, fitWindow);
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.compact.overflow",
        message: `收口后上下文仍超出窗口（${fitWindow} tokens）：${overflowCause === "single_message" ? "单条消息就超窗" : "历史累积超窗"}，已尽力裁剪`,
        // 可观测性：溢出时把预算公式各输入落盘，便于复核 136 次溢出为何未止。
        // 纯增量字段，不参与任何 fits / 裁剪判定。
        // scale 口径：fitWindow 是「除以 scale 后的估算额度」，system/tool/history
        // 这里记原始估算值（未除 scale），与 fixedOverheadTokens 的入参同口径。
        detail: {
          conversationId,
          cause: overflowCause,
          windowTokens: fitWindow,
          baseBudget,
          fitWindow,
          systemTokens: host.systemPromptTokens ?? 0,
          toolTokens: host.toolTokens ?? 0,
          historyTokens: estimatedNow,
          scale,
          measured,
          estimated: estimatedNow,
        },
      });

      // 工具定义裁剪前移：以前只在服务端 400 超窗重试分支裁（实测 136 次 overflow
      // 中 0 次生效，因为本地估算判定放不下时就该裁，却傻等服务端拒绝）。
      // 这里在本地 fits=false 时就地裁：system + 工具定义是压缩砍不掉的固定开销，
      // 工具 schema 是大头（路由 fail-open 时 63+ 个定义 ~13K token）。
      // 用确定性裁剪（核心 + 本轮已用），基于全量快照避免越裁越少；可逆。
      if (host.overflowToolTrim) {
        try {
          const { tools, usedToolNames, apply } = host.overflowToolTrim;
          const trimmed = trimToolsForOverflow(tools, usedToolNames);
          if (trimmed) {
            apply(trimmed);
            logEvent({
              level: "warn",
              source: "agent",
              event: "agent.compact.tools_trimmed_for_overflow",
              message: `本地压缩后仍超窗，前置裁剪工具定义 ${tools.length} → ${trimmed.length}`,
              detail: {
                conversationId,
                from: tools.length,
                to: trimmed.length,
                trigger: "local_estimate",
              },
            });
          }
        } catch (e) {
          logEvent({
            level: "warn",
            source: "agent",
            event: "agent.compact.tools_trim_failed",
            message: `本地超窗工具裁剪失败（不影响发送）：${e instanceof Error ? e.message : String(e)}`,
            detail: { conversationId, trigger: "local_estimate" },
          });
        }
      }
    }
    // 任务再锚定：压缩 / 收口发生后，把「最初的任务」用一条显式的系统说明贴到**末尾**。
    // 弱模型（实测 LFM3-2B）会把占位消息「（上下文自动压缩…只保留任务陈述…）」当成
    // 用户的新问题，回复“请问您具体需要什么帮助”并跑去翻工作区 —— 任务陈述虽然钉在
    // 开头，但离最新一条太远，压不过占位。把任务重新放到最近位置，模型才有东西接着做。
    const compactedThisTurn =
      trimmed.dropped > 0 ||
      fitted.droppedExtra > 0 ||
      fitted.truncated > 0 ||
      fitted.removedInjections > 0;
    // 弱模型只在实际干过活（有工具结果）时重贴：第一轮只有任务陈述，没必要重复。
    const hasToolResult = messages.some(
      (m) => (m as { role?: string }).role === "toolResult",
    );
    if (compactedThisTurn || host.compactedDropped > 0 || (weakModel && hasToolResult)) {
      const taskText = firstUserText(messages as { role?: string; content?: unknown }[]);
      if (taskText) {
        const messagesBudget = Math.max(0, fitWindow - fixedOverheadTokens);
        const buildAnchor = (text: string) => ({
          role: "user" as const,
          content: [
            {
              type: "text" as const,
              text:
                "（任务锚点 · 系统说明，不是用户提问：请直接继续完成下面最初的任务，" +
                `不要回复本条、也不要再询问需求。最初的任务：${text}）`,
            },
          ],
          timestamp: Date.now(),
        });
        const anchorFull = buildAnchor(taskText.slice(0, 240));
        const anchorShort = buildAnchor(taskText.slice(0, 80));
        const currentTokens = estimateMessagesTokens(fitted.messages as never[]);
        if (currentTokens + estimateMessagesTokens([anchorFull] as never[]) <= messagesBudget) {
          fitted.messages.push(anchorFull as never);
        } else if (
          currentTokens + estimateMessagesTokens([anchorShort] as never[]) <=
            messagesBudget ||
          weakModel
        ) {
          // 弱模型下冷启动 scale=2.5 会把 messagesBudget 压到 2.5k 而收口后历史仍超预算，
          // 导致锚点被预算门挡掉、模型反问「请重新描述最初的任务」（实测 453）。
          // 少 ~40 tokens 的代价远小于丢掉整轮任务，弱模型无条件贴短锚点。
          fitted.messages.push(anchorShort as never);
        }
      }
    }
    // 回合进行中的实时占用：装配完成后的消息估算 + 固定开销，按活跃预算算百分比。
    // 前端占用环在运行期间轮询 getAgentContextUsage，直接读这份值（DB 历史里还没有
    // 本轮工具结果，靠它算永远是 0%）。
    rememberLiveContextUsage(conversationId, {
      windowTokens: contextWindow,
      budgetTokens: baseBudget,
      usedTokens:
        estimateMessagesTokens(fitted.messages as never[]) +
        (host.systemPromptTokens ?? 0) +
        (host.toolTokens ?? 0),
      source: measured > 0 ? "usage" : "estimate",
    });
    return fitted.messages as typeof messages;
  };
}

/**
 * 从消息 content 里取出纯文本（合成最终答案用）。
 */
function messageContentText(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .map((block) => {
      const text = (block as { text?: unknown } | null)?.text;
      return typeof text === "string" ? text : "";
    })
    .filter(Boolean)
    .join("\n");
}

/**
 * 只读任务死循环时，由代码直接调用一次**无工具**的模型补全，把已有工具结果压成最终答案。
 *
 * 为什么必须代码兜底：2B 级模型的「停止检索、直接作答」纠正经常无效（实测重复 9+ 次
 * 仍继续调工具）。与其中断给交接卡，不如把已收集到的信息交给模型做一次纯文本作答，
 * 保证任务以答案收尾。
 */
async function synthesizeReadOnlyAnswer(
  session: Session,
  conversationId: number,
): Promise<string | null> {
  try {
    const msgs = session.agent.state.messages as { role?: string; content?: unknown }[];
    const task = (session.lastUserRequest || firstUserText(msgs) || "").trim();
    if (!task) return null;
    const pieces: string[] = [];
    // 优先用 afterToolCall 记下的原文（state.messages 在运行中是快照副本，可能还没有
    // 本轮工具结果；只靠它会拿到空 pieces → 兜底静默失败）。总字符数封顶，避免喂爆窗口。
    let budget = 8000;
    for (const entry of session.recentToolResults) {
      const text = entry.text.trim();
      if (!text || budget <= 0) continue;
      const slice = text.slice(0, budget);
      pieces.push(slice);
      budget -= slice.length;
      if (budget <= 0) break;
    }
    if (pieces.length === 0) {
      for (let i = msgs.length - 1; i >= 0 && pieces.length < 8; i -= 1) {
        const message = msgs[i]!;
        if (message.role !== "toolResult" && message.role !== "tool") continue;
        const text = messageContentText(message.content).trim();
        if (text) pieces.unshift(text.slice(0, 4000));
      }
    }
    if (pieces.length === 0) return null;
    const prompt =
      `任务：${task}\n\n以下是已经执行工具得到的信息（可能重复）：\n\n` +
      `${pieces.join("\n\n---\n\n")}\n\n` +
      "请直接用中文给出最终答案，简洁准确；不要要求调用工具，信息不足就说明缺什么。";
    const key = getSetting("VLLM_API_KEY");
    const keyless = !key || key === "EMPTY";
    const reply = await session.models.completeSimple(
      session.model,
      {
        systemPrompt: "你是严谨的中文助理，只根据给定信息作答，不编造。",
        messages: [
          { role: "user", content: [{ type: "text", text: prompt }], timestamp: Date.now() },
        ],
      },
      {
        maxTokens: 1024,
        maxRetries: 0,
        ...(keyless ? { headers: { authorization: "Bearer " } } : {}),
      },
    );
    const text = messageContentText(reply.content).trim();
    return text || null;
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.force_answer.synthesize_failed",
      message: `兜底合成最终答案失败（不影响主流程）：${e instanceof Error ? e.message : String(e)}`,
      detail: { conversationId },
    });
    return null;
  }
}

/**
 * 一段历史里**第一条**用户消息的正文（任务再锚定用：压缩后把它贴回最新位置）。
 * 跳过占位/摘要类注入（以「（」开头的系统说明不算任务陈述）。
 */
function firstUserText(
  messages: { role?: string; content?: unknown }[],
): string | null {
  for (const message of messages) {
    if (message.role !== "user") continue;
    const content = message.content;
    let text = "";
    if (typeof content === "string") text = content;
    else if (Array.isArray(content)) {
      text = content
        .map((block) => (block as { type?: string; text?: string })?.text ?? "")
        .filter(Boolean)
        .join("\n");
    }
    text = stripInjectedProfilePrefix(text).trim();
    if (!text || text.startsWith("（")) continue;
    return text;
  }
  return null;
}

/**
 * 一段历史里最后一条用户消息的正文（摘要召回用它的关键词）。 */ function lastUserText(
  messages: { role?: string; content?: unknown }[],
): string | null {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index]!;
    if (message.role !== "user") continue;
    const content = message.content;
    if (typeof content === "string") return content.slice(0, 500);
    if (Array.isArray(content)) {
      const text = content
        .map((block) => (block as { type?: string; text?: string })?.text ?? "")
        .filter(Boolean)
        .join("\n");
      if (text.trim()) return text.slice(0, 500);
    }
  }
  return null;
}

async function getOrCreateSession(
  conversationId: number,
  mode: AgentMode,
  workspace: string,
  headless = false,
  profileContext = "",
): Promise<Session> {
  /**
   * 会话缓存键（对齐 Codex 的"会话内可以换模型"）：
   * 除了模式 / 工作区 / 无人值守，**当前模型也算在内** —— Agent 实例是握着
   * `model` 与 `streamFn` 建的，不带上它，界面里 `/model` 换完模型后这一轮
   * 还会发给旧模型（用户看到的是"换了没反应"）。
   *
   * 重新建会话不会丢历史：`historyAsAgentMessages()` 会把库里的 user / assistant
   * 正文回填成 transcript，所以换模型 = 换引擎、上下文照旧。
   */
  const modelKey = currentModelKey();
  const existing = sessions.get(conversationId);
  if (
    existing &&
    existing.mode === mode &&
    existing.workspace === workspace &&
    existing.headless === headless &&
    existing.modelKey === modelKey
  ) {
    existing.lastUsedAt = Date.now();
    return existing;
  }
  if (existing) {
    recordEvent({
      conversationId,
      messageId: currentMessageId(conversationId),
      kind: "status",
      toolName: "model",
      output: `模型已切换：${existing.modelKey} → ${modelKey}（下一轮起生效，历史继续沿用）。`,
    });
    resetAgentSession(conversationId);
  }

  // conversationId 传入 streamFn：主会话的模型请求才走 Policy Facade
  // （浏览器操作决策器）；子智能体 / 摘要创建的 bundle 不带它，天然旁路。
  const { model, models, streamFn } = createStreamFn(conversationId);
  /**
   * 目标压缩器（2026-11-16 修复 A）：长目标超限第一次调一次模型压成摘要，
   * 结果由 GoalAnchorState 缓存复用。摘要调用复用本会话的 provider/model，
   * 失败（空摘要 / 服务不可用）由 GoalAnchorState 退回中段截断兜底，不阻断回合。
   * 摘要本身是一次"读完就丢"的旁路调用，用无 conversationId 的 bundle 走 Policy 旁路。
   */
  const compressGoal: GoalCompressor = async (goal, maxChars) => {
    const outcome = await summarizeHistory({
      messages: [{ role: "user", content: [{ type: "text", text: goal }] }],
      cut: 1,
      models,
      model,
      // 目标压缩与"会话历史摘要"的目的不同：历史摘要允许有损概括，目标摘要
      // 必须逐条保留约束/验收标准/步骤——丢约束正是本次缺陷的根因。五段格式
      // 保留，但用附加要求把"逐条保留"钉死（2026-11-16 复核补充）。
      instruction:
        "待压缩的内容是一条任务目标，不是对话历史。压缩时必须逐条保留其中的所有约束、验收标准和步骤要求，原文里的关键措辞（数字、路径、文件名、限制条件）原样保留，不要概括成空话；篇幅压到尽量短但一条约束都不能丢。",
      // 目标摘要要把长指令压到 maxChars 内，给足输出预算；思考型模型偶尔把预算
      // 烧在 reasoning 上，summarizeHistory 内部已有空摘要自愈（放大上限 + 分块重试）。
      maxTokens: Math.min(8192, Math.max(1024, maxChars * 4)),
    });
    return outcome.ok ? outcome.summary : null;
  };
  /**
   * session_start hook（对齐 Codex 的 SessionStart）：首次建立会话时跑一次，
   * 输出作为「会话启动上下文」进系统提示 —— 比如把当前分支 / 环境版本前置。
   * 失败或超时只记警告，不影响会话建立。
   */
  const startupHook = await runHooks("session_start", {
    conversationId,
    workspace,
    mode,
    model: getChatModelLabel(),
  });
  const startupContext = startupHook.context.length
    ? `\n\n# 会话启动上下文（session_start hook）\n\n${startupHook.context.join("\n\n")}`
    : "";
  const systemPrompt =
    buildSystemPrompt(mode, workspace, goalPromptSection(conversationId)) +
    startupContext +
    profileContextSection(profileContext);
  if (startupHook.runs > 0) {
    recordEvent({
      conversationId,
      messageId: currentMessageId(conversationId),
      kind: "status",
      toolName: "hook",
      output:
        (startupHook.context.length
          ? `session_start hook：注入 ${startupHook.context.join("").length} 字符上下文。`
          : "session_start hook：已执行，未注入上下文。") +
        (startupHook.errors.length
          ? ` 失败 ${startupHook.errors.length} 条：${startupHook.errors.join("；")}`
          : ""),
    });
  }
  const session: Session = {
    agent: null as unknown as Agent,
    mode,
    workspace,

    ledger: new ErrorLedger(),
    headless,
    compactedDropped: 0,
    systemPromptTokens: estimateTokens(systemPrompt),
      // 工具集清单就在下面几步现建（需要 session 才能挂 hooks），建完回填这些值
      toolSchemaTokens: 0,
      toolCount: 0,
      toolTokens: 0,
    startupContext,
    profileContext,
    modelKey,
    summary: null,
    summarizing: null,
    turnSnapshotId: null,
    checkpoint: null,
    rewind: null,
    routerFullTools: null,
    routerTools: new Set<string>(),
    doomLoop: new DoomLoopTracker({ conversationId }),
    toolBudget: new TaskToolBudget(),
    trimmedToolTracker: new TrimmedToolTracker(),
    hallucinatedToolNames: new Set<string>(),
    forcedHandoffCard: null,
    forcedFinalAnswer: null,
    model,
    models,
    forceAnswer: false,
    forceAnswerBlocks: 0,
    verifyGate: new VerifyGateState(conversationId),
    comparator: new ComparatorState(conversationId),
    lastUserRequest: "",
    turnToolCalls: [],
    recentToolResults: [],
    goalAnchor: new GoalAnchorState(conversationId, compressGoal),
    lastUsedAt: Date.now(),
  };

  /**
   * 工具集在建会话时定下来（跨回合复用）。顺手把它的 token 成本记在会话上：
   * 工具 schema 是本回合最大的**静态开销**，压缩只压历史、压不动它。
   * 不记这个值，超窗时就没法区分「历史太长（压缩能救）」和
   * 「工具太多（压缩救不回来）」—— 后者实测会白重试 6 次。
   */
  const modeTools = await toolsForMode(
    mode,
    workspace,
    conversationId,
    currentMessageId(conversationId),
    headless,
    session.systemPromptTokens,
    systemPrompt,
    {
      // Plan 模式不注入打点/收网与目标：rewind 可以连带还原工作区文件、goal 会自动续跑，
      // 两者都与"计划模式只读、跑完就停"冲突（回合快照同样在 plan 模式下跳过）。
      onCheckpoint:
        mode === "plan" ? undefined : (goal) => beginCheckpoint(session, conversationId, goal),
      onRewind:
        mode === "plan" ? undefined : (input) => finishRewind(session, conversationId, input),
      onGoal: mode === "plan" ? undefined : (input) => handleGoalOp(conversationId, input),
      // write_plan 三种模式都给：它写的是数据目录，碰不到工作区。
      onWritePlan: (content) =>
        handleWritePlan(conversationId, workspace, currentMessageId(conversationId), content),
    },
    // 选项 B：按「窗口 × 0.6 − 系统提示」的预算裁剪全量工具集 —— 小窗口模型 +
    // 未配路由时，122 个工具的 schema 就能把请求撑爆（裁剪与日志见 toolsForMode 内）。
    { systemPromptTokens: session.systemPromptTokens, contextWindow: contextWindowTokens() },
  );
  session.toolCount = modeTools.length;
  session.toolSchemaTokens = estimateTokens(
    JSON.stringify(
      modeTools.map((t) => ({
        name: t.name,
        description: t.description ?? "",
        parameters: (t as { parameters?: unknown }).parameters ?? null,
      })),
    ),
  );

  const agent = new Agent({
    streamFn,
    // 转发给 provider：缓存感知的后端（vLLM / SGLang / llama.cpp）据此把同一会话
    // 的请求归到同一条 KV 缓存线上。
    sessionId: `yanzhiti-desk-conversation-${conversationId}`,
    initialState: {
      systemPrompt,
      model,
      // 推理等级：`off` 时整个字段不传（pi-agent-core 的类型里没有 "off"，
      // 而"不传"正好等于它自己的默认值）。
      ...(getAgentThinkingLevel() === "off"
        ? {}
        : { thinkingLevel: getAgentThinkingLevel() as Exclude<AgentThinkingLevel, "off"> }),
      tools: modeTools,
      messages: historyAsAgentMessages(conversationId, { dropTrailingUser: true }),
    },
    /**
     * 上下文整理：去重 → 摘要 → 裁剪，见 `makeContextTransform()` 的说明。
     * 三步的量都会往轨迹里写一条说明，用户能看到"它没忘，只是被压过了"。
     */
    transformContext: async (messages, sig) => {
      // ── 内存有界（治本）：transcript 硬上限裁剪 ──────────────────────────
      // pi-agent-core 在 message_end 时把每条消息 push 到 Agent._state.messages，
      // 那个数组只增不减；makeContextTransform 的压缩只作用于"发给模型的副本"，
      // 不写回的话长会话里内存一路涨，直到 model-memory-guard 看门狗判定空闲内存
      // 触底、把本地模型卸载，Agent 随后 fetch failed 整轮报废（用户 2026-11-29
      // 报的正是这条链）。这里在压缩管线最前面给 transcript 装一道硬上限：
      // 超过条数 / token 上限时折叠中间历史，写回 state.messages，让进程内留存
      // 真正有界。裁剪后的数组同时喂给下游压缩，保证 bm25 索引 / 摘要记账一致。
      //
      // 只在真正触发折叠时才写回：正常压缩（摘要 / 去重生效、没到硬上限）不动
      // state.messages，避免破坏 session.summary.coveredCount 的索引对应；真折叠
      // 时索引已变，必须同时作废摘要，下一轮按新历史重算。
      // goal-anchor / checkpoint 这类每轮动态注入的提示在下方才加，不写回固化。
      let workingMessages: AgentMessage[] = messages;
      try {
        const maxMessages = Math.max(
          8,
          Number(getSetting("AGENT_TRANSCRIPT_MAX_MESSAGES")) || DEFAULT_TRANSCRIPT_MAX_MESSAGES,
        );
        const maxTokens = Math.max(
          1000,
          Number(getSetting("AGENT_TRANSCRIPT_MAX_TOKENS")) || DEFAULT_TRANSCRIPT_MAX_TOKENS,
        );
        const bounded = boundTranscript(messages as never[], {
          maxMessages,
          maxTokens,
          placeholder: (dropped) => ({
            role: "user",
            content: [
              {
                type: "text",
                text:
                  `（会话历史裁剪：中间 ${dropped} 条消息已从内存中折叠；` +
                  `完整记录仍在会话事件里，需要细节请用 search_history 或重新读取文件。）`,
              },
            ],
            timestamp: Date.now(),
          }),
        });
        if (bounded.dropped > 0) {
          workingMessages = bounded.messages as AgentMessage[];
          const before = messages.length;
          session.agent.state.messages = workingMessages as never;
          session.compactedDropped += bounded.dropped;
          // 索引变了：旧的摘要记账对应裁剪前的下标，作废后下一轮按新历史重算。
          session.summary = null;
          logEvent({
            level: "info",
            source: "agent",
            event: "agent.transcript.bounded",
            message: `内存 transcript 裁剪：${before} → ${workingMessages.length} 条（折叠 ${bounded.dropped} 条，约 ${bounded.tokensBefore} → ${bounded.tokensAfter} tokens）`,
            detail: {
              conversationId,
              before,
              after: workingMessages.length,
              dropped: bounded.dropped,
              tokensBefore: bounded.tokensBefore,
              tokensAfter: bounded.tokensAfter,
            },
          });
        }
      } catch (e) {
        // 内存有界是保护性逻辑，任何异常都不能阻断正常回合。
        logEvent({
          level: "warn",
          source: "agent",
          event: "agent.transcript.bound_failed",
          message: `transcript 内存裁剪失败：${e instanceof Error ? e.message : String(e)}`,
          detail: { conversationId },
        });
      }

      // WIRING-6: bm25 — compaction 前对工具结果按 BM25 相关度打分，零相关的标记给 compaction 优先裁。
      // 放在 makeContextTransform 之前：compaction 内部读 host.bm25LowRelevance 并入 lowRelevanceIndices。
      try {
        if (bm25ContextMode() !== "off") {
          const goal = session.goalAnchor.snapshot().goal;
          if (goal) {
            // toolCallId → 读取路径：判断某条结果是否为「当前点名文件」的读取结果。
            const readPaths = new Map<string, string>();
            for (const m of workingMessages) {
              if ((m as { role?: string }).role !== "assistant") continue;
              for (const part of (Array.isArray((m as { content?: unknown }).content)
                ? ((m as { content?: unknown[] }).content ?? [])
                : []) as { type?: string; id?: string; name?: string; arguments?: unknown }[]) {
                if (part?.type === "toolCall" && typeof part.id === "string") {
                  const p = (part.arguments as { path?: unknown } | undefined)?.path;
                  if (typeof p === "string") readPaths.set(part.id, p);
                }
              }
            }
            const entries: ToolResultEntry[] = workingMessages
              .map((m, i) => ({ m, i }))
              .filter(({ m }) => (m as { role?: string }).role === "toolResult")
              .map(({ m, i }) => ({
                toolName: "tool",
                text:
                  typeof (m as { content?: unknown }).content === "string"
                    ? ((m as { content?: string }).content ?? "")
                    : JSON.stringify((m as { content?: unknown }).content ?? ""),
                index: i,
                protected: i < 2,
                path: readPaths.get((m as { toolCallId?: string }).toolCallId ?? ""),
              }));
            if (entries.length > 0) {
              const { scores } = rankByRelevance(entries, goal);
              // 当前 todo 或锚定目标点名的文件豁免：其读取结果即使 BM25 零相关，
              // 也不进「优先丢弃」集（软目标「学习源码」与目标字面零重合的坑）。
              const todoTexts = listTodos(conversationId).map((t) => t.content);
              const namedFiles = extractNamedFiles([goal, ...todoTexts]);
              const low = computeLowRelevanceIndices(entries, scores, namedFiles);
              session.bm25LowRelevance = low.size > 0 ? low : undefined;
            }
          }
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.bm25.prescreen_error",
          message: `bm25 prescreen failed: ${e}`,
          detail: { conversationId },
        });
      }
      // C1：每轮压缩前刷新循环账本，让「已重复 N 次 / 试过什么无效」钉进受保护段、
      // 跨压缩存活（弱模型即使无视当轮纠正，每轮仍看得到这份常驻事实）。
      // M1（第七批）：把"连续无视纠正仍打转"的系统提示并入 loopLedger 受保护段，
      // 模型每轮都看得到（区别于只写 app.log 的 1-C 级 warn）。
      session.loopLedger = [
        session.doomLoop.loopLedgerText(),
        session.doomLoop.systemCorrectionText(),
      ].filter(Boolean).join("\n") || null;
      // 固定开销（工具定义 token）：随路由裁剪动态变化，必须每轮从当前工具集现算，
      // 不能用会话级快照。system 提示 token 已在 session.systemPromptTokens。
      // 两者一起进 fitContextToWindow 的「能否放下」判定 —— 修复长会话超窗的核心。
      try {
        const tools = (session.agent.state.tools ?? []) as {
          name: string;
          description?: string;
          parameters?: unknown;
        }[];
        session.toolTokens = tools.length
          ? estimateTokens(
              JSON.stringify(
                tools.map((t) => ({
                  name: t.name,
                  description: t.description ?? "",
                  parameters: t.parameters,
                })),
              ),
            )
          : 0;
      } catch {
        session.toolTokens = 0;
      }
      // 本地压缩后仍超窗时前置裁剪工具（不等服务端 400）：注入全量快照 + 本轮已用名，
      // transform 在 fits=false 时调用 trimToolsForOverflow 并写回。调用后即清除，
      // 避免跨轮残留。子智能体不注入，保持原语义。
      collectHallucinatedToolNames(messages as readonly unknown[], session.hallucinatedToolNames);
      const trimFullTools = (
        session.routerFullTools ?? (agent.state.tools ?? [])
      ) as AgentTool[];
      session.overflowToolTrim = {
        tools: trimFullTools as { name: string }[],
        usedToolNames: collectUsedToolNames(messages as never[]),
        apply: (kept) => {
          // K2：被裁工具用 stub 补回，调用走恢复提示而非 not found。
          agent.state.tools = restoreHallucinatedToolStubs(
            toolsWithTrimmedStubs(
              trimFullTools,
              kept as AgentTool[],
              session.trimmedToolTracker,
            ) as AgentTool[],
            session.hallucinatedToolNames,
            session.trimmedToolTracker,
          ) as typeof agent.state.tools;
        },
      };
      const transformed = await makeContextTransform(session, conversationId, {
        model,
        models,
        streamFn,
        })(workingMessages, sig);
        session.overflowToolTrim = undefined;
      session.bm25LowRelevance = undefined;

      // 注意：goal-anchor / checkpoint 这类每轮动态注入的提示在下方才追加，
      // 不能写回固化，否则每轮叠加一份。
      // WIRING-5: goal-anchor — 长任务目标提醒注入
      try {
        if (goalAnchorMode() !== "off") {
          const anchor = session.goalAnchor.check();
          if (anchor) {
            transformed.push({ role: "system", content: anchor, timestamp: Date.now() } as never);
          }
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.goal_anchor.inject_error",
          message: `goal-anchor inject failed: ${e}`,
          detail: { conversationId },
        });
      }
      return transformed;
    },
    /**
     * 工具执行前的授权闸门：
     * 1. 先做「原地打转」检测（同一调用连续重复 3 次 → 按 doom_loop 询问）；
     * 2. 再按权限策略评估，ask 会挂起并把请求推给 UI。
     */
    beforeToolCall: async (context, signal) => {
      // 首字不与 git 快照互相等待；但任何工具执行前必须等快照落定。
      await waitTurnSnapshotGate(conversationId);
      const toolName = context.toolCall.name;
      const args = (context.args ?? {}) as Record<string, unknown>;
      // 检索死循环后的强制作答：禁止一切工具调用，逼模型用已有结果写出答案。
      // 连续拦截超过 3 次仍不配合 → 真正中断（避免又变成无限拦截）。
      if (session.forceAnswer) {
        session.forceAnswerBlocks = (session.forceAnswerBlocks ?? 0) + 1;
        logEvent({
          level: "warn",
          source: "agent",
          event: "agent.doom_loop.force_answer_block",
          message: `强制作答模式：拦截工具调用 ${toolName}（第 ${session.forceAnswerBlocks} 次）`,
          detail: { conversationId, toolName, blocks: session.forceAnswerBlocks },
        });
        if ((session.forceAnswerBlocks ?? 0) > 3) {
          session.doomLoop.markInterrupted(
            "强制作答连续被无视，仍反复调用工具",
            toolName,
          );
          session.agent.abort();
          return { block: true, reason: RETRIEVAL_FORCE_ANSWER_PROMPT, terminate: true };
        }
        // 拦截只是"挡住工具"；再用 steer 注入一条**用户消息**，弱模型才会真的转向作答
        // （它忽略 error tool result，但会响应最新一条 user 指令）。
        try {
          session.agent.steer({
            role: "user",
            content: [{ type: "text", text: RETRIEVAL_FORCE_ANSWER_PROMPT }],
            timestamp: Date.now(),
          });
        } catch {
          /* steer 失败不阻断拦截 */
        }
        return { block: true, reason: RETRIEVAL_FORCE_ANSWER_PROMPT };
      }
      // 外置策略引擎：在权限引擎之前评估。
      // fail-open：evaluatePolicy 内部 getSetting 可能因 DB 锁定抛异常，不卡回合。
      let policyDecision: ReturnType<typeof evaluatePolicy>;
      try {
        policyDecision = evaluatePolicy({ tool: toolName, params: args, conversationId });
      } catch (e) {
        logEvent({
          level: "warn",
          source: "agent",
          event: "policy.evaluate_error",
          message: `策略引擎评估异常，fail-open：${e instanceof Error ? e.message : String(e)}`,
        });
        policyDecision = { action: "allow", ruleId: null, message: null, matchedRule: null };
      }
      if (policyDecision.action === "deny") {
        return {
          block: true,
          reason: policyDecision.message ?? `策略引擎拦截：规则 ${policyDecision.ruleId}`,
        };
      }
      // modify：用策略指定的参数替换原始参数（原地改 context.args，agent-loop 用同一引用）
      if (policyDecision.action === "modify" && policyDecision.modifiedParams) {
        if (args === context.args) {
          // context.args 是对象，args 是同一引用，原地修改生效
          for (const k of Object.keys(args)) delete args[k];
          Object.assign(args, policyDecision.modifiedParams);
        } else {
          // context.args 是 null/undefined，args 是新空对象 —— 直接赋值 context.args
          context.args = { ...policyDecision.modifiedParams };
        }
        logEvent({
          level: "info",
          source: "agent",
          event: "policy.modify",
          message: `策略引擎：规则 ${policyDecision.ruleId} 修改了 ${toolName} 的参数`,
          detail: { ruleId: policyDecision.ruleId, tool: toolName },
        });
      }
      // ask：强制走用户确认流程（即使权限规则判 allow）
      const forceAsk = policyDecision.action === "ask";
      // JEV 决策 TOCTOU 校验：只有 JEV 发出的调用携带 pendingGeneration，
      // LLM 自己的调用（无 pending）天然通过，不受影响。
      if (toolName === "browser_control") {
        const guard = policyGuard(String(conversationId));
        if (guard) {
          logEvent({
            level: "warn",
            source: "jev",
            event: "jev.policy.guard_block",
            message: guard.message,
            detail: { conversationId, code: guard.code },
          });
          return { block: true, reason: guard.message };
        }
      }
      // WIRING-4: doom-loop — 模式识别 + 预算硬顶 + 分级循环纠正（替换旧指纹检测 TODO-W1）
      try {
        if (doomLoopMode() !== "off") {
          const doomSignal = session.doomLoop.check();
          if (doomSignal) {
            // 只读任务（本轮没写过文件）的重复循环：不走「中断 + 交接卡」——
            // 用户实测中断比让它答完更差。改为「停止工具、直接作答」纠正；
            // abort 阶段进入强制作答，连续 3 次仍不配合才真正 abort。
            const readOnlyTask = !toolCallsRequireVerify(
              session.turnToolCalls.map((t) => t.name),
            );
            const readOnlyLoop = readOnlyTask && doomSignal.type === "repeated_no_progress";
            const forceAnswer = readOnlyLoop && doomSignal.action === "stop";
            // 只读任务到了真正止损（stop）时才代码兜底合成答案；
            // warn / block 阶段只回灌纠正提示、给模型一次「改用 write_file 落盘产物」的机会。
            // 旧实现在第一次 warn 就 synthesize + abort，导致「写一个PPT/报告」这类本该
            // 写文件的任务被直接兜底成一段文字答案收尾（实测 456/458/462）。
            const shouldSynthesize =
              readOnlyTask && doomSignal.action === "stop";
            if (shouldSynthesize && !session.forcedFinalAnswer) {
              const synthesized = await synthesizeReadOnlyAnswer(session, conversationId);
              if (synthesized) {
                session.forcedFinalAnswer = synthesized;
                logEvent({
                  level: "warn",
                  source: "agent",
                  event: "agent.force_answer.synthesized",
                  message: "只读任务空转：已用已收集信息代码兜底合成最终答案并收尾",
                  detail: {
                    conversationId,
                    stage: doomSignal.stage ?? null,
                    streak: doomSignal.streak ?? null,
                    chars: synthesized.length,
                  },
                });
                session.agent.abort();
                return { block: true, reason: RETRIEVAL_FORCE_ANSWER_PROMPT, terminate: true };
              }
            }
            // 成功无进展的分级纠正（Warn/Block）：不 terminate，把纠正消息作为 tool result
            // 回传模型，逼它换策略继续跑（对齐 oh-my-pi / pi-loop-police 的 recovery message）。
            // 只有 Abort / 预算耗尽 / 连续失败才 markInterrupted + terminate 真正停下。
            const isCorrection =
              forceAnswer ||
              ((doomSignal.type === "repeated_no_progress" &&
                (doomSignal.stage === "warn" || doomSignal.stage === "block")) ||
                doomSignal.type === "repeated_spilled");
            const terminate = doomSignal.action === "stop" && !forceAnswer;
            logEvent({
              level: isCorrection ? "warn" : "error",
              source: "agent",
              event: isCorrection ? "agent.doom_loop.correction" : "agent.doom_loop.interrupt",
              message: doomSignal.reason,
              detail: {
                conversationId,
                stage: doomSignal.stage ?? null,
                streak: doomSignal.streak ?? null,
                // G1：loopKey 也落入事件 detail，保证中断事件与交接卡三字段一致、无占位符。
                loopKey: doomSignal.loopKey ?? null,
                ...(doomSignal.signature ? { signature: doomSignal.signature } : {}),
              },
            });
            if (forceAnswer) {
              session.forceAnswer = true;
              session.forceAnswerBlocks = 0;
              try {
                session.agent.steer({
                  role: "user",
                  content: [{ type: "text", text: RETRIEVAL_FORCE_ANSWER_PROMPT }],
                  timestamp: Date.now(),
                });
              } catch {
                /* steer 失败不影响拦截 */
              }
              logEvent({
                level: "warn",
                source: "agent",
                event: "agent.doom_loop.force_answer",
                message: "检索重复达到上限：改为强制作答（禁止工具，直接产出最终答案）",
                detail: { conversationId, streak: doomSignal.streak ?? null },
              });
            }
            if (!isCorrection) {
              session.doomLoop.markInterrupted(doomSignal.reason, doomSignal.signature);
              // 阶段 1.5：终止回合时由代码强制产出结构化交接卡并落库。
              // 第十二批 F1：terminate 返回并不可靠（pi-agent-core 要求整批工具调用全部
              // terminate 才停，只 block 命中一个调用时循环继续，见 S1c），所以交接卡
              // 必须在这里直接进持久化层 + 收尾并入 fullText，不能靠模型自觉、也不能
              // 靠下一次模型调用来读 doomLoopBreakPrompt。
              if (isTerminalDoomSignal(doomSignal)) {
                const card = buildHandoffCard(doomSignal);
                session.forcedHandoffCard = card;
                recordEvent({
                  conversationId,
                  messageId: currentMessageId(conversationId),
                  kind: "status",
                  toolName: "doom_loop_handoff",
                  output: JSON.stringify(card),
                });
                // F1（第十二批）：run 级硬停止——与 max_tool_calls 分支一致走 abort()。
                // 只靠 beforeToolCall 的 terminate 返回在 pi-agent-core 下不保证停止
                // （conv33 M4 18:40:13 触发 stage=abort 却继续跑到 200 次硬上限）。
                // abort 直接掐断 AbortController → stopReason=aborted → run 结束，
                // 当前工具调用不会真正执行（beforeToolCall 后内核检查 signal.aborted）。
                session.agent.abort();
              }
            }
            return {
              block: true,
              reason: forceAnswer
                ? RETRIEVAL_FORCE_ANSWER_PROMPT
                : readOnlyLoop
                  ? RETRIEVAL_STOP_SEARCH_HINT
                  : doomLoopBreakPrompt(doomSignal),
              terminate,
            };
          }
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.doom_loop.hook_error",
          message: `doom-loop hook failed: ${e}`,
          detail: { conversationId },
        });
      }
      const blocked = await authorizeToolCall({
        conversationId,
        messageId: currentMessageId(conversationId),
        toolName,
        args,
        workspace,
        argsPreview: describeArgs(args),
        toolCallId: context.toolCall.id,
        forceAsk,
        signal,
        // 前台会话走默认等待超时（600s/900s）：用户没来得及授权时按拒绝收尾，
        // 工具拿到明确原因、回合继续输出 —— 而不是把回合挂死到 webview 端
        // 60 分钟 RPC 超时（"RPC request timed out."）前后端状态分裂。
        // 无人值守（自动化 / CLI）全部自动允许，不弹卡不挂起。
        unattended: headless,
      });
      if (blocked) return { block: true, reason: blocked };
      // 决策编排接缝：安全红线 / 内核受损 一律拦下（fail-closed，比权限模式更底层、可审计）。
      // 轻量模式只跑安全+内核+本能，不扫库，不影响工具调用延迟；完整编排留痕在回合起始处。
      const deliberation = await deliberate({ toolName, args, conversationId, light: true });
      if (deliberation.decision === "refuse") {
        return {
          block: true,
          reason: deliberation.guidance ?? "决策编排层拦下：触发安全红线或内核完整性校验失败",
        };
      }
      return undefined;
    },
    /**
     * 工具结果的最后一道处理：超限就转存 + 截断 + 给出读回路径（见 makeToolOutputHook）。
     * 放在这里而不是每个工具里，是为了让 MCP / 媒体 / 未来新增的工具自动享受同一套。
     */
    afterToolCall: async (ctx, _sig) => {
      // 记录本回合最近的工具结果原文：只读任务空转时用它兜底合成最终答案。
      try {
        const text = messageContentText(
          (ctx.result as { content?: unknown } | null | undefined)?.content,
        );
        if (text.trim()) {
          session.recentToolResults.push({
            name: ctx.toolCall.name,
            text: text.slice(0, 4000),
          });
          if (session.recentToolResults.length > 10) {
            session.recentToolResults.splice(0, session.recentToolResults.length - 10);
          }
        }
      } catch {
        /* 记录失败不影响工具结果 */
      }
      // WIRING-4: doom-loop —— 记录调用结果用于模式识别
      try {
        if (doomLoopMode() !== "off") {
          session.doomLoop.recordCall(
            ctx.toolCall.name,
            (ctx.args as Record<string, unknown>) ?? {},
            ctx.isError,
            workspace,
            fingerprintToolResult(ctx.result),
            isSpilledResult(ctx.result),
          );
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.doom_loop.record_error",
          message: `doom-loop recordCall failed: ${e}`,
          detail: { conversationId },
        });
      }
      // 记录内核 "Tool X not found"：下一轮按需补 stub，给中文恢复提示而非反复空转。
      try {
        if (ctx.isError === true) {
          const errText = messageContentText(
            (ctx.result as { content?: unknown } | null | undefined)?.content,
          );
          const m = /Tool\s+([A-Za-z0-9_]+)\s+not found/i.exec(errText);
          if (m?.[1] && !session.hallucinatedToolNames.has(m[1])) {
            session.hallucinatedToolNames.add(m[1]);
            if (session.hallucinatedToolNames.size > 8) {
              const oldest = session.hallucinatedToolNames.values().next().value;
              if (oldest) session.hallucinatedToolNames.delete(oldest);
            }
            logEvent({
              level: "debug",
              source: "agent",
              event: "agent.tool.hallucinated_trimmed",
              message: `模型调用了本轮不可用的工具 ${m[1]}，下一轮补恢复 stub`,
              detail: { conversationId, tool: m[1] },
            });
          }
        }
      } catch {
        /* 观测不得影响工具结果 */
      }
      // WIRING-3: verify-gate — 追踪 verify 工具调用
      try {
        if (verifyGateMode() !== "off" && ctx.toolCall.name === "verify") {
          // 见上方：验证失败藏在 details，不是 isError；只有成功才放行结构门。
          const failed =
            ctx.isError === true ||
            (ctx.result as { details?: { verificationFailed?: boolean } } | undefined)?.details
              ?.verificationFailed === true;
          session.verifyGate.markVerifyCalled(!failed);
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.verify_gate.record_error",
          message: `verify-gate record failed: ${e}`,
          detail: { conversationId },
        });
      }
      // KI 执行期关口（点2 静默错误判据）：默认 off，攒数据期零行为改变。
      // 非 off 时对纯数值工具产物做保守判据观测；suspicious 只记录、绝不改工具结果/阻断。
      try {
        if (kiGatesMode() !== "off") {
          const kiObs = observeToolCall({
            toolName: ctx.toolCall.name,
            artifact: extractNumericArtifact(ctx.result),
          });
          if (kiObs.suspicious) {
            logEvent({
              level: "info",
              source: "agent",
              event: "agent.ki.silent_error_suspect",
              message: `KI 判据发现可能的静默错误（工具 ${ctx.toolCall.name}）`,
              detail: {
                conversationId,
                tool: ctx.toolCall.name,
                symptoms: kiObs.report?.symptoms ?? [],
              },
            });
          }
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.ki.hook_error",
          message: `KI gates hook failed: ${e}`,
          detail: { conversationId },
        });
      }
      // WIRING-5: goal-anchor — 步数计数
      try {
        if (goalAnchorMode() !== "off") {
          session.goalAnchor.incrementStep();
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.goal_anchor.record_error",
          message: `goal-anchor incrementStep failed: ${e}`,
          detail: { conversationId },
        });
      }
      // comparator: 累积本轮工具调用作为"证据"摘要（不存完整结果，避免膨胀）。
      try {
        const evidenceText = resultText(ctx.result);
        session.turnToolCalls.push({
          name: ctx.toolCall.name,
          summary: `${ctx.isError ? "FAILED " : ""}${evidenceText.slice(0, 160)}`,
        });
        if (session.turnToolCalls.length > 60)
          session.turnToolCalls.splice(0, session.turnToolCalls.length - 60);
      } catch {
        /* comparator 证据采集失败不阻断工具输出 */
      }
      return makeToolOutputHook(conversationId)(ctx);
    },
    // WIRING-3: verify-gate — 拦截未验证就声称完成
    finishTurn: async (turn) => {
      try {
        // plan 模式只分析不修改，不需要验证
        // chat 模式是纯对话，无工具调用，verifyCalled 永远 false → 结构信号会误触发
        if (session.mode === "plan" || session.mode === "chat") return;
        const hasToolCalls = turn.message.content.some((c) => c.type === "toolCall");
        if (hasToolCalls) return;
        const text = turn.message.content
          .filter((c): c is { type: "text"; text: string } => c.type === "text")
          .map((c) => c.text)
          .join("");

        // 门 1：verify-gate（未调用 verify 就声称完成 → steer）。
        // B2（远端 2026-11-16）：把"待办未完成"接进 verify-gate，用于拦截交接式收尾；
        // 只认未完成项（completed/cancelled 不算），与工作台账的口径一致。
        const vgMode = verifyGateMode();
        let hasPendingTodos = false;
        try {
          hasPendingTodos = listTodos(conversationId).some(
            (t) => t.status !== "completed" && t.status !== "cancelled",
          );
        } catch {
          /* DB 异常保守按无待办处理，不阻断收尾 */
        }
        if (vgMode !== "off") {
          const hasWriteActions = toolCallsRequireVerify(
            session.turnToolCalls.map((t) => t.name),
          );
          const signal = session.verifyGate.check(text, false, hasPendingTodos, hasWriteActions);
          if (signal && vgMode === "on") {
            session.agent.steer({
              role: "user",
              content: [{ type: "text", text: verifyGatePrompt(signal) }],
              timestamp: Date.now(),
            });
            return { action: "continue" as const };
          }
        }

        // 门 2：comparator（"验证通过 ≠ 验证了用户要的"）。
        // 只在 verify 已调用（或 verify-gate 关闭）后跑，避免与门 1 重复 steer。
        // 结构信号：有完成声明且本轮有工具调用记录 —— 无用户请求基准时跳过。
        const cmpMode = comparatorMode();
        if (cmpMode === "off") return;
        if (vgMode === "on" && !session.verifyGate.snapshot().verifyCalled) return;
        if (!session.lastUserRequest.trim() || !hasCompletionSignal_Structural(text, false)) return;
        const input: ComparatorInput = {
          userRequest: session.lastUserRequest,
          completionSummary: text,
          toolCalls: session.turnToolCalls.slice(-20),
          conversationId,
          messageId: currentMessageId(conversationId) ?? undefined,
        };
        const cmp = await assessCompletionIdentity(input);
        if (session.comparator.decide(cmp, cmpMode)) {
          session.agent.steer({
            role: "user",
            content: [
              {
                type: "text",
                text: comparatorPrompt(cmp, session.comparator.snapshot().blockedCount),
              },
            ],
            timestamp: Date.now(),
          });
          return { action: "continue" as const };
        }
      } catch (e) {
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.verify_gate.hook_error",
          message: `verify/comparator gate failed: ${e}`,
          detail: { conversationId },
        });
      }
    },
  });
  session.agent = agent;
  sessions.set(conversationId, session);
  evictIdleAgentSessions();
  return session;
}

/**
 * 当前正在跑的助手消息 id（授权 / 提问 / 产出物都要挂到这条消息上）。
 * 由 runAgentTurn 写入，工具执行时读取。
 */
const activeMessageIds = new Map<number, number | null>();

function currentMessageId(conversationId: number): number | null {
  return activeMessageIds.get(conversationId) ?? null;
}

/**
 * P2 轮次边界：当前 assistant message 所属的 turn_id。
 * 与 activeMessageIds 同步设置 / 清理；recordEvent 缺省从这里取 turn_id，
 * 使主轨迹（工具事件 / status / text / 交接卡）自动带上轮次边界。
 */
const activeTurnIds = new Map<number, string>();

function currentTurnId(conversationId: number): string | null {
  return activeTurnIds.get(conversationId) ?? null;
}

/** 从 Pi 的流式事件里取增量文本 / 思考内容。 */
function deltaOf(
  event: AssistantMessageEvent,
): { text: string; kind: "reasoning" | "content" } | null {
  if (event.type === "thinking_delta") return { text: event.delta, kind: "reasoning" };
  if (event.type === "text_delta") return { text: event.delta, kind: "content" };
  return null;
}

function describeArgs(args: unknown): string {
  if (args == null) return "";
  if (typeof args === "string") return args;
  try {
    const json = JSON.stringify(args);
    return json && json.length > 400 ? `${json.slice(0, 400)}…` : json;
  } catch {
    return String(args);
  }
}

function resultText(result: unknown): string {
  if (!result || typeof result !== "object") return String(result ?? "");
  const content = (result as { content?: { type?: string; text?: string }[] }).content;
  if (Array.isArray(content)) {
    return content
      .map((c) => (typeof c?.text === "string" ? c.text : ""))
      .filter(Boolean)
      .join("\n");
  }
  return JSON.stringify(result);
}

/** 最后一条助手消息的结束原因：pi-agent-core 用它表达"这一轮出错了 / 被中断了"。 */
function lastAssistantStopReason(agent: Agent): string | undefined {
  const messages = agent.state.messages as { role?: string; stopReason?: string }[];
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const message = messages[i];
    if (message?.role === "assistant") return message.stopReason;
  }
  return undefined;
}

/**
 * 跑一次 Agent：把用户消息交给衍智体的工具循环，直到它给出最终回答
 * （或达到步数上限 / 被用户中断）。流式内容复用 chat 的 chunk/done 通道，
 * 工具调用通过 agentEvent 单独推送，前端据此渲染执行轨迹。
 */
/**
 * 把附件拼进交给 Agent 的任务描述里（附件本身不进 transcript，只做上下文）：
 * 文本文件内联内容，图片给出本地路径（本地模型未必支持视觉输入）。
 *
 * `clock` 是本轮的时间提醒（见 `currentTimeLine`）—— 放在这里而不是系统提示里，
 * 是为了让系统提示在一场会话里保持字节稳定，不打断后端的前缀缓存。
 * `buildSystemPrompt()` 因此**不得**再塞 currentTimeLine()——那是这条注释
 * 最初写下时漏掉的一处，见 agent-prompt-cache.test.ts 的回归锁。
 */
function withAttachments(
  content: string,
  files: { name: string; content: string }[],
  imagePaths: string[],
  recall?: string | null,
  clock?: string | null,
): string {
  const parts: string[] = [];
  if (clock) parts.push(clock);
  const text = content.trim();
  if (text) parts.push(text);

  for (const f of files) {
    parts.push(`--- 附件文件：${f.name} ---\n${f.content}\n--- 附件结束 ---`);
  }
  for (const p of imagePaths) {
    parts.push(`--- 附件图片（本地路径）：${p} ---`);
  }
  // 召回的记忆随用户消息一起进来（会随会话正文保留，便于回溯"当时它知道什么"）。
  if (recall) parts.push(`--- 自动召回的相关记忆（仅供参考） ---\n${recall}\n--- 记忆结束 ---`);
  return parts.join("\n\n") || content;
}

export async function runAgentTurn(opts: {
  /** true = 这一轮是 Goal 模式的自动续跑（不是用户主动发起的）。 */
  goalContinuation?: boolean;
  /**
   * P2 轮次边界：预分配的 turn_id（数值）。仅续跑路径传入——它的 goal 事件写于
   * 新 message 插入之前，需先算出下一轮序号并让 goal 事件与本轮事件共用同一号。
   * 普通用户轮留空，由本函数在插入 assistant message 时分配。
   */
  turnIdOverride?: number;
  conversationId: number;
  content: string;
  mode?: AgentMode;
  workspace?: string;
  /** 正文增量（不含思考过程）回调，通话等场景用来逐句 TTS。 */
  onDelta?: (delta: string, kind: "content", messageId: number) => void;
  /** 回合结束（含被中断/出错）时回调，参数为助手消息 id。 */
  onTurnEnd?: (messageId: number) => void;
  /** 用户消息是否由本函数写入。通话场景先落库拿到真实 id 后会置为 false。 */
  insertUserMessage?: boolean;
  /**
   * 首条消息自动命名用的"用户真实输入"。编排层会把用户画像作为独立上下文
   * 注入系统提示，不再拼进 content；此字段仍保留作为直调路径的兼容兜底。
   */
  titleSource?: string;
  /** 编排层构建的用户画像：注入系统提示作为历史背景，绝不落库成 user 消息。 */
  profileContext?: string;
  /** 附带的文本文件内容，作为上下文拼进任务描述。 */
  files?: { name: string; content: string }[];
  /** 附带的图片本地路径（refs 或绝对路径），以路径形式告知 Agent。 */
  imagePaths?: string[];
  /** 无人值守（自动化）：ask_user 立即返回"没人回答"，不挂起等超时。 */
  headless?: boolean;
}): Promise<{ ok: boolean; error?: string }> {
  const { conversationId, content } = opts;

  // O1（第八批）：运行开始时把模型身份写进结构化日志——conv31 缺这些字段，
  // 至今无法确认实际运行的模型/provider/窗口/思考档位/构建版本。只加日志，不改判定。
  try {
    logRunIdentity({
      conversationId,
      modelId: getChatModelLabel() || getChatRequestModelId(),
      provider: getChatProviderLabel() ?? "yanzhiti-desk",
      contextWindow: contextWindowTokens(),
      thinking: getAgentThinkingLevel(),
      workspace: opts.workspace,
    });
  } catch {
    // 可观测性不得阻断运行——日志失败静默跳过。
  }

  // 并发保护：如果上一轮还没跑完，直接拒绝 —— 内核 pi-agent-core 会在
  // agent.prompt() 内部択 "Agent is already processing a prompt"，但那个异常
  // 到了这里已经创建了空助手消息、已经 emitStarted 了，界面看到的是"开始运行
  // → 空输出 → 结束"。在入口拦住就不会留下空壳消息，也不会把 running 标记
  // 翻乱。followUpAgentMessage 已经做了同样的检查走 steer/queue 路径，但
  // sendAgentMessage / 自动化 / plan 执行等路径直接调 runAgentTurn，绕过了那层。
  if (isAgentRunning(conversationId)) {
    const msg = "Agent 正在运行中，请等待完成或使用插话/排队功能。";
    emitDone({ conversationId, messageId: Date.now(), content: "", error: msg });
    return { ok: false, error: msg };
  }

  // J1：本轮起始 wall-clock——用来判定"新落盘产物"是否属于本轮（客观完成信号的时间窗）。
  const turnWallStart = Date.now();
  // 这一轮的机器可读收尾状态（区分「跑完」与「真的办成了」），收尾时随 emitDone 推给前端。
  let turnOutcome: { kind: "ok" | "empty" | "aborted" | "error"; detail?: string } | null = null;
    // error 收尾时给前端 chatDone 的展示文案（输入框上方的错误横幅用它）。
    // 机器可读的原文留在 turnOutcome.detail（落库 / 轨迹 / 反思用），原文也完整进 app.log；
    // 横幅钉住不淡出，摆裸 JSON 用户只能截图问人，所以这里必须是翻译后的人话。
    let pushErrorDetail: string | undefined;
  // 磁盘写满标记：一旦命中，收尾路径**不再碰任何 DB 写入**，直接报错收尾。
  let diskFullFailure = false;
  // 用户发话了 = 活跃：闲时自进化据此让路（后台不该跟前台抢本地推理算力）。
  markActivity();

  // 追踪：一次 runAgentTurn 一个 trace，贯穿本轮所有 span 与决策（对齐 Langfuse）。
  const _trace: TraceHandle = startTrace({
    conversationId,
    model: getChatModelLabel() || undefined,
  });
  // 自适应切换：每轮开始评估本地模型置信度，追踪连续低置信度 streak。
  // streak 达到阈值时触发自进化（见 agent-evolve.ts 的触发条件扩展）。
  const adaptiveConfidence = estimateConfidence();
  const shouldEvolve = trackConfidenceStreak(adaptiveConfidence);
  if (shouldEvolve) {
    logEvent({
      level: "info",
      source: "agent",
      event: "agent.adaptive_switch.low_confidence_streak",
      message: `连续 ${getAdaptiveSwitchState().lowConfidenceStreak} 次低置信度（${adaptiveConfidence.score.toFixed(2)}），建议触发自进化`,
      detail: {
        confidence: adaptiveConfidence.score,
        streak: getAdaptiveSwitchState().lowConfidenceStreak,
      },
    });
  }
  const files = (opts.files ?? []).filter((f) => f.name && f.content?.trim());
  const imagePaths = (opts.imagePaths ?? []).filter((p) => p && p.trim());

  const conv = db.select().from(conversations).where(eq(conversations.id, conversationId)).get();
  // fire-and-forget 之后 {ok:false} 不再被任何人消费：所有早退路径必须 emitDone
  // 推送收尾，前端 chatDone(error) 才能把运行态清掉并展示原因。
  if (!conv) {
    emitDone({
      conversationId,
      messageId: Date.now(),
      content: "",
      error: "Conversation not found",
    });
    endTrace(_trace, { status: "error", error: "Conversation not found" });
    return { ok: false, error: "Conversation not found" };
  }
  if (!content.trim()) {
    emitDone({ conversationId, messageId: Date.now(), content: "", error: "Empty message" });
    endTrace(_trace, { status: "error", error: "Empty message" });
    return { ok: false, error: "Empty message" };
  }

  // 难度感知模型路由：评估任务难度，route 模式下临时切换模型，跑完恢复。
  // fail-open：routeDifficulty 抛异常时（getSetting DB 锁定等）不卡回合，
  // 只跳过难度路由按原模型跑。此处 在 startTrace 之后、主 try/finally 之前，
  // 不包裹则异常会泄漏 trace span。
  let _difficultyRoute: Awaited<ReturnType<typeof routeDifficulty>> = null;
  try {
    _difficultyRoute = await routeDifficulty(content);
  } catch (err) {
    logEvent({
      level: "warn",
      source: "router",
      event: "difficulty.route_error",
      message: `难度路由异常，跳过：${err instanceof Error ? err.message : String(err)}`,
    });
  }
  const _difficultyRestore = _difficultyRoute?.kind === "route" ? _difficultyRoute.restore : null;

  let modelName: string;
  try {
    modelName = getChatModelLabel();
  } catch (e) {
    if (_difficultyRestore) _difficultyRestore();
    endTrace(_trace, { status: "error", error: e instanceof Error ? e.message : String(e) });
    throw e;
  }
  if (!modelName) {
    if (_difficultyRestore) _difficultyRestore();
    emitDone({ conversationId, messageId: Date.now(), content: "", error: "No model configured" });
    endTrace(_trace, { status: "error", error: "No model configured" });
    return { ok: false, error: "No model configured" };
  }
  // 通知上下文预算模块当前模型的注意力架构——稀疏注意力模型（LSA/QSA/NSA/DSA）
  // 不做小窗口 16K 收紧，直接用窗口 60%，因为它们的长上下文有效注意力不会衰减。
  setActiveModelArch(modelName);
  let chatBaseUrl: string;
  try {
    chatBaseUrl = getChatBaseUrl();
  } catch (e) {
    if (_difficultyRestore) _difficultyRestore();
    endTrace(_trace, { status: "error", error: e instanceof Error ? e.message : String(e) });
    throw e;
  }
  if (!chatBaseUrl) {
    if (_difficultyRestore) _difficultyRestore();
    emitDone({
      conversationId,
      messageId: Date.now(),
      content: "",
      error: "No inference server configured",
    });
    endTrace(_trace, { status: "error", error: "No inference server configured" });
    return { ok: false, error: "No inference server configured" };
  }

  // 本地模式下自动拉起推理服务器（与对话一致）。
  let isLocalMode: boolean;
  try {
    isLocalMode = getSetting("SERVER_MODE") === "local";
  } catch (e) {
    if (_difficultyRestore) _difficultyRestore();
    endTrace(_trace, { status: "error", error: e instanceof Error ? e.message : String(e) });
    throw e;
  }
  if (isLocalMode) {
    let ready: Awaited<ReturnType<typeof ensureServerReady>>;
    try {
      // Agent 与 chat 不同：内存看门狗可能在两轮之间把模型卸掉，普通对话可以
      // 让用户去控制台手动启动，但 Agent 的多步任务必须自己恢复，否则用户看到
      // 的就是「跑着跑着就停了，再发消息一直报 No local model is running」。
      // 这里只在注册表里没有实例 / 端口已死时才真正冷启动；模型还在跑时是无操作。
      ready = await ensureServerReady({ autoStart: true });
    } catch (e) {
      if (_difficultyRestore) _difficultyRestore();
      endTrace(_trace, { status: "error", error: e instanceof Error ? e.message : String(e) });
      throw e;
    }
    if (!ready.ok) {
      const error = ready.error || "Inference server not ready";
      if (_difficultyRestore) _difficultyRestore();
      emitDone({ conversationId, messageId: Date.now(), content: "", error });
      endTrace(_trace, { status: "error", error });
      return { ok: false, error };
    }
  }

  // 并发保护：ensureServerReady 是本函数第一个 await，让出事件循环期间
  // deleteConversation（同步）可能插入执行删掉会话。不检查则后续 insert messages
  // 会创建孤儿消息（conversationId 指向不存在的会话），agent 回合在已删会话上运行。
  let convExists: boolean;
  try {
    convExists = !!db
      .select()
      .from(conversations)
      .where(eq(conversations.id, conversationId))
      .get();
  } catch (e) {
    if (_difficultyRestore) _difficultyRestore();
    endTrace(_trace, { status: "error", error: e instanceof Error ? e.message : String(e) });
    throw e;
  }
  if (!convExists) {
    if (_difficultyRestore) _difficultyRestore();
    emitDone({ conversationId, messageId: Date.now(), content: "", error: "Conversation deleted" });
    endTrace(_trace, { status: "cancelled", error: "Conversation deleted" });
    return { ok: false, error: "Conversation deleted" };
  }

  let mode: AgentMode;
  let workspace: string;
  let maxSteps: number;
  try {
    mode = opts.mode ?? getAgentMode();
    workspace = opts.workspace?.trim()
      ? path.resolve(opts.workspace)
      : workspaceForConversation(conversationId);
    maxSteps = Math.max(1, Number(getSetting("AGENT_MAX_STEPS")) || 99999);
  } catch (e) {
    if (_difficultyRestore) _difficultyRestore();
    endTrace(_trace, { status: "error", error: e instanceof Error ? e.message : String(e) });
    throw e;
  }

  let assistant: { id: number };
  try {
    if (opts.insertUserMessage !== false) {
      db.insert(messages)
        .values({
          conversationId,
          role: "user",
          content,
          images: imagePaths.length ? JSON.stringify(imagePaths) : undefined,
        })
        .run();
    }

    const existingCount = getHistory(conversationId).length;
    // 首轮给会话起名，但只认还没被碰过的默认标题 —— 用户重命名过的任务名
    // 不能在发第一条消息时被打回消息开头（否则重命名形同虚设）。
    // 命名素材优先用编排层传回的用户真实输入；没有就剥离画像前缀兜底。
    if (existingCount === 1) {
      autoTitleFromFirstMessage(
        conversationId,
        opts.titleSource?.trim() || stripInjectedProfilePrefix(content),
      );
    }

    assistant = db
      .insert(messages)
      .values({ conversationId, role: "assistant", content: "" })
      .returning({ id: messages.id })
      .get();
  } catch (e) {
    if (_difficultyRestore) _difficultyRestore();
    endTrace(_trace, { status: "error", error: e instanceof Error ? e.message : String(e) });
    throw e;
  }
  const assistantId = assistant.id;
  // P2 轮次边界：本轮 assistant message 分配一个 turn_id（会话内单调、仅删会话重置）。
  // 普通轮从 max(db)+1 分配；续跑轮用 maybeContinueGoal 预分配的 override，保证 goal
  // 事件与本轮事件锚定同一个新序号。设置后 recordEvent 缺省从这里取 turn_id。
  const turnSeq = opts.turnIdOverride ?? nextTurnId(conversationId);
  activeTurnIds.set(conversationId, toTurnIdValue(turnSeq));
  // 建行就报备：下面建会话 / 起服务 / 等模型加载都是秒级到几十秒级的活儿，
  // 界面上那条「处理中 · N 秒」从这里开始有落点（否则要等第一个 token）。
  try {
    emitStarted({ conversationId, messageId: assistantId });
  } catch {
    /* UI 通知失败不阻断回合 */
  }

  /**
   * 专业指导模式已改为 system prompt 注入（见 buildSystemPrompt 的 proGuideExecutionSection），
   * 不再做一次性改写预处理。落库的 user 消息就是实际执行的指令。
   */
  const effectiveContent = content;

  // chat 模式的升级建议（P1）：规则式检测零成本、不打断首 token —— 在等待期
  // 就把建议条推到输入框上方，用户可以在答案生成中途就决定切不切 agent 模式。
  if (mode === "chat") {
    try {
      const hint = detectToolIntent(content);
      if (hint) emitChatUpgradeHint(conversationId, hint);
    } catch {
      /* UI 通知失败不阻断回合 */
    }
  }

  let session: Session;
  try {
    session = await getOrCreateSession(
      conversationId,
      mode,
      workspace,
      opts.headless === true,
      opts.profileContext,
    );
  } catch (e) {
    if (_difficultyRestore) _difficultyRestore();
    endTrace(_trace, { status: "error", error: e instanceof Error ? e.message : String(e) });
    throw e;
  }
  // K2：新一轮开始，被裁工具计数清零（工具从全量快照恢复，不再累计上一轮的 not found）。
  session.trimmedToolTracker.reset();
  // 并发保护：getOrCreateSession 期间会话可能被删除（同上）。此时 session 是刚创建的
  // 新实例（旧的被 sessions.delete 了），agent 不受 abort 影响，prompt() 会正常跑，
  // 在已删会话上生成完整回复。检查到已删则 abort 新 agent 并清理，不继续执行。
  let convStillExists: boolean;
  try {
    convStillExists = !!db
      .select()
      .from(conversations)
      .where(eq(conversations.id, conversationId))
      .get();
  } catch (e) {
    if (_difficultyRestore) _difficultyRestore();
    endTrace(_trace, { status: "error", error: e instanceof Error ? e.message : String(e) });
    throw e;
  }
  if (!convStillExists) {
    try {
      session.agent.abort();
    } catch {}
    sessions.delete(conversationId);
    if (_difficultyRestore) _difficultyRestore();
    emitDone({ conversationId, messageId: Date.now(), content: "", error: "Conversation deleted" });
    endTrace(_trace, { status: "cancelled", error: "Conversation deleted" });
    return { ok: false, error: "Conversation deleted" };
  }
  const { agent } = session;
  // 授权弹窗 / 提问 / 产出物都要挂到本轮助手消息上（工具执行时按会话查）。
  activeMessageIds.set(conversationId, assistantId);
  // 新的用户回合开始：上一轮的计数清零。
  // doom-loop：自动续跑走 onTurnBoundary() 只重置 turn 级字段、保留会话级 streak
  //（reset() 会把 streak 清零，让三判据跨续跑失效——查证项确认的漏洞，此处修复）；
  // 只有真·新用户消息才 reset()。verify-gate / comparator 仍每轮 reset（不在本次范围）。
  if (opts.goalContinuation) {
    session.doomLoop.onTurnBoundary();
  } else {
    session.doomLoop.reset();
  }
  session.verifyGate.reset();
  session.comparator.reset();
  session.turnToolCalls = [];
  session.recentToolResults = [];
  // 新用户消息 = 新任务：强制作答模式与拦截计数清零。
  session.forceAnswer = false;
  session.forceAnswerBlocks = 0;
  // 2b：任务运行级工具预算只在新用户消息重置；自动续跑绝不重置——这是 Q1=(b) 成立的全部前提。
  if (!opts.goalContinuation) {
    session.toolBudget.reset();
  }
  // comparator 的"原命题"基准：真实用户输入优先，回退 content（续跑轮沿用上一轮）。
  if (!opts.goalContinuation) {
    session.lastUserRequest = (opts.titleSource ?? content).slice(0, 2000);
  }
  // WIRING-5: goal-anchor — 设置新目标 + 重置步数（续跑轮不覆盖原始目标，步数跨轮累计）
  if (!opts.goalContinuation) {
    await session.goalAnchor.setGoal(content);
    session.goalAnchor.reset();
  }

  /**
   * 回合快照（对齐 Codex 的回合安全网）：在 Agent 动任何文件之前记一次状态，
   * 界面上就能给这条助手消息挂一个「撤销本轮」—— 回退到这里 = 把这一轮改的、
   * 建的文件全部还原（bash 改的文件与新建文件同样覆盖得到，工具 diff 做不到这点）。
   * 失败不影响回合本身（没有 git / 关了开关 / 工作区异常都只是没有撤销按钮）。
   */
  if (mode !== "plan") {
    // 与模型请求并行跑；工具执行前由 waitTurnSnapshotGate 等待，撤销语义不变。
    const ready = createTurnSnapshot({ conversationId, messageId: assistantId, workspace })
      .then((snapshot) => {
        // 记在会话上：checkpoint 要用它当作"探索之前"的文件状态（rewind 时可选还原）。
        session.turnSnapshotId = snapshot?.id ?? null;
      })
      .catch((error) => {
        session.turnSnapshotId = null;
        logEvent({
          level: "warn",
          source: "agent",
          event: "agent.snapshot.failed",
          message: `回合快照创建失败：${error instanceof Error ? error.message : String(error)}`,
          detail: { conversationId, workspace },
        });
      });
    armTurnSnapshotGate(conversationId, ready);
  }

  let fullText = "";
  let reasoning = "";
  let step = 0;
  let aborted = false;
  /**
   * 自愈（见 `agent-retry.ts`）：`retryLimit` 是这一个回合可以花的重发 / 提醒次数；
   * `committedText` 是"最近一次正常结束的回合"为止的正文与思考 —— 失败回合重发前
   * 把后面那半截收回去，不能连成功回合说过的话一起撤掉。
   */
  let retryLimit: number;
  try {
    retryLimit = retryAttempts();
  } catch {
    retryLimit = 3;
  }
  let committedText = "";
  let committedReasoning = "";
  let stopRequested = false;
  let emptyNudges = 0;
  stopRequests.delete(conversationId);
  /** user_prompt_submit hook 拦下这一轮时的原因（收尾时如实返回给调用方）。 */
  let hookBlockedReason: string | null = null;
  let promptTokens = 0;
  let completionTokens = 0;
  let toolCalls = 0;
  // 2b：60%/80% 提醒去重标记已移入 session.toolBudget（任务运行级，跨续跑保持）。
  /**
   * 本轮调过的工具名（按顺序）。
   * 技能提炼的原料：把"这一轮做了什么"抽象成步骤序列，攒够同类成功轨迹就能
   * 提炼成可复用技能（见 agent-skill-mining.ts）。
   */
  const toolNamesUsed: string[] = [];
  /**
   * browser_control 调用参数（tool_execution_start 缓存，end 消费）：
   * end 事件不带 args，但决策器需要 selector 记成败、shadow 需要 action 对比。
   */
  const browserArgsById = new Map<string, unknown>();
  /** 首个增量（正文或思考）到达的时刻 —— 首 token 耗时 = 它减 startedAt。 */
  let firstTokenAt: number | null = null;
  let lastDeltaAt: number | null = null;
  /**
   * 纯生成耗时：只累加相邻增量之间的间隔，且单个间隔封顶
   * `DECODE_GAP_CAP_MS`。回合里等模型决定工具调用 / 等工具跑完的静默期
   * （几秒到几分钟）不该算进解码速度，否则「生成速度」会被工具耗时稀释成
   * 一个没有意义的数字；端到端吞吐另算，那里如实包含全部耗时。
   */
  const DECODE_GAP_CAP_MS = 2000;
  let decodeMs = 0;
  const markDelta = () => {
    const now = performance.now();
    if (firstTokenAt == null) firstTokenAt = now;
    if (lastDeltaAt != null) decodeMs += Math.min(now - lastDeltaAt, DECODE_GAP_CAP_MS);
    lastDeltaAt = now;
  };

  const startedAt = performance.now();
  setAgentRunning(conversationId, true);

  /**
   * 增量按帧批量下发（与对话一致）：模型每个 token 一次 RPC 会让 webview
   * 每秒重建几十次消息数组、并整段重解析 Markdown。40ms 一批（≈25fps）
   * 保持"逐字"观感，同时把 IPC 与前端重渲染次数降一个数量级。
   * 思考增量同样下发：界面上就是「思考中…」那一行的实时内容，不再只有一圈转圈。
   */
  const FLUSH_INTERVAL_MS = 40;
  let pendingContent = "";
  let pendingReasoning = "";
  let flushTimer: ReturnType<typeof setTimeout> | null = null;

  const flushChunks = () => {
    if (flushTimer) {
      clearTimeout(flushTimer);
      flushTimer = null;
    }
    if (pendingContent) {
      emitChunk({ conversationId, messageId: assistantId, delta: pendingContent, kind: "content" });
      pendingContent = "";
    }
    if (pendingReasoning) {
      emitChunk({
        conversationId,
        messageId: assistantId,
        delta: pendingReasoning,
        kind: "reasoning",
      });
      pendingReasoning = "";
    }
  };
  const scheduleFlush = () => {
    if (!flushTimer) flushTimer = setTimeout(flushChunks, FLUSH_INTERVAL_MS);
  };

  /**
   * 当前步骤的正文缓冲 —— 冲出去就是时间轴上的一段「它说的话」。
   *
   * 冲的时机是**这一步的工具开始执行之前**：文本事件因此正好排在自己那批工具
   * 上面，界面上就是"说了一句 → 调了几个工具 → 又说一句"。最后一段（没有后续
   * 工具的收尾回答）在模型循环结束时冲一次，于是正文与事件两条来源能对上：
   * 界面按事件画时间轴，只把"还没落成事件的那截尾巴"当流式正文渲染。
   */
  let pendingStepText = "";
  const flushStepText = () => {
    if (!pendingStepText) return;
    const text = pendingStepText;
    pendingStepText = "";
    // 纯空白（换行 / 缩进）不值得占一条事件：它留在正文尾巴里不显示任何东西。
    if (!text.trim()) return;
    recordEvent({ conversationId, messageId: assistantId, kind: "text", output: text });
  };

  const unsubscribe = agent.subscribe((event: AgentEvent) => {
    switch (event.type) {
      case "message_update": {
        const delta = deltaOf(event.assistantMessageEvent);
        if (!delta || !delta.text) return;
        markDelta();
        if (delta.kind === "reasoning") {
          reasoning += delta.text;
          pendingReasoning += delta.text;
          scheduleFlush();
        } else {
          fullText += delta.text;
          pendingContent += delta.text;
          pendingStepText += delta.text;
          // 即时消费方（通话边生成边合成）仍按 token 回调，不走批量缓冲。
          opts.onDelta?.(delta.text, "content", assistantId);
          scheduleFlush();
        }
        return;
      }
      case "turn_end": {
        step += 1;
        const msg = event.message as {
          usage?: {
            input?: number;
            output?: number;
            cacheRead?: number;
            cacheWrite?: number;
            reasoning?: number;
          };
          stopReason?: string;
        };
        promptTokens += msg?.usage?.input ?? 0;
        completionTokens += msg?.usage?.output ?? 0;
        // 每一步单独记一行：回合合计看不出"上下文复用了多少"，按步才能算清
        // 输入缓存的命中率，也才对得上服务端的计费账单。
        recordTokenUsage({ channel: "agent", model: modelName, usage: msg?.usage });
        // 实测输入量 = 本轮真实占用的窗口大小，会话内一直用它（比估算准）。
        // pi-ai 的 `input` **已扣除缓存命中**（input = prompt_tokens - cached），
        // 只存它会把「176k 占用 + 170k 缓存」记成 6.6k —— 校准比例塌回 1，
        // 压缩预算立刻放开，下一轮又顶满窗口（空回合复发）。缓存也是真实占用。
        const measuredPrompt =
          (msg?.usage?.input ?? 0) + (msg?.usage?.cacheRead ?? 0) + (msg?.usage?.cacheWrite ?? 0);
        // turn_end 只记实测供 scale 校准，**绝不清溢出压力** ——
        // 一个 agent turn 里成功工具步骤与超窗重试交替出现，任何中途清除都会让
        // 预算回弹、pressure 塌回 1、6 次重试同一强度空转（日志实证 4733→15317→超窗）。
        // 压力只在整轮成功收尾时由 clearContextOverflow 显式解除（见 outcome.kind==="ok"）。
        if (measuredPrompt > 0) {
          rememberPromptTokens(conversationId, measuredPrompt, false);
        }
        // WIRING-4: doom-loop token 预算——累计本轮每个 API 调用的 input+output，
        // 超过 PENDING_DOOM_LOOP_MAX_TOKENS 时 check() 返回 budget_exhausted 终止回合。
        try {
          session.doomLoop.recordTokens(measuredPrompt + (msg?.usage?.output ?? 0));
        } catch (e) {
          logEvent({
            level: "error",
            source: "agent",
            event: "agent.doom_loop.record_tokens_error",
            message: `doom-loop recordTokens failed: ${e}`,
            detail: { conversationId },
          });
        }
        // turn_end 之间必然夹着工具执行 / 下一轮请求，不把这段间隔算进解码耗时。
        lastDeltaAt = null;
        /**
         * 正常结束的回合先"落袋"：失败的那一轮重发之前要把已经流出去的半截正文
         * 收回（见 runTurnWithRecovery），而在这之前成功回合的正文必须留着 ——
         * 它可能是模型在调工具之前说的话。
         */
        if (msg?.stopReason !== "error" && msg?.stopReason !== "aborted") {
          committedText = fullText;
          committedReasoning = reasoning;
        }
        if (msg?.stopReason === "aborted") {
          // aborted 有两种来源，必须区分（2026-12-05 实机事故）：
          // · 用户按停止 → stopAgentRun 已把 conversationId 放进 stopRequests，内核 abort 生效；
          // · 模型死亡 / 流被断（内存看门狗卸载、llama.cpp OOM）→ 内核**同样**收成 aborted，
          //   但 stopRequests 里什么都没有 —— 旧代码把它当用户停止置 stopRequested=true，
          //   污染了 stopped()：runTurnWithRecovery 的自愈（模型重载 + 续跑）整个被绕过，
          //   任务只落一句裸「（已停止）」。
          // 所以这里只认 stopRequests 里的权威用户停止；流断类 aborted 交给
          // isUnexpectedAbortFailure 走自愈。
          stopRequested = stopRequests.has(conversationId);
        }
        // MoA 进度验证器：每 N 步评分、停滞时咨询参考模型（fire-and-forget，
        // 全程 no_raise；建议经 agent.steer() 注入下一轮）。
        if (msg?.stopReason !== "error" && msg?.stopReason !== "aborted") {
          void moaOnTurnEnd(
            String(conversationId),
            session.agent.state.messages as { role?: string; content?: unknown }[],
            {
              steer: (m) => session.agent.steer(m),
            },
          );
        }
        return;
      }
      case "tool_execution_start": {
        toolCalls += 1; // 本轮统计用（emitStats / contextFingerprint），与 2b 硬顶计数分离
        // 2b：任务运行级工具调用硬顶——唯一不依赖任何检测器信号的保险。
        // 所有工具调用都计数（含 exempt / is_error）；默认 200，边界 >=；0 关闭。
        session.toolBudget.record();
        const maxToolCalls = Number(getSetting("AGENT_TURN_MAX_TOOL_CALLS"));
        const budget = session.toolBudget.check(maxToolCalls);
        if (budget.action === "abort") {
          // 独立 reason code "max_tool_calls"；双落库交接卡（agent_events + 收尾段 messages.content）。
          const card = buildMaxToolCallsCard(budget.used, budget.limit);
          session.forcedHandoffCard = card;
          recordEvent({
            conversationId,
            messageId: assistantId,
            kind: "status",
            toolName: "doom_loop_handoff",
            output: JSON.stringify(card),
          });
          logEvent({
            level: "error",
            source: "agent",
            event: "agent.max_tool_calls.interrupt",
            message: card.reason,
            detail: { conversationId, reasonCode: "max_tool_calls", used: budget.used, limit: budget.limit },
          });
          session.agent.abort();
          return;
        }
        if (budget.action === "warn80" || budget.action === "warn60") {
          const is80 = budget.action === "warn80";
          session.agent.steer({
            role: "user",
            content: [
              {
                type: "text",
                text: is80
                  ? `（预算警告：已调用 ${budget.used}/${budget.limit} 次工具，进入收敛阶段——停止广泛探索，专注收尾验证）`
                  : `（预算提示：已调用 ${budget.used}/${budget.limit} 次工具，进入经济阶段——合并同类检查，停止重复探索）`,
              },
            ],
            timestamp: Date.now(),
          });
          recordEvent({
            conversationId,
            messageId: assistantId,
            kind: "status",
            toolName: "budget",
            output: `${is80 ? "80% 预算警告" : "60% 预算提醒"}（${budget.used}/${budget.limit}）已注入下一轮。`,
          });
        }
        // A5 单轮墙钟闸门：卡死的工具调用会一直等，这里兜底。Goal 续跑每轮 startedAt 重置。
        const turnTimeoutMs = Number(getSetting("AGENT_TURN_TIMEOUT_MS"));
        if (
          Number.isFinite(turnTimeoutMs) &&
          turnTimeoutMs > 0 &&
          performance.now() - startedAt > turnTimeoutMs
        ) {
          const elapsed = Math.round((performance.now() - startedAt) / 1000);
          recordEvent({
            conversationId,
            messageId: assistantId,
            kind: "status",
            toolName: "budget",
            output: `单轮墙钟 ${elapsed}s 超过上限 ${Math.round(turnTimeoutMs / 1000)}s，停止推进（budget_exhausted，不假装成功）。`,
          });
          session.agent.abort();
          return;
        }
        toolNamesUsed.push(event.toolName);
        if (event.toolName === "browser_control") browserArgsById.set(event.toolCallId, event.args);
        // 先说后做的顺序：这一步说的话先落成事件，再记工具调用（时间轴据此混排）。
        flushStepText();
        recordEvent({
          conversationId,
          messageId: assistantId,
          kind: "tool_start",
          toolName: event.toolName,
          args: event.args,
          output: describeArgs(event.args),
          toolCallId: event.toolCallId,
          // B3 决策点上下文指纹：复盘时即使历史已被压缩改写，也能回答"这次决策时模型看到了
          // 多少上下文、用了多少工具"，从而区分「上下文不足导致的错误」与「能力不足导致的错误」
          contextFingerprint: `msgs=${session.agent.state.messages.length},tokens=${estimateMessagesTokens(session.agent.state.messages as never)},toolsUsed=${toolCalls}`,
        });
        return;
      }
      case "tool_execution_end": {
        const outputText = resultText(event.result);
        // 决策器回执：browser_control 的成败喂给 Policy Facade（失败目标计数 → 菜单排除），
        // shadow 模式下同时对比 LLM 实际操作与 JEV 建议的一致性。
        if (event.toolName === "browser_control") {
          const bargs = browserArgsById.get(event.toolCallId) as
            | Record<string, unknown>
            | undefined;
          browserArgsById.delete(event.toolCallId);
          const selector = typeof bargs?.selector === "string" ? bargs.selector : undefined;
          const action = typeof bargs?.action === "string" ? bargs.action : "";
          if (event.isError) {
            if (selector) recordPolicyTargetFailure(String(conversationId), selector);
          } else if (selector) {
            recordPolicyTargetSuccess(String(conversationId), selector);
          }
          recordShadowOutcome(String(conversationId), action, selector);
        }
        // 失败进账本：同一类错重复到阈值后，自愈模块会产出修正建议注入上下文
        // （见 agent-self-heal.ts）。这里只记账，不打断工具流程。
        if (event.isError) {
          session.ledger.record({ toolName: event.toolName, message: outputText });
        }
        // 同时进反馈闭环：自愈只管"这一轮"，反馈表才是跨会话的样本池
        // （技能提炼与反模式都吃它，见 agent-feedback.ts）。
        recordToolOutcome({
          toolName: event.toolName,
          ok: !event.isError,
          error: event.isError ? outputText : undefined,
          conversationId,
          messageId: assistantId,
        });
        recordEvent({
          conversationId,
          messageId: assistantId,
          kind: "tool_end",
          toolName: event.toolName,
          output: outputText,
          isError: event.isError,
          toolCallId: event.toolCallId,
        });
        return;
      }
      case "agent_end": {
        void event.messages;
        return;
      }
      default:
        return;
    }
  });

  try {
    // 步数上限 + 空回合自愈（空回合 = 既没正文也没工具调用，见 attachTurnRecovery）。
    attachTurnRecovery(agent, {
      steps: () => step,
      maxSteps,
      budget: Math.min(getMaxEmptyTurnNudges(), retryLimit),
      onNudge: (attempt) => {
        emptyNudges = attempt;
        recordEvent({
          conversationId,
          messageId: assistantId,
          kind: "status",
          toolName: "retry",
          output: `模型这一回合什么都没说（既没有正文也没有工具调用），已提醒它继续（第 ${attempt} 次）。`,
        });
        logEvent({
          level: "warn",
          source: "agent",
          event: "agent.turn.empty_nudge",
          message: "空回合：已注入提醒让它重新决定",
          detail: { conversationId, attempt, model: modelName, mode },
        });
      },
    });

    /**
     * 用户主动发话 = 想继续干活。上一轮按过停止而暂停的目标在这里恢复
     * （自动续跑的轮次自己不恢复：否则它一跑就又"活"了，暂停形同虚设）。
     */
    if (mode === "goal" && !opts.goalContinuation && opts.headless !== true) {
      const paused = getGoal(conversationId);
      if (paused?.status === "paused") {
        setGoalStatus(conversationId, "active");
        recordEvent({
          conversationId,
          messageId: currentMessageId(conversationId),
          kind: "status",
          toolName: "goal",
          output: `目标恢复自动推进：${paused.objective}`,
        });
      }
    }

    // 每轮开始刷新系统提示：核心记忆（置顶 / 高重要度）与项目指令（AGENTS.md）
    // 可能在上几轮里变了。只有内容真的变了才写回 —— 系统提示是请求里最靠前的部分，
    // 无谓地重写会让后端的前缀缓存整段作废（内容里的时间提醒已挪到本轮用户消息）。
    // pi 1.x 里 `state.systemPrompt` 只读（prompt 由 transcript 的 system 消息 replay
    // 而来），所以"替换"语义改为改写 leading system 消息的 content —— 工具声明
    // （toolsAdded）与时间戳原样保留，replay 出来的 prompt 即为全文替换后的值。
    // 画像按轮刷新（5 分钟缓存过期后内容会更新），同样只放系统提示。
    session.profileContext = opts.profileContext ?? "";
    const refreshedPrompt =
      buildSystemPrompt(mode, workspace, goalPromptSection(conversationId)) +
      session.startupContext +
      profileContextSection(session.profileContext);
    if (refreshedPrompt !== agent.state.systemPrompt) {
      const transcript = agent.state.messages;
      const leading = transcript[0];
      agent.state.messages =
        leading?.role === "system"
          ? [{ ...leading, content: refreshedPrompt }, ...transcript.slice(1)]
          : [{ role: "system", content: refreshedPrompt, timestamp: Date.now() }, ...transcript];
      session.systemPromptTokens = estimateTokens(refreshedPrompt);
    }
    // 按当前问题召回相关记忆，拼进本轮用户消息（不改系统提示，故缓存友好）。
    // 短查询需要会话标题扩展，否则决策记忆结构性打不中（与 chat.ts 同一修复）。
    const convTitle = db
      .select({ title: conversations.title })
      .from(conversations)
      .where(eq(conversations.id, conversationId))
      .get()?.title;
    const recall = await memoryRecallSection(effectiveContent, {
      scope: workspace,
      conversationTitle: convTitle,
    }).catch((e) => {
      logEvent({
        level: "warn",
        source: "memory",
        event: "memory.recall.failed",
        message: `记忆召回失败（agent 路径）：${e instanceof Error ? e.message : String(e)}`,
      });
      return null;
    });
    /**
     * 模块A/F：按当前任务签名注入未解决反思与历史经验。
     *
     * 与记忆召回同路数 —— 随本轮用户消息走，不写系统提示（缓存友好）。
     * 两个函数内部都有 no_raise 契约，异常时返回空串，一个字节都不注入。
     */
    const reflectionInject = reflectionSectionForPrompt(content);
    // 执行员读维基开关：默认关闭（对齐 WikiSkill 论文反直觉发现——
    // 训练时让执行员读维基反而坏事，经验得在整理阶段攒下来，不能在干活时现看）。
    // 用户可显式开启（设置 AGENT_INJECT_EXPERIENCE_AT_RUN=1）做对照实验。
    const experienceInject =
      getSetting("AGENT_INJECT_EXPERIENCE_AT_RUN") === "1"
        ? experienceSectionForPrompt(content)
        : "";
    const evolveContext = [
      reflectionInject
        ? `--- 历史反思提醒（同类任务踩过的坑，引以为戒） ---\n${reflectionInject}\n--- 反思结束 ---`
        : "",
      experienceInject
        ? `--- 相关经验（跨会话沉淀的成功策略，仅供参考） ---\n${experienceInject}\n--- 经验结束 ---`
        : "",
    ]
      .filter(Boolean)
      .join("\n\n");

    /**
     * user_prompt_submit hook（对齐 Codex 的 UserPromptSubmit）：提交前让用户的脚本
     * 补上下文或直接拦下这一轮。注入的内容随本轮任务描述走（与附件 / 记忆同一位置），
     * 不写进系统提示 —— 它只对这一轮有效。
     */
    const promptHook = await runHooks("user_prompt_submit", {
      conversationId,
      workspace,
      mode,
      model: modelName,
      prompt: content,
    });
    if (promptHook.runs > 0) {
      recordEvent({
        conversationId,
        messageId: assistantId,
        kind: "status",
        toolName: "hook",
        output: promptHook.blocked
          ? `user_prompt_submit hook 拦下了这一轮：${promptHook.reason ?? "未给出原因"}`
          : `user_prompt_submit hook：注入 ${promptHook.context.join("").length} 字符上下文。` +
            (promptHook.errors.length
              ? ` 失败 ${promptHook.errors.length} 条：${promptHook.errors.join("；")}`
              : ""),
      });
    }
    const hookContext = promptHook.context.length
      ? `\n\n--- 来自 user_prompt_submit hook 的上下文 ---\n${promptHook.context.join("\n\n")}\n--- hook 上下文结束 ---`
      : "";

    if (promptHook.blocked) {
      // 拦下这一轮：不发给模型，但仍要走完落库与 emitDone（否则消息会一直停在"运行中"）。
      const reason = promptHook.reason ?? "user_prompt_submit hook 拦下了这一轮";
      hookBlockedReason = reason;
      fullText = `⛔ ${reason}`;
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.turn.blocked",
        message: reason,
        detail: { conversationId, workspace, hook: true },
      });
    } else {
      /**
       * 小模型工具路由（choice 路由）：在主模型请求发出**之前**用路由小模型对
       * 「用户这轮要用哪个工具」做一次单 token 分类，trim 模式下把工具集裁到
       * 「常驻核心 ∪ 用过/预判过」，缩短主模型 prefill、加快首字。
       *
       * - 裁剪基于会话级全量快照（session.routerFullTools）而不是当前的
       *   state.tools：否则裁过一轮之后「全量」就永久缩水了；关闭路由或分类
       *   失败（fail-open）时用快照恢复全量。
       * - 累积集只增不减，保证 llama.cpp 前缀缓存命中（长会话不退化）。
       * - 路由器整体 no_raise：模型没配 / server 起不来 / 超时都只记日志，
       *   Agent 按原行为跑，绝不卡回合。
       */
      const weakModel = detectModelTier() === "weak";
      if (
        mode !== "chat" &&
        (routerMode() !== "off" || session.routerFullTools) &&
        (agent.state.tools ?? []).length > 0
      ) {
        if (!session.routerFullTools) session.routerFullTools = [...(agent.state.tools ?? [])];
        const fullTools = session.routerFullTools;
        const route = await routeAgentTools({
          task: content,
          mode,
          tools: fullTools.map((t) => ({ name: t.name, description: t.description ?? "" })),
          usedTools: collectUsedToolNames(agent.state.messages as never[]),
          accumulated: session.routerTools,
        });
        agent.state.tools =
          route?.kind === "trim" ? fullTools.filter((t) => route.allow.has(t.name)) : fullTools;
        // B：路由不可用（ROUTER_MODEL_PATH 未配置等）时，弱模型会拿到 82 个工具乱选
        // （实测新闻任务里转头去调 system_info / list_dir / verify）。失败兜底不再放行
        // 全量：只留核心工具 + 本轮已用 + 联网检索（web_search / web_fetch）。
        if (!route && weakModel) {
          const used = new Set(collectUsedToolNames(agent.state.messages as never[]));
          used.add("web_search");
          used.add("web_fetch");
          // 弱模型长任务高频调用 checkpoint / rewind / search_history 组织探索与找回
          // 被压缩掉的文件内容；裁掉会连续 "Tool X not found" 空转（实测 445/448/449）。
          // search_history 的输出已有截断上限，主 Agent 又有 forceAnswer 兜底，风险可控。
          used.add("checkpoint");
          used.add("rewind");
          used.add("search_history");
          // PPT / 图片任务导出后还要看截图核验（实测 463/464 连续 view_image not found）。
          used.add("view_image");
          collectHallucinatedToolNames(
            agent.state.messages as readonly unknown[],
            session.hallucinatedToolNames,
          );
          const limited = trimToolsForOverflow(fullTools as { name: string }[], used);
          if (limited && limited.length < fullTools.length) {
            const allowed = new Set(limited.map((t) => t.name));
            agent.state.tools = fullTools.filter((t) => allowed.has(t.name));
            logEvent({
              level: "info",
              source: "agent",
              event: "agent.tools.weak_fallback_trimmed",
              message: `路由不可用 + 弱模型：工具 ${fullTools.length} → ${limited.length}（核心 + 已用 + 联网）`,
              detail: {
                conversationId,
                from: fullTools.length,
                to: limited.length,
              },
            });
          }
        }
        if (route) {
          recordEvent({
            conversationId,
            messageId: assistantId,
            kind: "status",
            toolName: "router",
            args: {
              topTool: route.topTool,
              confidence: route.confidence,
              seconds: route.seconds,
              cached: route.cached,
              effect: route.kind,
            },
            output:
              route.kind === "trim"
                ? `工具路由：预判 ${route.topTool}（置信 ${route.confidence.toFixed(2)}），工具 ${route.from} → ${route.to}`
                : `工具路由（旁听）：预判 ${route.topTool}（置信 ${route.confidence.toFixed(2)}）`,
          });
        }
        // 按需补回本轮已幻觉调用过的被裁工具 stub（消除 Tool X not found 空转）。
        agent.state.tools = restoreHallucinatedToolStubs(
          agent.state.tools as AgentTool[],
          session.hallucinatedToolNames,
          session.trimmedToolTracker,
        );
      }
      /**
       * 发这一轮，并在"整轮失败但可恢复"时自己重发（对齐 OMP 的可重试错误重发）。
       *
       * 传输层的瞬时错误（408/409/429/5xx、连接被断）由内核按退避重试，那一步
       * 发生在请求内部、用户完全无感；这里兜的是另一种情况：**请求已经以
       * stopReason=error 收尾**（流中断、服务端中途关闭、被网关改写），
       * 不重发的话整轮就白白报废了。
       *
       * 重发用 `agent.continue()`：拿同一条上下文再发一次，不新增用户消息、
       * 不重跑已经成功的工具调用 —— 只把那条失败的空壳助手消息摘掉。
       */
      const runTurnWithRecovery = async (): Promise<void> => {
        const prompt =
          withAttachments(effectiveContent, files, imagePaths, recall, currentTimeLine()) +
          hookContext +
          (evolveContext ? `\n\n${evolveContext}` : "");
        /** 用户按过停止（`stopAgentRun` 留的标记）就不再发请求 —— 退避期间按的也算。 */
        const stopped = () => stopRequested || stopRequests.has(conversationId);
        let attempt = 0;
        /** 是否已发过至少一次请求——prompt() 只在首次用，之后一律 continue()（与重试计数解耦）。 */
        let hasAttempted = false;
        // 超窗重试的独立预算：超窗是确定性错误，每次 transformContext 都在收紧预算
        // （pressure = pressureDecay ** overflow），这是有意义的工作——不该和瞬时错误
        // （503/网络中断）共用同一个 retryLimit。默认 retryLimit=2 时，连续超窗 2 次就
        // 退出循环、整轮报废，但预算才压到 49%（0.7²），长上下文任务里 3-4 次才能压到位。
        // 独立预算上限 6 次：pressureDecay=0.7 时 6 次压到 ~12%，连 512 窗口都能放进。
        const MAX_OVERFLOW_RETRIES = Math.max(retryLimit, 6);
        let overflowRetries = 0;
        /**
         * 超窗的第一种死法：固定开销自己就装不下 —— **发请求之前**就判定。
         *
         * 压缩只压历史；系统提示 + 工具 schema 是静态的。没配工具路由时工具全量上
         * （实测 122 个 ≈ 32k tokens），静态部分就能顶到 32k 窗口的 98%。这时候：
         * · 服务端可能直接 400（历史压到再小也腾不出空间，白重试 6 次）；
         * · 也可能勉强接单但只剩几百 token 输出预算，32k prefill 在弱 GPU 上慢到
         *   客户端超时都不出第一个 token（实测 aborted，界面一直"正在加载权重"）。
         * 两种情况用户都等不到结果，所以这里直接停，把三条出路说清楚。
         */
        {
          const window = contextWindowTokens();
          const staticTokens = session.systemPromptTokens + session.toolSchemaTokens;
          if (
            staticOverheadBlocksCompaction({
              systemPromptTokens: session.systemPromptTokens,
              toolSchemaTokens: session.toolSchemaTokens,
              contextWindow: window,
            })
          ) {
            logEvent({
              level: "error",
              source: "agent",
              event: "agent.compact.static_overhead",
              message:
                `固定开销 ${staticTokens} tokens（系统提示 ${session.systemPromptTokens} + ` +
                `${session.toolCount} 个工具 ${session.toolSchemaTokens}）已超窗口 ${window} 的 90%，` +
                `压缩救不回来，本轮不发送`,
              detail: {
                conversationId,
                model: modelName,
                mode,
                staticTokens,
                window,
                toolCount: session.toolCount,
                systemPromptTokens: session.systemPromptTokens,
                toolSchemaTokens: session.toolSchemaTokens,
              },
            });
            recordEvent({
              conversationId,
              messageId: assistantId,
              kind: "status",
              toolName: "compact",
              // 时间线里只留一句"发生了什么"，不摆数字：用户要看的是怎么办，
              // 具体 token 拆解在下面的正文说明和日志里。
              output: "本轮没有发送：这个模型装不下 Agent 模式需要的工具清单（解决办法见下）。",
            });
            return;
          }
        }

        /**
         * 本地模型被内存看门狗卸载 / 崩溃后的自动重载机会（每轮最多 1 次）。
         *
         * 单纯重发 HTTP 只会撞在同一个死端口上 —— 必须先 startServer 把模型拉起来
         * 再重试。限 1 次：内存真不够时反复重载会把系统再次推到触底，得不偿失；
         * 1 次足够覆盖"看门狗恰好在回合中途卸了模型"这个场景。
         * 用独立的标志位，不消耗瞬时错误的 retryLimit 预算。
         */
        let modelRecoveryUsed = false;
        const tryRecoverLocalModel = async (): Promise<boolean> => {
          if (modelRecoveryUsed) return false;
          modelRecoveryUsed = true;
          try {
            // 守卫判据的演变（2026-12-05 三轮实机修正，全部有日志为证）：
            // ① `SERVER_MODE !== "local"` —— 与请求目标脱节（dev 数据目录里是
            //    "remote"，请求实际发往本地 llama.cpp），自愈从未生效；
            // ② served 注册表非空 —— 模型被守卫卸载后 stopServedModel 已摘条目，
            //    真正需要重载的场景恰好查不到；
            // ③ baseUrl 回环 —— getChatBaseUrl 同样受 SERVER_MODE 污染。
            // 最终：**无条件尝试 startServer()，让 server-manager 的
            // resolveConfiguredTarget 自己判**（读 LOCAL_MODEL_PATH 等配置）：
            // 本地部署配置存在 → 重载；纯云端部署 → "No model configured" 明确失败。
            // 云端会话在混合部署下的误启动每回合限 1 次，且 idle-unload 会回收。
            void getRequestTargetServedModel;
            recordEvent({
              conversationId,
              messageId: assistantId,
              kind: "status",
              toolName: "recover_model",
              output:
                "本地推理服务连接中断（可能已被内存保护卸载），正在自动重载模型并续跑本轮…",
            });
            logEvent({
              level: "warn",
              source: "agent",
              event: "agent.turn.model_recover",
              message: "本地模型不可用，尝试自动重载",
              detail: { conversationId, attempt },
            });
            const restarted = await startServer();
            if (!restarted.ok) {
              logEvent({
                level: "error",
                source: "agent",
                event: "agent.turn.model_recover_failed",
                message: restarted.error || "模型重载失败",
                detail: { conversationId },
              });
              return false;
            }
            recordEvent({
              conversationId,
              messageId: assistantId,
              kind: "status",
              toolName: "recover_model",
              output: "模型已重载，继续本轮任务。",
            });
            return true;
          } catch (e) {
            logEvent({
              level: "error",
              source: "agent",
              event: "agent.turn.model_recover_failed",
              message: e instanceof Error ? e.message : String(e),
              detail: { conversationId },
            });
            return false;
          }
        };
        for (;;) {
          /**
           * prompt()/continue() 在模型进程死亡（内存看门狗卸载 / llama.cpp OOM）时
           * **抛异常**而不只是收成 stopReason=error|aborted 的空壳消息 —— 异常直接
           * 穿透本循环、落进外层 catch 的「_（已停止）_」，自愈全部被绕过。
           * （2026-12-05 三轮实机复现：taskkill llama-server 后 DB 里只有收尾一条
           * status，model_recover / retry 事件一个都没有。）
           * 这里转成与 isServerUnavailableFailure 同一处理：非用户停止 → 先重载
           * 模型再续跑；用户真按了停止（stopRequests 有记录）则照旧向上抛。
           */
          try {
            if (!hasAttempted) await agent.prompt(prompt);
            else await agent.continue();
          } catch (e) {
            if (stopped()) throw e;
            const streamError = e instanceof Error ? e.message : String(e);
            logEvent({
              level: "warn",
              source: "agent",
              event: "agent.turn.stream_exception",
              message: `模型请求异常中断（可能已被内存保护卸载）：${streamError}`,
              detail: { conversationId, attempt },
            });
            const recovered = await tryRecoverLocalModel();
            if (!recovered) throw e; // 恢复不了：照旧抛给外层收尾（用户会看到原因）
            // 摘掉流断留下的空壳助手消息（若有），continue() 要求末尾是 user/toolResult。
            session.agent.state.messages = dropTrailingFailures(
              agent.state.messages as never[],
            ) as unknown as typeof agent.state.messages;
            pendingContent = "";
            pendingReasoning = "";
            pendingStepText = "";
            fullText = committedText;
            reasoning = committedReasoning;
            hasAttempted = true;
            continue;
          }
          hasAttempted = true;
          const failed = lastAssistantMessage(agent.state.messages as never);
          // 诊断标记（黑盒验证运行代码版本）：每轮请求结束后无条件落一条。
          logEvent({
            level: "debug",
            source: "agent",
            event: "agent.turn.dispatch_diag",
            message: `回合请求返回：hasAttempted=${hasAttempted} stopReason=${failed?.stopReason ?? "null"} errMsg=${(failed?.errorMessage ?? "none").slice(0, 80)}`,
            detail: { conversationId, stopped: stopped() },
          });
          // 非用户触发的中断（模型被内存看门狗卸载 / llama.cpp OOM 崩溃 → SSE 流断 →
          // 内核收成 stopReason=aborted）：与连接被拒同一类可恢复故障，先重载模型再续跑。
          // 2026-12-05 实机事故：aborted 绕过了下面全部自愈（两个判定都要求 stopReason=error），
          // 任务只落一句裸「（已停止）」。
          // **盲区补充**：第一轮请求就断（模型死在 prefill / 生成中）时，messages 里
          // 连 trailing assistant 消息都没有 —— failed 为 null 且 prompt 已发出，
          // 与 aborted 同类（请求异常终止），同样走自愈；不补这条，弱模型 + 慢首字
          // 的实机场景下自愈依旧全盲（2026-12-05 第二次复现确认）。
          const requestDiedMidTurn = failed == null && hasAttempted && !stopped();
          const unexpectedAbort = requestDiedMidTurn || isUnexpectedAbortFailure(failed, stopped());
          // 本地模型被卸载 / 服务崩溃：先尝试重载再重发，否则重试只会撞死端口。
          // 必须放在预算决策之前 —— 这是"恢复"而非"幂等重发"，不该消耗重试额度。
          if ((isServerUnavailableFailure(failed) || unexpectedAbort) && !stopped()) {
            const recovered = await tryRecoverLocalModel();
            if (recovered) {
              // 摘掉连接失败那条空壳助手消息，continue() 要求末尾是 user/toolResult。
              session.agent.state.messages = dropTrailingFailures(
                agent.state.messages as never[],
              ) as unknown as typeof agent.state.messages;
              pendingContent = "";
              pendingReasoning = "";
              pendingStepText = "";
              fullText = committedText;
              reasoning = committedReasoning;
              continue;
            }
          }
          // 超窗失败优先于可重试判定：pi-ai 把 context length 类错误归为
          // 「不可重试」（原样重发只会再被拒一次），但那不是终点 —— 记下溢出
          // 压力、让 transformContext 收紧预算压缩之后再发，才叫自愈。没有
          // 这条分支，超窗错误的唯一结局就是整轮报废停止。
          const overflowHit = isContextOverflowFailure(failed);
          /** 服务端报出的真实窗口（从报错解析；解析不出为 null）。 */
          let parsedOverflowWindow: number | null = null;
          /** 服务端报出的真实窗口小到压缩救不回来（见 overflowWindowHopeless）——第一次就放弃，不空转重试。 */
          let hopelessOverflow = false;
            // 固定开销装不下已在发送前预检拦住（见本轮循环上方的 staticOverheadBlocksCompaction），
            // 这里剩下的超窗才是"历史太长"，压缩重试有意义。
            // 窗口自动校正：网关/自定义模型 ID 的真实窗口常比应用假设小。
            // 服务端报错把「请求 > 窗口」带出来时解析真实窗口写回，让后续压缩按正确窗口算。
            if (overflowHit && failed) {
              const errorText = (failed as { errorMessage?: string }).errorMessage;
              // 实测校准：超窗响应没有 usage，但服务端把「请求 token」写在报错里。
              // 解析出来当实测占用写回，激活 makeContextTransform 的 scale。
              const requestTokens = parseOverflowRequestTokens(errorText);
              if (requestTokens !== null) {
                rememberPromptTokens(conversationId, requestTokens, false);
                logEvent({
                  level: "warn",
                  source: "agent",
                  event: "agent.compact.overflow_measured",
                  message: `从服务端超窗报错解析到真实请求 ${requestTokens} tokens，用于校准压缩预算`,
                  detail: { conversationId, requestTokens, model: modelName, mode },
                });
              }
              // 固定开销兜底裁剪：压缩砍不掉 system + 工具定义，但工具定义可以裁。
              try {
                const fullTools =
                  session.routerFullTools ?? (agent.state.tools ?? []);
                if (!session.routerFullTools && fullTools.length) {
                  session.routerFullTools = [...fullTools];
                }
                const trimmed = trimToolsForOverflow(
                  fullTools as { name: string }[],
                  collectUsedToolNames(agent.state.messages as never[]),
                );
                if (trimmed) {
                  agent.state.tools = toolsWithTrimmedStubs(
                    fullTools as AgentTool[],
                    trimmed as AgentTool[],
                    session.trimmedToolTracker,
                  ) as typeof agent.state.tools;
                  recordEvent({
                    conversationId,
                    messageId: assistantId,
                    kind: "status",
                    toolName: "compact",
                    output: `超窗兜底：工具定义从 ${fullTools.length} 裁到 ${trimmed.length} 个（保留核心 + 本轮已用），降低固定开销。`,
                  });
                  logEvent({
                    level: "warn",
                    source: "agent",
                    event: "agent.compact.tools_trimmed_for_overflow",
                    message: `超窗兜底裁剪工具定义 ${fullTools.length} → ${trimmed.length}`,
                    detail: { conversationId, from: fullTools.length, to: trimmed.length, mode },
                  });
                }
              } catch (e) {
                logEvent({
                  level: "warn",
                  source: "agent",
                  event: "agent.compact.tools_trim_failed",
                  message: `超窗工具裁剪失败（不影响重试）：${e instanceof Error ? e.message : String(e)}`,
                  detail: { conversationId },
                });
              }
              const parsed = parseOverflowWindow(errorText);
              parsedOverflowWindow = parsed;
              // 死局判定：真实窗口 < 2048 或装不下系统提示本身时，任何压缩重试都是空转
              //（实测：窗口 1024、请求 11597，原样重发 7 次全部同样 400，白等后才放弃）。
              hopelessOverflow = overflowWindowHopeless({
                parsedWindow: parsed,
                systemPromptTokens: session.systemPromptTokens,
              });
              // 提速档注入的窗口是本应用自己算出来的（inklingFastCtxSize），与服务端
              // 同源：报错窗口与它一致时不写回 SERVER_CTX_SIZE，避免把自己的档位
              // 固化成用户的显式设置（改了内存分档后设置就过期了）。
              const fastCtx = activeInklingFastCtx();
              const correction =
                fastCtx !== null && parsed !== null && parsed >= fastCtx * 0.95
                  ? null
                  : planWindowCorrection(parsed, contextWindowTokens());
              if (correction) {
                try {
                  updateSettings({ [correction.key]: String(correction.value) });
                  recordEvent({
                    conversationId,
                    messageId: assistantId,
                    kind: "status",
                    toolName: "compact",
                    output: `窗口自动校正：服务端实际窗口约 ${correction.value} tokens（此前按 ${contextWindowTokens()} 估算），已写回 ${correction.key}，压缩将按真实窗口重算。`,
                  });
                  logEvent({
                    level: "info",
                    source: "agent",
                    event: "agent.context.window_corrected",
                    message: `超窗报错解析出真实窗口 ${correction.value}，写入 ${correction.key}`,
                    detail: { conversationId, key: correction.key, value: correction.value, mode },
                  });
                } catch {
                  // 设置写失败不该阻断自愈重试，下一轮仍按压缩预算收紧。
                }
              }
            }
          // 预算决策走纯函数 decideRetryBudget（可单测）：超窗与瞬时错误独立计数，
          // 超窗不消耗 attempt——否则连续超窗 retryLimit 次后一次 503 就直接放弃整轮。
          const decision = decideRetryBudget({
            overflowHit,
            overflowRetries,
            maxOverflowRetries: MAX_OVERFLOW_RETRIES,
            attempt,
            retryLimit,
            // 意外中断（非用户停止的 aborted）按可恢复故障处理：消耗瞬时错误的重试
            // 预算续跑本轮；用户真按了停止时 stopped() 已经拦在前面。
            retryable: isRetryableTurnFailure(failed) || unexpectedAbort,
            stopped: stopped(),
            hopelessOverflow,
          });
          if (decision.action === "give_up") {
            // 只有"超窗预算耗尽"才落放弃日志；用户主动停止走安静退出。
            if (overflowHit && hopelessOverflow) {
              const realWindow = parsedOverflowWindow ?? 0;
              logEvent({
                level: "error",
                source: "agent",
                event: "agent.compact.overflow_hopeless",
                message: `服务端真实窗口 ${realWindow} tokens，装不下本模式的固定开销（系统提示 ${session.systemPromptTokens}），压缩救不回来，第一次超窗即放弃`,
                detail: {
                  conversationId,
                  realWindow,
                  systemPromptTokens: session.systemPromptTokens,
                  model: modelName,
                  mode,
                },
              });
              recordEvent({
                conversationId,
                messageId: assistantId,
                kind: "status",
                toolName: "compact",
                output:
                  `服务端实际窗口只有 ${realWindow} tokens，连本轮的系统提示都装不下——压缩历史救不回来，本轮直接停止。` +
                  `请检查推理服务器的 --ctx-size 设置（或是否被专属参数覆盖），把它调到 8K 以上再重试。`,
              });
              return;
            }
            if (overflowHit && overflowRetries >= MAX_OVERFLOW_RETRIES) {
              logEvent({
                level: "error",
                source: "agent",
                event: "agent.compact.overflow_exhausted",
                message: `上下文超窗重试已用尽（${MAX_OVERFLOW_RETRIES} 次），整轮放弃。连续溢出 ${contextOverflowCountOf(conversationId)} 次。`,
                detail: {
                  conversationId,
                  overflowRetries,
                  overflowCount: contextOverflowCountOf(conversationId),
                  model: modelName,
                  mode,
                },
              });
              recordEvent({
                conversationId,
                messageId: assistantId,
                kind: "status",
                toolName: "compact",
                output: `上下文超窗：已连续重试 ${MAX_OVERFLOW_RETRIES} 次仍放不进窗口，本轮放弃。建议减小上下文或换更大窗口的模型。`,
              });
            }
            return;
          }
          if (decision.action === "stop") return;
          overflowRetries = decision.overflowRetries;
          attempt = decision.attempt;
          /**
           * 失败那一轮流出去的半截正文收回来（成功回合说过的话留着）。
           * 还没发出去的增量缓冲也要丢掉：留着的话它会在重试成功之后才被 flush 出去，
           * 于是"半截旧文本 + 新回答"一起出现在同一个气泡里。
           * （已经流到界面的那几个字撤不回来 —— 收尾时 emitDone 会用最终正文整条覆盖。）
           */
          if (flushTimer) {
            clearTimeout(flushTimer);
            flushTimer = null;
          }
          pendingContent = "";
          pendingReasoning = "";
          // 失败那一步的正文同样作废：它已经被 fullText 回退掉了，落成事件就会让
          // 时间轴上多出一段正文里并不存在的话（尾巴切片也会因此对不上）。
          pendingStepText = "";
          fullText = committedText;
          reasoning = committedReasoning;
          const reason = failureReasonOf(failed);
          if (overflowHit) {
            const nth = rememberContextOverflow(conversationId);
            recordEvent({
              conversationId,
              messageId: assistantId,
              kind: "status",
              toolName: "compact",
              output:
                `上一轮请求因上下文超窗被服务端拒绝（${reason}）。` +
                `已收紧压缩预算，压缩后自动重发（超窗第 ${overflowRetries}/${MAX_OVERFLOW_RETRIES} 次）。`,
            });
            logEvent({
              level: "warn",
              source: "agent",
              event: "agent.compact.overflow_retry",
              message: `上下文超窗：收紧预算后自动重试（连续第 ${nth} 次溢出）`,
              detail: {
                conversationId,
                attempt,
                overflowRetries,
                overflowCount: nth,
                model: modelName,
                mode,
              },
            });
          } else {
            recordEvent({
              conversationId,
              messageId: assistantId,
              kind: "status",
              toolName: "retry",
              output: retryNoticeText({ attempt, max: retryLimit, reason }),
            });
            logEvent({
              level: "warn",
              source: "agent",
              event: "agent.turn.retry",
              message: `第 ${attempt}/${retryLimit} 次自动重试：${reason}`,
              detail: { conversationId, attempt, model: modelName, mode },
            });
          }
          // 内核要求 continue() 的最后一条是 user / toolResult，把失败的空壳摘掉。
          agent.state.messages = dropTrailingFailures(
            agent.state.messages as never[],
          ) as unknown as typeof agent.state.messages;
          // 超窗是确定性错误（重发同一个请求只会再被拒），退避没有意义 ——
          // 有意义的是 continue() 前的压缩；瞬时错误才需要等一等再发。
          if (!overflowHit) await sleepWithStop(conversationId, retryBackoffMs(attempt));
          // 退避期间用户按了停止：不再发下一次请求（否则"停止"看起来没生效）。
          if (stopped()) return;
        }
      };
      await runTurnWithRecovery();
    }
    // 模型循环结束：最后一段正文（收尾回答）也落成事件，时间轴到此完整。
    flushStepText();

    /**
     * 认领"被吞掉的"收尾状态。
     *
     * pi-agent-core 的契约是失败不抛异常：模型请求出错 / 被中断都会变成一条
     * stopReason=error|aborted 的助手消息，prompt() 照常返回（handleRunFailure）。
     * 也就是说一次失败的请求，从外面看和"答完了、只是什么都没说"完全一样 ——
     * 所以必须在回合结束时主动判一次，否则用户看到的就是「跑了一半、没有产出、
     * 也没有任何提示」，只会以为它卡住了。
     */
    // 代码兜底的最终答案（只读任务死循环时合成）：优先于「已停止」空壳。
    if (session.forcedFinalAnswer && !fullText.trim()) {
      fullText = session.forcedFinalAnswer;
    }
    const forcedAnswerUsed = !!session.forcedFinalAnswer && fullText.trim().length > 0;
    const outcome = forcedAnswerUsed
      ? ({ kind: "ok" } as const)
      : classifyTurnOutcome({
          // hook 拦下时这轮根本没发请求，别把上一次的 errorMessage 当成这轮的错误。
          errorMessage: hookBlockedReason ? undefined : session.agent.state.errorMessage,
          lastStopReason: hookBlockedReason ? undefined : lastAssistantStopReason(agent),
          hasText: fullText.trim().length > 0,
          reachedStepLimit: step >= maxSteps,
        });
    turnOutcome = outcome;
    const idleAbort = streamIdleAborts.get(conversationId);
    const isIdleAbort = idleAbort != null && Date.now() - idleAbort.at < 60_000;
    streamIdleAborts.delete(conversationId);
    if (outcome.kind === "aborted") {
      aborted = true;
      if (isIdleAbort) {
        // 超时不是用户按停止，给用户一句能据此行动的说明，而不是裸露的「已停止」。
        const minutes = Math.round(idleAbort.timeoutMs / 60_000);
        const detail =
          idleAbort.phase === "prefill"
            ? `本地模型首字超时：预填充 ${minutes} 分钟仍未产出。可缩短提示词 / 减少工具，或换更快的模型。`
            : `模型流式输出中断：${minutes} 分钟没有新内容。`;
        const notice = `_（${detail}）_`;
        fullText = fullText ? `${fullText}\n\n${notice}` : notice;
        turnOutcome = { kind: "aborted", detail };
        recordEvent({
          conversationId,
          messageId: assistantId,
          kind: "status",
          output: detail,
        });
      } else {
        fullText = fullText ? `${fullText}\n\n_（已停止）_` : "_（已停止）_";
        recordEvent({
          conversationId,
          messageId: assistantId,
          kind: "status",
          output: "本轮已被停止。",
        });
      }
    } else if (outcome.kind === "error") {
      // 401 / INVALID_TOKEN 检测：云端模型 token 过期时给出用户可操作的提示，
      // 而不是裸露的上游错误文本（"实时反思"会把它当成普通错误吞掉）。
      //
      // 注意：不能用 `invalid.*token` —— 它的 `.*` 会跨越任意字符，把本地模型
      // 上下文超窗等 400 错误里的 `invalid_request_error ... tokens` 误判成鉴权
      // 失效，进而弹出"登录已过期"，把用户引向云端登录（实际是超窗）。
      // 这里只允许 invalid/expired 与 token/key 之间有紧邻的少量修饰词。
      const isAuthError =
        /401|INVALID_TOKEN|invalid[_\s-]+(?:api[_\s-]+|access[_\s-]+)?token|token[_\s-]+(?:is[_\s-]+)?invalid|(?:invalid|expired|rejected)[_\s-]+api[_\s-]+key|api[_\s-]+key[_\s-]+(?:is[_\s-]+)?(?:invalid|expired)|unauthor/i.test(
          outcome.detail,
        );
      // 配额耗尽检测：配额错误不重试（见 agent-retry.ts），这里同样给出可操作提示，
      // 并把服务端给的重置时间带出来 —— 用户点了"继续"也不会通，得知道该等还是该换。
      const isQuotaError = isQuotaExhaustedFailure({
        role: "assistant",
        stopReason: "error",
        errorMessage: outcome.detail,
      });
      const quotaPeriod = /weekly/i.test(outcome.detail)
        ? "周"
        : /monthly/i.test(outcome.detail)
          ? "月"
          : "";
      const quotaReset = /reset\s+at\s+([0-9]{4}-[0-9]{2}-[0-9]{2}[^"'}]*)/i
        .exec(outcome.detail)?.[1]
        ?.trim();
      // 上下文超窗检测：自动压缩重试全部失败后整轮放弃，上游报错是裸 JSON
      // （llama.cpp 的 exceed_context_size_error）。与 401 / 配额一样翻译成
      // 「差多少 + 下一步怎么办」，原文仍完整落在下面的 app.log 里。
      const isOverflowError = isContextOverflowFailure({
        role: "assistant",
        stopReason: "error",
        errorMessage: outcome.detail,
      });
      // 运行期内存类硬失败（bad_alloc / 显存 OOM）翻成人话，不裸奔 C++ 异常原文
      //（实机现场："⚠ got exception: bad allocation"）。原文完整留在下面的日志里。
      const memoryNotice = friendlyInferenceError(outcome.detail);
      const userFacingDetail = isAuthError
        ? "登录已过期，请到设置 → 云端模型重新登录或刷新 API Key。"
        : isQuotaError
          ? `云端${quotaPeriod}配额已用完` +
            (quotaReset ? `，将于 ${quotaReset} 重置` : "") +
            "。可升级套餐、等待配额重置，或到设置 → 云端模型切换其他渠道 / 模型。"
          : isOverflowError
            ? contextOverflowNotice(outcome.detail)
            : (memoryNotice ?? outcome.detail);
      pushErrorDetail = userFacingDetail;
      recordEvent({
        conversationId,
        messageId: assistantId,
        kind: "error",
        output: userFacingDetail,
      });
      // 这一轮是"失败被编码成一条空助手消息"的形态（见 agent-outcome.ts），
      // 界面只有 ⚠️ 一行；把完整原因与模型信息落到统一日志，便于定位到具体后端。
      logEvent({
        level: "error",
        source: "agent",
        event: "agent.turn.error",
        message: outcome.detail,
        detail: {
          conversationId,
          model: modelName,
          mode,
          workspace,
          authError: isAuthError,
          quotaError: isQuotaError,
          overflowError: isOverflowError,
          memoryError: memoryNotice != null,
        },
      });
      fullText = fullText ? `${fullText}\n\n⚠️ ${userFacingDetail}` : `⚠️ ${userFacingDetail}`;
    } else if (outcome.kind === "empty") {
      // 空回合但已经拿到工具结果：弱模型常见的「读到了却写不出正文」。代码兜底合成
      // 一次答案，避免用户只看到「模型没给正文」的失败提示。
      let synthesizedEmptyAnswer: string | null = null;
      if (session.recentToolResults.length > 0 && !session.forcedFinalAnswer) {
        synthesizedEmptyAnswer = await synthesizeReadOnlyAnswer(session, conversationId);
      }
      if (synthesizedEmptyAnswer) {
        fullText = synthesizedEmptyAnswer;
        turnOutcome = { kind: "ok" };
        logEvent({
          level: "warn",
          source: "agent",
          event: "agent.force_answer.synthesized_from_empty",
          message: "模型空回合但已有工具结果：已代码兜底合成最终答案",
          detail: { conversationId, chars: synthesizedEmptyAnswer.length },
        });
      } else {
      // 模型这一轮什么都没答（没有正文，也没继续调工具）：补一句说明，
      // 否则界面上就是一个空白气泡 —— 用户看到的是"跑完了但没有结果"。
      // 自愈已经试过了（提醒过 emptyNudges 次），所以这里要写清"试过还是这样"，
      // 否则用户会以为应用没管。
      // 空回合有三种原因，按可操作性排序给提示：
      // ① 固定开销（系统提示 + 工具 schema）本身装不下——发送前就被拦，重试无意义；
      // ② 检测到死循环（如反复读同一文件）——给可操作交接而非笼统"模型问题"；
      // ③ 其余——模型/推理服务问题，建议重试。
      const blockedWindow = contextWindowTokens();
      const blockedTokens = session.systemPromptTokens + session.toolSchemaTokens;
      const blockedByStatic = staticOverheadBlocksCompaction({
        systemPromptTokens: session.systemPromptTokens,
        toolSchemaTokens: session.toolSchemaTokens,
        contextWindow: blockedWindow,
      });
      let loopHint = "";
      try {
        const loopSignal = session.doomLoop?.check?.();
        if (loopSignal?.loopKey) {
          loopHint =
            `检测到重复操作（${loopSignal.loopKey}）且没有进展，已停止以免继续撑满上下文。` +
            `建议把这个任务拆成更小的步骤，或换用上下文窗口更大的模型 / 引擎。`;
        }
      } catch {
        /* 拿不到循环状态就退回通用提示 */
      }
      const note = blockedByStatic
        ? `这个模型装不下 Agent 模式需要的工具清单，本轮没有发送。\n\n任选一个办法继续：\n\n- 换上下文更大的模型\n- 在设置里配置「工具路由模型」，只带用得上的工具\n- 切到 **Chat** 模式，无需工具清单`
        : loopHint
          ? loopHint
          : `模型（${modelName}）本轮没有给出正文，也没有再调用工具就结束了。` +
          (emptyNudges > 0
            ? `已经自动提醒它继续 ${emptyNudges} 次，仍然是空回合 —— 多半是模型 / 推理服务的问题（比如上下文被填满、对话模板不匹配）。`
            : "") +
          "可以直接重试，或在控制台确认推理服务 / 模型是否正常。";
      recordEvent({
        conversationId,
        messageId: assistantId,
        kind: "status",
        output: note,
      });
      logEvent({
        level: blockedByStatic ? "error" : "warn",
        source: "agent",
        event: blockedByStatic ? "agent.turn.static_blocked" : "agent.turn.empty",
        // 日志留给排查：写明两段开销的构成。用户看到的是上面那段人话（note）。
        message: blockedByStatic
          ? `固定开销 ${blockedTokens} tokens（系统提示 ${session.systemPromptTokens} + ` +
            `${session.toolCount} 个工具 ${session.toolSchemaTokens}）超窗口 ${blockedWindow} 的 90%，本轮未发送`
          : note,
        detail: {
          conversationId,
          model: modelName,
          mode,
          workspace,
          ...(blockedByStatic ? { staticTokens: blockedTokens, window: blockedWindow } : {}),
        },
      });
      fullText = `⚠️ ${note}`;
      }
    }

    if (step >= maxSteps) {
      recordEvent({
        conversationId,
        messageId: assistantId,
        kind: "status",
        output: `达到步数上限（${maxSteps} 步），已停止。可以继续追问让它接着做。`,
      });
    }

    /**
     * 记一条轨迹（技能提炼的原料）。
     *
     * 只记**有工具调用**的回合：纯问答没有"步骤"可言，抽象出来也教不了什么。
     * 失败回合照样记 —— 它们沉淀成反模式，价值不比成功轨迹低（见
     * agent-skill-mining.ts 的 extractAntiPatterns）。
     */
    if (toolNamesUsed.length > 0) {
      recordTrajectory({
        intentText: content,
        steps: toolNamesUsed,
        ok: outcome.kind === "ok",
        error: outcome.kind === "error" ? outcome.detail : undefined,
        conversationId,
      });
    }
    /**
     * 模块A/F：任务生命周期挂钩（Reflexion+ / GEA 式闭环）。
     *
     * 成功 → 标记同类反思已解决 + 提炼成功经验（跨会话复用）
     * 失败 → 触发反思生成（下次同类任务注入提醒）+ 惩罚匹配经验（坏经验自动淘汰）
     * 中止/空回合 → 不挂钩（用户主动停的不算失败；空回合多半是模型问题，反思无意义）
     * 两个模块内部都有 no_raise 契约 + AGENT_EVOLVE_MODE 开关检查，这里无需再包 try-catch。
     */
    if (outcome.kind === "ok") {
      // 整轮真正成功 → 解除本轮的溢出压力（锯齿自愈的下降沿）。
      // 不放在 turn_end：那里成功工具步骤夹在超窗重试之间，会误清导致预算回弹。
      clearContextOverflow(conversationId);
      markReflectionsResolved(content);
      if (toolNamesUsed.length > 0) {
        extractExperience({ intentText: content, toolSteps: toolNamesUsed, conversationId });
        // 维基验证：后续同类任务成功时给 trick 文档 verifiedCount +1（永不回滚）。
        verifyWikiOnSuccess(content);
      }
    } else if (outcome.kind === "error") {
      triggerReflection({
        intentText: content,
        failureKind: "tool_error",
        failureDetail: outcome.detail,
        conversationId,
      });
      penalizeExperience(content);
    }
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    diskFullFailure = isDiskFullError(e);
    aborted = !diskFullFailure && /abort/i.test(msg);
    turnOutcome = {
      kind: aborted ? "aborted" : "error",
      detail: diskFullFailure ? DISK_FULL_MESSAGE : msg,
    };
    if (diskFullFailure) {
      // recordEvent 自己也要写库：盘满时它会二次抛错，把收尾一起带走。
      // 只走日志 / 通知 / 强制运行态，chatDone(error) 在收尾里 flush 后推。
      notifyDiskFull(conversationId, e);
      fullText = fullText
        ? `${fullText}\n\n⚠️ ${DISK_FULL_MESSAGE}`
        : `⚠️ ${DISK_FULL_MESSAGE}`;
    } else if (!aborted) {
      recordEvent({ conversationId, messageId: assistantId, kind: "error", output: msg });
      // 推理服务器被内存看门狗卸载 / 崩溃时，fetch 报 ECONNREFUSED 或 "fetch failed"，
      // 裸露给用户不可读。检测到连接拒绝时给出明确中断原因。
      const serverStopped = /ECONNREFUSED|fetch failed|connect ECONNREFUSED/i.test(msg);
      const friendly = serverStopped
        ? "推理服务器已停止（可能因内存不足被自动卸载），运行中断。请重新加载模型后重试。"
        : msg;
      fullText = fullText ? `${fullText}\n\n⚠️ ${friendly}` : `⚠️ ${friendly}`;
    } else {
      fullText = fullText ? `${fullText}\n\n_（已停止）_` : "_（已停止）_";
    }
  } finally {
    unsubscribe();
    // 收尾前先把缓冲里的增量冲出去，避免 chatDone 先到、尾巴几个字后到。
    flushChunks();
    setAgentRunning(conversationId, false);
    activeMessageIds.delete(conversationId);
    activeTurnIds.delete(conversationId);
    stopRequests.delete(conversationId);
  }

  // 难度路由 restore 必须在 finally 里调：下面收尾代码的 DB 更新 / emitDone /
  // recordUsage 等任一同步调用抛异常时，restore 若不在 finally 就不会执行，
  // 模型配置会永久卡在难度路由切换后的状态。
  try {
    if (diskFullFailure) {
      // 这些 DB 写入注定失败，而且会把下面的 emitDone 挡在后面 —— 前端就
      // 永远卡在"处理中"。直接推错误终态并退出（finally 仍会恢复难度路由）。
      emitDone({
        conversationId,
        messageId: assistantId,
        content: fullText,
        error: DISK_FULL_MESSAGE,
        outcome: { kind: "error", detail: DISK_FULL_MESSAGE },
      });
      return { ok: false, error: DISK_FULL_MESSAGE };
    }
      // 阶段 1.5：把闸门强制产出的交接卡并入正文 —— 既落库也随 emitDone 推给前端。
      if (session.forcedHandoffCard) {
        // J1：max_tool_calls 达限时，用闸门可见的客观事件（本轮新落盘产物）判定结局。
        if (session.forcedHandoffCard.reasonCode === "max_tool_calls") {
          const evidence = findCompletionArtifact(listArtifacts(conversationId), turnWallStart);
          if (evidence) {
            session.forcedHandoffCard = {
              ...session.forcedHandoffCard,
              completionEvidence: evidence,
              completedAtLimit: true,
            };
          }
        }
        // F2（第十一批）：交接卡统一带上本次运行的工作区路径。
        session.forcedHandoffCard = {
          ...session.forcedHandoffCard,
          workspace: session.workspace,
        };
        fullText = composeAssistantTextWithHandoff(fullText, session.forcedHandoffCard);
        session.forcedHandoffCard = null; // 落库一次后清除，避免下一轮复用
      }
    db.update(messages)
      .set({ content: fullText, reasoning: reasoning || null, tokens: completionTokens || null })
      .where(eq(messages.id, assistantId))
      .run();
    db.update(conversations)
      .set({ updatedAt: Date.now() })
      .where(eq(conversations.id, conversationId))
      .run();

    recordUsage(modelName, promptTokens, completionTokens);
    // 校准样本：Agent 的实测输出是跨步累积 usage，估算口径同样是全文（正文+思考）
    // 累积折算 —— 两边对得上，比值才能反映 tokenizer 的真实差异。
    if (completionTokens > 0) {
      recordTokenCalibration(modelName, estimateTokens(fullText + reasoning), completionTokens);
    }
    const elapsedMs = Math.max(1, performance.now() - startedAt);
    const stats = computeTokenStats({
      // 输入 / 输出都是跨步累积的 usage 实测值；一次都没拿到（服务端没回 usage）
      // 就退回估算 —— 输出按已生成的正文与思考折算，来源字段如实标注。
      inputTokens: promptTokens || undefined,
      outputTokens: completionTokens || estimateTokens(fullText + reasoning),
      reasoningTokens: estimateTokens(reasoning),
      elapsedMs,
      ttftMs: firstTokenAt == null ? null : firstTokenAt - startedAt,
      generationMs: decodeMs || null,
      source:
        promptTokens > 0 && completionTokens > 0
          ? "usage"
          : promptTokens > 0
            ? "mixed"
            : "estimate",
      model: modelName,
      provider: getChatProviderLabel() ?? undefined,
      steps: step,
      toolCalls,
    });

    db.update(messages)
      .set({
        content: fullText,
        reasoning: reasoning || null,
        tokens: stats.tokens,
        stats: JSON.stringify(stats),
      })
      .where(eq(messages.id, assistantId))
      .run();

    emitStats({
      conversationId,
      messageId: assistantId,
      ...stats,
      context: contextUsage(conversationId, { systemPromptTokens: session.systemPromptTokens }),
    });
    emitDone({
      conversationId,
      messageId: assistantId,
      content: fullText,
      reasoning: reasoning || undefined,
      outcome: turnOutcome
        ? { kind: turnOutcome.kind, detail: pushErrorDetail ?? turnOutcome.detail }
        : { kind: "ok" },
    });

    // KB 答案归因校验（fire-and-forget）：本轮用过 knowledge_search 才校验，
    // 证据就是工具输出本身（见 knowledgeSearchEvidence 的口径说明）。
    // 中止 / 出错的回合不校验 —— 半截答案的"无据"多半是没说完，不是编的。
    if (
      toolNamesUsed.includes("knowledge_search") &&
      fullText.trim() &&
      (turnOutcome?.kind ?? "ok") === "ok" &&
      getSetting(KB_VERIFY_ENABLED_KEY) !== "0"
    ) {
      const evidenceParts = knowledgeSearchEvidence(conversationId, assistantId);
      const evidence = buildEvidenceText(
        evidenceParts,
        detectEvidenceBudget({ answerChars: fullText.length, partCount: evidenceParts.length }),
      );
      if (evidence.trim()) {
        void verifyAndStoreMessage({
          conversationId,
          messageId: assistantId,
          answer: fullText,
          evidence,
          apiRoot: Chat.openAiApiRoot(Chat.getChatBaseUrl()),
          model: getChatRequestModelId() ?? modelName,
        }).catch(() => {});
      }
    }

    // 落库本轮收尾状态 —— 这是「真实完成率」看板的数据源（见 agent-outcomes-db.ts）。
    // 不在这里判成功：pi-agent-core 把失败编码成一条空助手消息，turnOutcome 才是
    // 机器可读的「跑完」vs「真的办成了」。
    recordAgentOutcome({
      conversationId,
      turnId: assistantId,
      model: modelName,
      engine: getSetting("SERVER_MODE") === "local" ? getActiveInferenceEngine() : null,
      mode: getSetting("SERVER_MODE"),
      outcome: (turnOutcome?.kind ?? "ok") as "ok" | "empty" | "aborted" | "error",
      detail: turnOutcome?.detail ?? null,
      durationMs: Math.round(elapsedMs),
    });

    // 记忆巩固（fire-and-forget）：跑完的回合才有稳定轨迹可挖 —— 中止 / 出错 /
    // 空回合的轨迹是半截话，挖出来的记忆站不住。限频与护栏在模块内部，
    // 失败只落日志，绝不影响回合收尾。
    if ((turnOutcome?.kind ?? "ok") === "ok" && fullText.trim()) {
      void maybeConsolidateConversation({ conversationId, workspace }).catch(() => {});
    }

    opts.onTurnEnd?.(assistantId);

    // 通知中心：跑完的回合留一条，方便回看结果。
    //   - 无人值守（自动化 / `yanzhiti agent run`）：一律通知，那本来就没人在看；
    //   - 交互式：只在用户没看着这个会话时通知（窗口在后台 / 切到了别的会话/页面）——
    //     盯着界面看的时候再弹一条纯属噪音。判断依据是 webview 回传的 view-state。
    if (
      ViewState.shouldNotifyTurnEnd({ headless: opts.headless === true, conversationId }) &&
      shouldNotifyRunFinished(
        (turnOutcome ?? { kind: "ok" }) as TurnOutcome,
        opts.headless === true,
      )
    ) {
      const title = db
        .select({ title: conversations.title })
        .from(conversations)
        .where(eq(conversations.id, conversationId))
        .get()?.title;
      notify({
        kind: opts.headless === true ? "automation" : "run_finished",
        title:
          opts.headless === true ? `自动化跑完：${title ?? "任务"}` : `跑完了：${title ?? "会话"}`,
        body: (fullText || reasoning || "").replace(/\s+/g, " ").slice(0, 200),
        conversationId,
      });
    }

    /**
     * Goal 模式的账本：把这一轮的消耗记到目标上，并判断是否撞上预算。
     *
     * 只计 input + output，**不算 cacheRead**（见 `agent-goals.ts` 的口径说明）：
     * 缓存命中的那部分并没有真的重新送一遍上下文。
     * 时间也按"真正在跑的这段"算，用户去泡咖啡的时间不算进目标耗时。
     */
    if (mode === "goal" && getGoal(conversationId)) {
      const { exceededBudget, exceededKind } = addGoalUsage(conversationId, {
        tokens: promptTokens + completionTokens,
        seconds: elapsedMs / 1000,
        continuation: opts.goalContinuation === true,
      });
      if (exceededBudget) {
        const reason = exceededKind === "seconds" ? "已用满墙钟预算" : "已用满 token 预算";
        setGoalStatus(conversationId, "budget-limited", reason);
        recordEvent({
          conversationId,
          messageId: assistantId,
          kind: "status",
          toolName: "goal",
          output: `目标${reason}，停止自动推进。想接着跑就再发一条消息（会重新计数）。`,
        });
        // B2 Partial Scoring：记录部分产物作为自进化反思输入（fire-and-forget，不阻断收尾）
        void recordPartialScore(conversationId, workspace, reason).catch(() => {});
      }
    }

    // 运行中排队进来的消息：本次结束后自动接着跑（不递归等待，交给调用栈上层）。
    if (!aborted && !hookBlockedReason && pendingMessages.has(conversationId)) {
      void drainQueuedMessages(conversationId, workspace).catch(() => {
        // 排队消息失败不改变本轮结果，用户能在会话里看到错误轨迹
      });
    } else if (!aborted && !hookBlockedReason) {
      // 目标还开着就自己接着跑 —— 这条是 Goal 模式与 Agent 模式的**唯一实质差别**。
      void maybeContinueGoal({ conversationId, workspace, mode, headless: opts.headless }).catch(
        () => {},
      );
    }

    if (hookBlockedReason) {
      return { ok: false, error: hookBlockedReason };
    }
    return { ok: true };
  } catch (e) {
    // 收尾写库自身也可能撞上盘满（前面的 update 成功、后面的失败）。
    // 绝不能只 logEvent + 冒泡：那样前端不会收到 chatDone，继续显示运行中。
    if (!isDiskFullError(e)) throw e;
    notifyDiskFull(conversationId, e);
    emitDone({
      conversationId,
      messageId: assistantId,
      content: fullText,
      error: DISK_FULL_MESSAGE,
      outcome: { kind: "error", detail: DISK_FULL_MESSAGE },
    });
    return { ok: false, error: DISK_FULL_MESSAGE };
  } finally {
    endTrace(_trace, {
      status: hookBlockedReason
        ? "cancelled"
        : turnOutcome?.kind === "error"
          ? "error"
          : turnOutcome?.kind === "aborted"
            ? "cancelled"
            : "completed",
      error: hookBlockedReason ?? (turnOutcome?.kind === "error" ? turnOutcome.detail : undefined),
      tokenInput: promptTokens || undefined,
      tokenOutput: completionTokens || undefined,
    });
    if (_difficultyRestore) _difficultyRestore();
  }
}

/**
 * Goal 模式的自动续跑。
 *
 * 一个回合正常结束后，如果目标还开着（status=active）且当前就是 Goal 模式，
 * 就自己再开一轮 —— 内容是一条明确写着"上一步没做完、接着推进"的消息。
 *
 * 为什么不藏起来：这是**用户能看见的自主行为**。桌面应用里，用户滚回去应该能看懂
 * "它为什么自己又跑了一轮"；藏成看不见的注入，只会让人以为是 bug。所以它照样落库、
 * 照样出现在时间线里，只是开头就写明是系统自动继续。
 *
 * 三道刹车（任一生效就不续跑）：撞 token 预算、续跑轮数上限、用户按了停止（→ paused）。
 */
async function maybeContinueGoal(opts: {
  conversationId: number;
  workspace: string;
  mode: AgentMode;
  headless?: boolean;
}): Promise<void> {
  if (opts.mode !== "goal") return;
  if (isAgentRunning(opts.conversationId)) return;
  // 排队消息优先：用户刚说的话比"自己接着跑"重要，等它先跑完（它收尾时还会再判断一次）。
  if ((pendingMessages.get(opts.conversationId) ?? []).length > 0) return;
  const goal = getGoal(opts.conversationId);
  if (!goal || goal.status !== "active" || isTerminal(goal.status)) return;

  // 刹车之一：续跑轮数上限（不是所有部署都设了 token 预算，这个是永远存在的兜底）。
  if (goal.continuations >= maxGoalContinuations()) {
    setGoalStatus(opts.conversationId, "budget-limited", `已自动续跑 ${maxGoalContinuations()} 次`);
    recordEvent({
      conversationId: opts.conversationId,
      messageId: null,
      kind: "status",
      toolName: "goal",
      output: `目标已自动续跑 ${maxGoalContinuations()} 次，先停在这里。看进度决定要不要继续（再发一条消息即可）。`,
    });
    // B2 Partial Scoring：续跑上限也是 budget-limited，同样记录部分产物
    void recordPartialScore(opts.conversationId, opts.workspace, "续跑上限").catch(() => {});
    return;
  }

  // P2 轮次边界（约束 ii）：goal 续跑事件写于新 message 插入之前，必须预分配
  // 「下一轮」的 turn_id 并锚定它，否则会落到上一轮的 activeTurnId。用 db max+1
  // 预分配（此时上一轮事件已落库），再用 turnIdOverride 传给 runAgentTurn 复用同一号。
  const nextTurnSeq = nextTurnId(opts.conversationId);
  recordEvent({
    conversationId: opts.conversationId,
    messageId: null,
    kind: "status",
    toolName: "goal",
    output: `目标未完成，自动继续推进：${goal.objective}（第 ${goal.continuations + 1} 次续跑）`,
    turnId: toTurnIdValue(nextTurnSeq),
  });
  await runAgentTurn({
    conversationId: opts.conversationId,
    content: goalContinuationText(goal),
    workspace: opts.workspace,
    headless: opts.headless,
    goalContinuation: true,
    turnIdOverride: nextTurnSeq,
  });
}

/**
 * 运行中的跟进消息（对齐 OpenWork 的 queued messages / steer）：
 * - steer：立即插进当前这一轮，模型在下一个工具回合就能看到（打断它的既有计划）；
 * - queue：排在本次运行结束后作为新一轮的输入，逐条下发。
 * 两者都会先落库成 user 消息，保证历史与实时上下文一致。
 */
/** 排队项：content + 落库行 id。落库行带 queue_state='queued' 标记（内存队列的持久影子）。 */
type QueuedItem = { id: number; content: string };

const pendingMessages = new Map<number, QueuedItem[]>();

/** 执行 / 移除后把落库行的排队标记清掉：不带标的行 = 已处理，崩溃恢复不会碰它。 */
function clearQueueState(messageId: number): void {
  db.update(messages).set({ queueState: null }).where(eq(messages.id, messageId)).run();
}

export function listQueuedMessages(conversationId: number): QueuedItem[] {
  return [...(pendingMessages.get(conversationId) ?? [])];
}

export function clearQueuedMessages(conversationId: number): void {
  const queue = pendingMessages.get(conversationId);
  if (!queue) return;
  pendingMessages.delete(conversationId);
  // 停止 / 删会话取消排队时同步清标记：否则崩溃恢复会把用户明确取消的消息又捞回来。
  for (const item of queue) clearQueueState(item.id);
}

export function removeQueuedMessage(conversationId: number, id: number): QueuedItem[] {
  const queue = pendingMessages.get(conversationId) ?? [];
  const index = queue.findIndex((item) => item.id === id);
  if (index >= 0) {
    const [removed] = queue.splice(index, 1);
    if (removed) clearQueueState(removed.id);
    if (queue.length === 0) pendingMessages.delete(conversationId);
    else pendingMessages.set(conversationId, queue);
  }
  return [...queue];
}

/**
 * 用户在运行中继续发消息：
 * - 没在跑就当成普通回合直接跑（等价于 sendAgentMessage）；
 * - 在跑且 mode = "steer" → 立即插入当前运行的上下文；
 * - 在跑且 mode = "queue" → 排队，等本次运行结束再自动开一轮。
 */
export async function followUpAgentMessage(opts: {
  conversationId: number;
  content: string;
  mode?: "steer" | "queue";
  workspace?: string;
}): Promise<{ ok: boolean; queued: boolean; error?: string }> {
  const content = opts.content.trim();
  if (!content) return { ok: false, queued: false, error: "Empty message" };
  // 反思接缝：用户改写长期偏好的句子（"我现在吃辣了"）会触发记忆自我修正。fire-and-forget，不阻塞。
  void maybeReflect(content);

  if (!isAgentRunning(opts.conversationId)) {
    const result = await runAgentTurn({
      conversationId: opts.conversationId,
      content,
      workspace: opts.workspace,
    });
    return { ok: result.ok, queued: false, error: result.error };
  }

  const session = sessions.get(opts.conversationId);
  const mode = opts.mode ?? "queue";
  // 落库：实时上下文与历史都必须能看到这条消息。排队路径同时打 queue_state='queued'
  // 标记（内存队列的持久影子）—— 进程崩溃重启后 recoverQueuedMessages 据此恢复。
  const inserted = db
    .insert(messages)
    .values({
      conversationId: opts.conversationId,
      role: "user",
      content,
      queueState: mode === "queue" ? "queued" : undefined,
    })
    .returning()
    .get();
  db.update(conversations)
    .set({ updatedAt: Date.now() })
    .where(eq(conversations.id, opts.conversationId))
    .run();

  if (mode === "steer" && session) {
    session.agent.steer({
      role: "user",
      content: [{ type: "text" as const, text: content }],
      timestamp: Date.now(),
    } as AgentMessage);
    recordEvent({
      conversationId: opts.conversationId,
      messageId: currentMessageId(opts.conversationId),
      kind: "status",
      output: `已插话（本轮立即生效）：${content.slice(0, 120)}`,
    });
    return { ok: true, queued: false };
  }

  const queue = pendingMessages.get(opts.conversationId) ?? [];
  queue.push({ id: inserted.id, content });
  pendingMessages.set(opts.conversationId, queue);
  recordEvent({
    conversationId: opts.conversationId,
    messageId: currentMessageId(opts.conversationId),
    kind: "status",
    output: `已排队（本次运行结束后执行，第 ${queue.length} 条）：${content.slice(0, 120)}`,
  });
  return { ok: true, queued: true };
}

/** 本次运行结束后把排队的消息逐条跑掉（一条一轮，避免上下文互相干扰）。 */
/** 正在排空排队消息的会话：排空权独占，防并发 pop 丢消息（见 drainQueuedMessages）。 */
const draining = new Set<number>();

async function drainQueuedMessages(conversationId: number, workspace: string): Promise<void> {
  /**
   * 排空权独占。runAgentTurn 每轮结束看到"还有排队"就会再 fire 一个 drain（上方 4368），
   * 而这个循环自己也在 pop —— 队列 ≥2 条时会并发出多个排空者：pop 竞争之后，输家调
   * runAgentTurn 撞上入口守卫被拒，消息既没落库（insertUserMessage:false）也没执行，
   * 静默丢失。所以后来者直接退出，把后续交给已在跑的循环顺序处理。
   */
  if (draining.has(conversationId)) return;
  draining.add(conversationId);
  try {
    for (;;) {
      const queue = pendingMessages.get(conversationId);
      if (!queue || queue.length === 0) return;
      const next = queue[0]!;
      const rest = queue.slice(1);
      if (rest.length === 0) pendingMessages.delete(conversationId);
      else pendingMessages.set(conversationId, rest);
      // 出队即清标记：这轮已经在跑了，若进程此刻崩溃，它属于"中断的一轮"而不是
      // "还没排到的队列"——恢复逻辑不该把它再捞回来重跑一遍。
      clearQueueState(next.id);
      // 排队时 followUpAgentMessage 已经把这条 user 消息落库了（时间戳是排队的时刻）。
      // 这里必须关掉 runAgentTurn 的再插入，否则同一句话会存两条、界面上出现两个气泡。
      const result = await runAgentTurn({
        conversationId,
        content: next.content,
        workspace,
        insertUserMessage: false,
      });
      if (!result.ok) {
        // 失败不丢消息：塞回队首。守卫 / hook 拦截发生在这条消息落库之前（排队路径
        // 不再落库），直接 return 就是静默丢。留在队列里排队面板可见，等下一轮结束
        // 再次尝试排空。
        const requeue = pendingMessages.get(conversationId) ?? [];
        requeue.unshift(next);
        pendingMessages.set(conversationId, requeue);
        db.update(messages).set({ queueState: "queued" }).where(eq(messages.id, next.id)).run();
        recordEvent({
          conversationId,
          messageId: currentMessageId(conversationId),
          kind: "status",
          toolName: "queue",
          output: `排队消息执行失败（${result.error ?? "未知原因"}），已放回队列首位稍后重试。`,
        });
        return;
      }
    }
  } finally {
    draining.delete(conversationId);
  }
}

/**
 * 排队面板的「立即执行」，按落库行 id 寻址（不按下标：队列在轮询窗口内可能变化，
 * 下标会错位指向别的消息）：
 * - 空闲 = 直接把这条排队消息开一轮（内容已落库，关闭再插入，否则出现重复气泡）；
 * - 运行中 = 转插话（打断当前计划，内容同样已在库，不重复落库）。
 * 一处收口两种状态，替代旧面板"先 steer 再 remove"的两步流 —— 那条路径空闲时会
 * 经 runAgentTurn 再插一次 user 消息，和排队时落库的行重复。
 */
export async function runQueuedAgentMessage(opts: {
  conversationId: number;
  id: number;
}): Promise<{ ok: boolean; error?: string }> {
  const queue = pendingMessages.get(opts.conversationId) ?? [];
  const index = queue.findIndex((item) => item.id === opts.id);
  if (index < 0) return { ok: false, error: "Queued message not found" };
  const item = queue[index]!;
  queue.splice(index, 1);
  if (queue.length === 0) pendingMessages.delete(opts.conversationId);
  else pendingMessages.set(opts.conversationId, queue);
  clearQueueState(item.id);

  const session = sessions.get(opts.conversationId);
  if (isAgentRunning(opts.conversationId) && session) {
    session.agent.steer({
      role: "user",
      content: [{ type: "text" as const, text: item.content }],
      timestamp: Date.now(),
    } as AgentMessage);
    recordEvent({
      conversationId: opts.conversationId,
      messageId: currentMessageId(opts.conversationId),
      kind: "status",
      output: `已插话（本轮立即生效）：${item.content.slice(0, 120)}`,
    });
    return { ok: true };
  }

  return runAgentTurn({
    conversationId: opts.conversationId,
    content: item.content,
    insertUserMessage: false,
  });
}

/**
 * 崩溃恢复：把上次退出时还在排队（queue_state='queued'）的消息装回内存队列。
 *
 * 排队落库时打标（followUpAgentMessage），被 pop 执行 / 用户移除 / 停止取消时清标
 * —— 启动时仍带标的就是"进了队列但从未执行"的孤儿。只恢复、不自动执行：Agent 会
 * 动工作区文件，重启后未经用户确认就自动开跑属于意外自主行为；恢复进队列后由
 * 排队面板展示，用户点「立即执行」或发新消息（本轮结束自动排空）即送达。
 */
export function recoverQueuedMessages(): void {
  const orphans = db
    .select({ id: messages.id, conversationId: messages.conversationId, content: messages.content })
    .from(messages)
    .where(eq(messages.queueState, "queued"))
    .orderBy(messages.id)
    .all();
  if (orphans.length === 0) return;
  const byConversation = new Map<number, QueuedItem[]>();
  for (const row of orphans) {
    const list = byConversation.get(row.conversationId) ?? [];
    list.push({ id: row.id, content: row.content });
    byConversation.set(row.conversationId, list);
  }
  for (const [conversationId, items] of byConversation) {
    pendingMessages.set(conversationId, items);
    recordEvent({
      conversationId,
      messageId: null,
      kind: "status",
      output: `应用重启：${items.length} 条排队消息已恢复，可在排队面板执行，或发新消息后自动接续执行`,
    });
  }
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.queue.recovered",
    message: `崩溃恢复：${orphans.length} 条排队消息装回内存队列（${byConversation.size} 个会话）`,
  });
}

/** 中断当前运行（UI 的"停止"按钮）。 */
export function stopAgentRun(conversationId: number): { ok: boolean } {
  // 2026-11-16 B3：用户主动停止此前只进会话事件表，app.log 是盲区 —— 事后无法从
  // 日志区分"用户停的"还是"模型自己停的"（现场：会话49 压缩后 0/3 停手）。落一条
  // 明确日志，含是否有运行中会话，供 triage 直接判定。
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.run.stop_requested",
    message: `收到用户停止请求（conversationId=${conversationId}）`,
    detail: { conversationId, hadRunningSession: sessions.has(conversationId) },
  });
  /**
   * 用户按了停止 = 不想让它继续。Goal 模式必须跟着停 —— 否则松手之后它自己又跑起来，
   * 那是最让人意外的一种行为。改成 paused（不是 dropped）：用户下次说话时自动恢复。
   */
  const goal = getGoal(conversationId);
  if (goal && goal.status === "active") {
    setGoalStatus(conversationId, "paused", "用户中断了本轮，目标暂停");
    recordEvent({
      conversationId,
      messageId: currentMessageId(conversationId),
      kind: "status",
      toolName: "goal",
      output: "已按停止：目标暂停自动推进。想继续时再发一条消息即可恢复。",
    });
  }
  // 正在等用户确认的生图弹窗先收尾，否则工具会一直挂到超时。
  cancelMediaSetup();
  // 挂起的授权 / 提问也要收尾：否则 abort 后工具还停在 await 上。
  cancelPendingForConversation(conversationId);
  // 停止 = 连排队中的后续消息一起取消，否则用户以为停了它又自己跑起来。
  clearQueuedMessages(conversationId);
  /**
   * 也给自愈循环留个标记：内核的 abort 只能打断"正在跑的那一轮"，
   * 而失败重发发生在两轮之间（退避等待里）—— 没有这条，用户按了停止
   * 它还会再发一次请求，看起来就是"停止没用"。
   */
  stopRequests.add(conversationId);
  const session = sessions.get(conversationId);
  if (!session) {
    // 没有可中止的会话：多半是早退回合，后端从没登记运行态，正常收尾路径不会推
    // running=false。这里主动把权威终态推给所有窗口，前端才能清掉卡住的运行态，
    // 停止按钮才"有反应"（否则 ok:false 什么都不推，界面一直显示运行中）。
    forceNotifyRunStateStopped(conversationId);
    return { ok: false };
  }
  try {
    session.agent.abort();
    return { ok: true };
  } catch {
    // abort 后收尾路径仍会推终态；这里兜一条，避免极端情况下前端漏收。
    forceNotifyRunStateStopped(conversationId);
    return { ok: false };
  }
}

/** 中断所有正在运行的 Agent 回合（账号切换收尾用）。返回被中断的回合数。 */
export function stopAllAgentRuns(): number {
  let count = 0;
  for (const conversationId of sessions.keys()) {
    const session = sessions.get(conversationId);
    if (!session) continue;
    try {
      session.agent.abort();
      count++;
    } catch {
      // ignore
    }
  }
  return count;
}

export function getAgentRunState(conversationId: number): AgentRunState {
  return {
    conversationId,
    running: running.has(conversationId),
    mode: getAgentMode(),
    workspace: getAgentWorkspace(),
  };
}

export interface ScaffoldStatus {
  modelTier: ModelTier;
  modules: {
    doomLoop: {
      mode: "off" | "shadow" | "on";
      stepCount: number;
      tokenCount: number;
      elapsedMs: number;
      interrupted: boolean;
    };
    verifyGate: {
      mode: "off" | "shadow" | "on";
      verifyCalled: boolean;
      verifyFailCount: number;
      blockedCount: number;
      bypassed: boolean;
      shadowStats: { structuralTriggered: number; keywordTriggered: number; mismatch: number };
    };
    goalAnchor: {
      mode: "off" | "shadow" | "on";
      hasGoal: boolean;
      stepCount: number;
      anchorInjectedCount: number;
      lastInjectStep: number;
    };
    bm25: { mode: "off" | "shadow" | "on" };
    promptTrim: { mode: "off" | "on" };
    toolDesc: { mode: "off" | "on" };
  };
}

export function getScaffoldStatus(conversationId: number): ScaffoldStatus | null {
  const session = sessions.get(conversationId);
  if (!session) return null;
  const dl = session.doomLoop.snapshot();
  const vg = session.verifyGate.snapshot();
  const ga = session.goalAnchor.snapshot();
  return {
    modelTier: detectModelTier(),
    modules: {
      doomLoop: { mode: doomLoopMode(), ...dl },
      verifyGate: { mode: verifyGateMode(), ...vg },
      goalAnchor: {
        mode: goalAnchorMode(),
        hasGoal: !!ga.goal,
        stepCount: ga.stepCount,
        anchorInjectedCount: ga.anchorInjectedCount,
        lastInjectStep: ga.lastInjectStep,
      },
      bm25: { mode: bm25ContextMode() },
      promptTrim: { mode: promptTrimMode() },
      toolDesc: { mode: toolDescMode() },
    },
  };
}

/**
 * 重新运行最后一条回答：删掉它及其之后的消息与轨迹，再用同样的上文跑一次。
 */
export async function regenerateAgentMessage(
  conversationId: number,
  messageId: number,
): Promise<{ ok: boolean; error?: string }> {
  const target = db.select().from(messages).where(eq(messages.id, messageId)).get();
  if (!target || target.role !== "assistant") return { ok: false, error: "Message not found" };

  const history = getHistory(conversationId);
  const context = history.filter((m) => m.id < messageId);
  const lastUser = [...context].reverse().find((m) => m.role === "user");
  if (!lastUser) return { ok: false, error: "Nothing to regenerate" };

  for (const m of history) {
    if (m.id >= messageId) {
      db.delete(agentEvents).where(eq(agentEvents.messageId, m.id)).run();
      Chat.deleteMessage(conversationId, m.id);
    }
  }
  // 丢弃旧实例，避免残留的工具调用轨迹影响新一轮。
  resetAgentSession(conversationId);

  return runAgentTurn({ conversationId, content: lastUser.content });
}

