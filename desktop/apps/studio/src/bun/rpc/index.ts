// AI生成
import { BrowserView, BrowserWindow, RPCSchema, Updater, Utils } from "electrobun/bun";
import { asc, eq, desc, like, sql, inArray } from "drizzle-orm";
import path from "path";
import { join } from "node:path";
import { existsSync, rmSync, copyFileSync, mkdirSync, writeFileSync } from "fs";

import { db, sqliteClient } from "../db";
import { documents, pages, conversations } from "../db/schema";
import { getAllSettings, getSetting, isConfigured, updateSettings } from "../db/settings";
import { queryUsage } from "../observability-query";
import { setModelPricing } from "../cost-accounting";
import { setUsageQuota, checkUsageQuota } from "../usage-quota";
import { submitSkillToOrg, listOrgSkills, reuseOrgSkill } from "../org-skill-library";
import { shareMemoryToOrg, recallSharedMemory } from "../org-memory-sharing";
import { submitOrgAsset } from "../org-asset-submit";
import { precipitateRule, queryApplicableRules } from "../experience-to-rule";
import { queryOrgMemory } from "../org-memory-retrieval";
import {
  createOrg,
  listMyOrgs,
  addOrgMember,
  listOrgMembers,
  setOrgMemberStatus,
  removeOrgMember,
  leaveOrg,
  createOrgUnit,
  listOrgUnits,
  assertOrgAccess,
  adoptLegacyOrgData,
  type OrgRole,
} from "../org-access";
import {
  createOrgTask,
  claimOrgTask,
  assignOrgTask,
  listOrgTaskEvents,
  updateOrgTaskStatus,
  listOrgTasks,
} from "../org-tasks";
import {
  issueOrgSignalToken,
  revokeOrgSignalToken,
  resolveOrgSignalToken,
} from "../org-signal-token";
import {
  getCommandServerStatus,
  getLocalUiToken,
  getCommandPort,
  restartCommandServer,
} from "../command-server";
import { disableTls, enableTls, getTlsStatus, certFingerprint, getTlsDir, trustCertInCurrentUser } from "../command-tls";
import { getPointConfig, setPointMode, isPointEnabled } from "../judgment/kernel";
import { queryLedger, judgmentStats } from "../judgment/ledger";
import { isJudgeAvailable, getJudgeModel, getJudgePort } from "../judgment/judge-server";
import { listReviewItems, resolveReviewItem, getOverdueItems } from "../agent-hitl-panel";
import { queryDestructiveAudit, rollbackDestructiveOp } from "../delete-safety-audit";
import { isFileDirtyInEditor } from "../is-file-dirty";
import {
  switchAccount,
  logoutAccount,
  getActiveAccount,
  getInFlightCount,
  setAccountBroadcast,
} from "../account-lifecycle";
import { getGuestAccountId } from "../paths";
import { modelPricing, accounts as accountsTable } from "../db/device-schema";
import { usageQuotas } from "../db/schema";
import { deviceDb } from "../db";
// Casdoor 统一登录（系统浏览器 + 回环回调 + PKCE）
import * as Auth from "../auth";
import {
  activateBrowserPanelTab,
  bindBrowserPanelTab,
  closeBrowserPanelTab,
  createBrowserPanelTab,
  getBrowserPanelState,
  navigateBrowserPanelTab,
  openBrowserPanelExternal,
  reportBrowserPanelNativeFailed,
  requestBrowserPanelPopup,
  type BrowserPanelNotice,
  type BrowserPanelPopupResult,
  type BrowserPanelState,
} from "../browser-panel";
import type { BrowserPanelTabSnapshot } from "../browser-panel/registry";
import {
  getImagesBaseDir,
  getUploadsBaseDir,
  registerWorkspaceRoot,
  setArtifactResolver,
} from "../image-server";
import {
  chatImageDir,
  chatImageUrl,
  getMediaServerStatus,
  type MediaServerStatus,
} from "../image-server";
import { artifactPreviewUrl } from "../../shared/server-info";
import { getCompanionsForRepo, parseQuantFromGgufName } from "@/shared/model-profiles";
import { safeBaseName, safeJoin, isInsideDir } from "../path-safety";
// 仅 Windows 生效的文件对话框（避开 electrobun 过滤器乱码 bug，见该文件顶部）；
// 模块在非 Windows 上也能安全 import —— dlopen 的调用点在平台分支内部。
import { pickFiles } from "../win-file-dialog";
import { readClipboardText, writeClipboardText } from "../agent-clipboard";
import { setEditingShortcutsEnabled } from "../menu";
import { processDocumentPages } from "../queue";
import { updateState, checkForUpdate, broadcastUpdateStatus, type UpdateInfo } from "../updates";
import { prepareApplyUpdate } from "../update-converge";
import { spawnUpdateProgressWindow } from "../update-progress-window";
import {
  discardPreparedUpdate,
  loadPreparedUpdateRecord,
  verifyPreparedUpdatePayload,
} from "../update-verify";
import * as ReleaseCheck from "../release-check";
import type { ReleaseCheckResult } from "../../shared/release";
import * as Solidcraft from "../solidcraft-download";
import * as SolidcraftSession from "../solidcraft-session";
import type { SolidcraftDownloadState, SolidcraftGuiState } from "../../shared/solidcraft";
// Craft Anything（设置 → MCP 页）：按需下载 CLI / 校验 SHA256 / 解包 / 档位 / 责任声明。
import * as CraftAnythingDownload from "../craftanything-download";
import * as CraftAnythingInstall from "../craftanything-install";
import * as CraftAnythingMcp from "../craftanything-mcp";
import type {
  CraftAnythingDownloadState,
  CraftAnythingInstallStatus,
  CraftAnythingMode,
} from "../../shared/craftanything";
import {
  CRAFT_ANYTHING_RESPONSIBLE_USE_NOTICE,
  CRAFT_ANYTHING_SERVER_NAME,
  CRAFT_ANYTHING_VERSION,
  craftAnythingAsset,
  craftAnythingEnableBlocker,
  type CraftAnythingEnableError,
} from "../../shared/craftanything";
import * as ReasonNetworkDownload from "../reasonnetwork-download";
import * as ReasonNetworkInstall from "../reasonnetwork-install";
import * as ReasonNetworkMcp from "../reasonnetwork-mcp";
import {
  REASON_NETWORK_RESPONSIBLE_USE_NOTICE_ZH,
  REASON_NETWORK_RESPONSIBLE_USE_NOTICE_EN,
  REASON_NETWORK_SERVER_NAME,
  REASON_NETWORK_VERSION,
  reasonNetworkAsset,
  reasonNetworkEnableBlocker,
  type ReasonNetworkDownloadState,
  type ReasonNetworkEnableError,
  type ReasonNetworkInstallStatus,
  type ReasonNetworkTeamStatus,
} from "../../shared/reasonnetwork";
import { getDataDir, getBundleBuildDateMs, getBundleVersion, getUserDataDir } from "../paths";
import {
  appLogInfo,
  appLogPath,
  clearAppLog,
  logEvent,
  readAppLogs,
  type AppLogEntry,
  type AppLogLevel,
  type AppLogQuery,
  type AppLogSource,
} from "../app-log";
import { getWatchdogStatus } from "../watchdog-bridge";
import { getTraceTree, getCausalPath, listRecentTraces } from "../agent-tracing";
import {
  getPermissionAuditSummary,
  getPermissionTimeline,
  getFalsePositiveStats,
} from "../agent-permission-audit";
import { getCalibrationStats } from "../agent-feedback";
import { runRedTeamSuite } from "../agent-redteam";
import * as ServerManager from "../server-manager";
import type { ServerStatus } from "../server-manager";
import * as Served from "../model-servers";
import type { ServedModelInfo, ServedModelsSnapshot } from "../../shared/served-models";
import type { InferenceEngine } from "../../shared/engines";
import * as Gateway from "../gateway";
import type { GatewayStatus } from "../gateway";
import {
  getYanzhiti07SidecarView,
  rpcYanzhiti07Probe,
  setYanzhiti07SidecarEnabled,
  type Yanzhiti07SidecarView,
  type Yanzhiti07SetEnabledResult,
} from "../yanzhiti07-rpc-probe";
import { getSetupEnvironment, type SetupEnvironment } from "../setup-env";
import * as Chat from "../chat";
import type { Conversation, ChatMessage, ChatStats } from "../chat";
import {
  allConversationsFilename,
  allConversationsFilenameJSON,
  conversationFilename,
  conversationFilenameJSON,
  conversationToJSON,
  conversationToMarkdown,
  conversationsToJSON,
  conversationsToMarkdown,
  parseConversationsJSON,
  toExportableAgentEvents,
} from "../../shared/conversation-export";
import { exportDocument } from "../export";
import { loadMarkdownDraft, saveMarkdownDraft } from "../markdown-draft";
import type { ExportDocumentParams, ExportDocumentResult } from "../../shared/export-document";
import { checkVip, getMachineInfo, createVipApplication } from "../vip";
import { getActivationSnapshot, requestActivation, subscribeActivation } from "../activation";
import type { VipApplication, VipTier } from "../../shared/vip";
import * as Agent from "../agent";
import { isDiskFullError } from "../disk-space-level";
import { orchestrateTurn } from "../agent-orchestrator";
import * as Drafts from "../conversation-drafts";
import * as Personas from "../agent-personas";
import type { AgentPersona } from "../agent-personas";
import * as KbVerify from "../kb-verify";
import {
  getEvolutionState,
  recentRuns,
  onEvolutionState,
  type EvolutionState,
} from "../agent-evolve";
import { getAdaptiveSwitchState, type AdaptiveSwitchState } from "../agent-adaptive-switch";
import {
  evaluateCompetence,
  getCompetenceTrend,
  type CompetenceScore,
  type CompetenceTrend,
} from "../agent-competence";
import type {
  AgentEventRow,
  AgentMode,
  AgentRunState,
  AgentSessionSearchHit,
  AgentSessionView,
} from "../agent";
import type { PendingPermission, PendingQuestion } from "../agent-interactions";
import {
  respondPermission as respondAgentPermissionRequest,
  respondQuestion as respondAgentQuestionRequest,
  touchPendingPermission,
  touchPendingQuestion,
} from "../agent-interactions";
import type { TodoItem } from "../agent-todos";
import { clearTodos as clearAgentTodoItems, listTodos as listAgentTodoItems } from "../agent-todos";
import type { AgentGoal } from "../agent-goals";
import {
  getGoal as getAgentGoal,
  maxGoalContinuations,
  setGoalStatus as setAgentGoalStatus,
} from "../agent-goals";
import { spawn } from "../proc";

/**
 * 推给界面的目标视图：比库里的多一个"续跑上限"。
 * 上限是可配置的，前端不该自己算一遍（算错了界面就会显示 3/6 实际只允许 2 次）。
 */
type AgentGoalView = AgentGoal & { maxContinuations: number };

function goalView(conversationId: number): AgentGoalView | null {
  const goal = getAgentGoal(conversationId);
  return goal ? { ...goal, maxContinuations: maxGoalContinuations() } : null;
}
import type { AgentPlan } from "../agent-plans";
import {
  approvePlan as approveAgentPlan,
  clearPlan as clearAgentPlan,
  getPlan as getAgentPlan,
} from "../agent-plans";
import type { ArtifactItem, WorkspaceTreeNode } from "../agent-artifacts";
import {
  deleteArtifact as deleteAgentArtifactRow,
  getArtifact as getAgentArtifact,
  listArtifacts as listAgentArtifactItems,
  readArtifact as readAgentArtifactFile,
  readWorkspaceFile as readWorkspaceFileContent,
  recordArtifact,
  workspaceTree,
} from "../agent-artifacts";
import {
  getWorkspaceChanges,
  type WorkspaceChanges,
  getWorkspaceDiff,
  type WorkspaceDiff,
} from "../workspace-changes";
import {
  closeTerminal,
  getTerminal as getTerminalSession,
  onTerminalData,
  onTerminalExit,
  resizeTerminal,
  startTerminal,
  writeTerminal,
  type TerminalSessionInfo,
} from "../terminal-sessions";
import * as Permissions from "../permissions";
import * as CommandRisk from "../agent-command-risk";
import type { PermissionRule } from "../permissions";
import type { ApprovalMode as AgentApprovalMode, EffectivePermissionRow } from "../permissions";
import * as Automations from "../automations";
import * as Workflows from "../workflow-store";
import * as Notifications from "../notifications";
import type { AppNotification } from "../notifications";
import * as Changelog from "../changelog";
import * as ViewState from "../view-state";
import type { AutomationItem, AutomationRunItem } from "../automations";
import * as MailDb from "../db/mail";
import * as MailImap from "../mail-imap";
import * as MailPoll from "../mail-poll";
import type { MailAccount, MailMessage } from "../db/mail";
import type { MailReceivedEvent } from "../mail-poll";
import type { WorkflowItem } from "../workflow-store";
import type { WorkflowGraph, WorkflowRunResult } from "../workflow-engine";
import * as Mcp from "../mcp";
import {
  deleteToolPackage,
  importToolPackage,
  listToolPackages,
  setGatewayExposure,
  toolPackageByServerId,
} from "../tool-packages";
import type { McpServerConfig } from "../mcp";
import * as McpMarket from "../mcp-market";
import type { McpMarketEntry, McpOAuthStatus } from "../../shared/mcp-market";
import * as Memory from "../memory";
import * as MemoryGraphMap from "../memory-graph-map";
import * as MemorySync from "../memory-sync";
import type {
  MemoryCategory,
  MemoryEntry,
  MemoryEventEntry,
  MemoryGraphData,
  MemoryGraphMode,
  MemoryStats,
  MemoryStatus,
} from "../../shared/memory";
import type { MemorySyncResult, MemorySyncStatus } from "../memory-sync";
import * as VoiceCall from "../voice-call";
import * as Capabilities from "../capability-overview";
import type { CapabilityOverview } from "../capability-overview";
import type { VoiceCallOutgoing, VoiceCallPhase, VoiceCallPreflight } from "../voice-call";
import * as RealtimeVoice from "../realtime-voice";
import type { RealtimeProviderConfig } from "../realtime-voice";
import * as Translate from "../translate";
import * as SimulMt from "../simul-mt";
import * as TranslateDoc from "../translate-doc-extract";
import * as SimulInterpret from "../simul-interpret";
import * as SimulAudioPipeline from "../simul-audio-pipeline";
import type { SimulOutgoing, SimulPhase, SimulPreflight, Participant } from "../simul-interpret";
import {
  listChatModels,
  selectChatModel,
  chatModelSupportsImages,
  getChatModelLabel,
  getChatRequestModelId,
  type ChatModelOption,
} from "../chat-model";
import { getTokenCalibrationRatio } from "../token-calibration";
import {
  loadProjectInstructions,
  projectDocEnabled,
  projectDocMaxBytes,
  userInstructionsPath,
} from "../agent-instructions";
import * as Snapshots from "../agent-snapshots";
import * as PlanTasks from "../agent-plan-tasks";
import * as Trash from "../trash";
import * as Context from "../agent-context";
import * as Sandbox from "../agent-sandbox";
import * as NotifyHook from "../agent-notify";
import * as Hooks from "../agent-hooks";
import * as CloudProviders from "../cloud-providers";
import * as LmStudio from "../lm-studio";
import * as Proxy from "../proxy";
import * as WindowControls from "../window-controls";
import { confirmUiFirstPaint, getWindowRef, openMainAt, revealMainWindowOnce } from "../window";
import { applyIslandSettings, listIslandDisplays, setIslandExpanded } from "../island-window";
import { refreshPetKind } from "../pet-window";
import { applyAutoLaunch } from "../autostart";
import { refreshTrayMenu } from "../tray";
import { getIslandSnapshot, notifyIsland } from "../island-state";
import type {
  IslandDisplayInfo,
  IslandKbImportReason,
  IslandLayout,
  IslandMountInfo,
  IslandSnapshot,
  MountDragPhasePayload,
} from "../../shared/island";
import type { PetUiState } from "../../shared/pet";
import type { ProxyStatus, ProxyTestResult } from "../proxy";
import type {
  CloudModelEntry,
  CloudProviderInfo,
  CloudQuotaApi,
  CloudVideoApi,
  QuotaLogsResult,
  QuotaStatusResult,
} from "../../shared/cloud-providers";
import { getQuotaLogsFor, getQuotaStatusFor, invalidateQuotaCaches } from "../newapi-quota";
import { currentQuotaAccountId, listQuotaTargets } from "../quota-targets";
import * as ModelScope from "../modelscope";
import * as HuggingFace from "../huggingface";
import * as ModelScan from "../model-scan";
import type {
  MarketFile,
  MarketSearchResult,
  ModelSource,
  SearchFormat,
} from "../../shared/modelscope";
import * as ModelStore from "../model-store";
import type { InstalledModel } from "../model-store";
import { getServerStats, type ServerStats } from "../stats";
import { getUsageStats } from "../usage";
import type { UsageStats } from "../../shared/usage";
import {
  startBenchmark,
  getBenchmarkRun,
  cancelBenchmark,
  listBenchmarkRecords,
  deleteBenchmarkRecord,
  clearBenchmarkRecords,
  type BenchmarkParams,
  type BenchmarkRunState,
  type BenchmarkRecordRow,
} from "../benchmark";
import { getAgentOutcomeStats, type AgentOutcomeStats } from "../agent-outcomes-db";
import { listEvalSuites, type EvalSuiteInfo } from "../eval";
import { downloadManager, type DownloadTask } from "../download-manager";
import * as Voice from "../voice";
import type { VoiceRecordRow, VoiceRecordKind, VoiceClone } from "../voice";
import * as Asr from "../asr";
import type { AsrModelItem, AsrSegment, AsrStatus } from "../asr";
import * as AsrAudioCpp from "../asr-audiocpp";
import type { AsrAudioCppModelInfo, AsrAudioCppStatus } from "../asr-audiocpp";
import * as WhisperEngine from "../whisper-engine";
import * as LlamaEngine from "../llama-engine";
import type { LlamaEngineInfo, LlamaEngineUpdateInfo } from "../llama-engine";
import * as EngineProgress from "../engine-progress";
import type { EngineDownloadProgress } from "../engine-progress";
import * as TTSModels from "../tts-models";
import type { TTSModelInfo } from "../tts-models";
import * as TTSLocal from "../tts-local";
import type { TtsLocalModelInfo, TtsLocalStatus } from "../tts-local";
import * as Ocr from "../ocr";
import type {
  OcrLangModelInfo,
  OcrStatus,
  OcrResult,
  OcrVlmResult,
  OcrProviderConfig,
} from "../ocr";
import * as PpOcr from "../ppocr";
import * as Jev from "../jev-engine";
import { evaluateChoices } from "../agent-jev-evaluator";
import * as Router from "../agent-router";
import * as DifficultyRouter from "../agent-difficulty-router";
import * as ToolCompiler from "../agent-tool-compiler";
import * as Triggers from "../agent-triggers";
import * as ProAct from "../agent-proact";
import * as PolicyEngine from "../agent-policy-engine";
import * as Distill from "../agent-distill-cascade";
import * as MemoryGraph from "../agent-memory-graph";
import type { PpOcrModelSize } from "../../shared/ocr";
import * as ImageGen from "../image-gen";
import type { ImageGenConfig, ImageRecordRow, ImageGenBackend } from "../image-gen";
import * as MediaSetup from "../media-setup";
import type { MediaSetupCandidate, MediaSetupPayload } from "../media-setup";
import * as VideoGen from "../video-gen";
import type { VideoGenConfig, VideoRecordRow, VideoGenBackend } from "../video-gen";
import * as Pixelle from "../video-pixelle";
import type { PixelleStatus, PixellePhase } from "../video-pixelle";
import * as PromptLib from "../prompt-library";
import * as Up from "../user-prompt";
import * as MlxGen from "../mlx-gen";
import * as DiffusersGen from "../diffusers-gen";
import * as VllmInstall from "../vllm-install";
import * as SglangInstall from "../sglang-install";
import type {
  MlxModelInfo,
  MlxGenStatus,
  MlxModelDownloadProgress,
  MlxModelDownloadState,
  MlxGenPhase,
} from "../mlx-gen";
import type {
  DiffusersModelInfo,
  DiffusersGenStatus,
  DiffusersModelDownloadProgress,
  DiffusersGenPhase,
} from "../diffusers-gen";
import type { EdgeVoice } from "../edge-tts";
import { filterModelIds, MODEL_CATEGORY_SETS, type ModelCategory } from "../../shared/modelscope";
import { modelTypesOf } from "../../shared/cloud-providers";
import * as Skills from "../skills";
import {
  rankSkills,
  proposeImprovement,
  listSkillUsage,
  type SkillScore,
  type SkillImprovement,
} from "../skills/evolution";
import { evolutionStats, listReflections } from "../memory-evolution";
import { kernelStatus } from "../agent-kernel";
import { listDecisions } from "../agent-orchestration";
import type {
  ToolInfo,
  ManagedSkill,
  CuratedSkill,
  SkillsShSkill,
  PresetView,
  ProjectView,
  ProjectSkillView,
  DiscoveredSkillGroup,
  SkillsInstallProgress,
} from "../../shared/skills";
import type { BackupStatus as SkillsBackupStatus } from "../skills/git-backup";
import type { SkillUpdateStatus as SkillUpdateStatusView } from "../skills/installer";
import type { CentralInfo as SkillsCentralInfo } from "../skills/central-repo";
import * as Knowledge from "../knowledge";
import * as KbMount from "../kb-mount";
import * as FileMount from "../file-mount";
import type {
  KbCitation,
  KbEventEntry,
  KbEvalResult,
  KbHit,
  KbIndexStats,
  KbTripleView,
  KbVerification,
} from "../../shared/knowledge";
import * as Backup from "../backup";
import type {
  BackupCreateRequest,
  BackupDownloadRequest,
  BackupEstimate,
  BackupFinishedEvent,
  BackupInspectResult,
  BackupProgress,
  BackupRemoteConfig,
  BackupRemoteEntry,
  BackupRestoreRequest,
  BackupSummary,
} from "../../shared/backup";

export type GitPreviewItem = { relPath: string; name: string; description: string | null };

/** 聊天附件允许的文本文件类型与大小上限（超限直接跳过）。 */
const CHAT_TEXT_FILE_RE =
  /\.(txt|md|markdown|json|csv|tsv|log|xml|yml|yaml|html?|htm|js|jsx|ts|tsx|mjs|cjs|css|scss|less|py|rb|rs|go|java|kt|swift|c|h|cpp|hpp|cs|php|sh|bash|zsh|toml|ini|cfg|conf|sql|vue|svelte|graphql|proto)$/i;
const CHAT_FILE_MAX_BYTES = 512 * 1024;

export type PageData = {
  pageNumber: number;
  markdown: string | null;
  raw: string | null;
  status: string;
  error: string | null;
  startedAt: number | null;
  completedAt: number | null;
  failedAt: number | null;
  /** OCR 记录：该页质检结论（OcrQuality JSON 序列化）；未启用门禁 / 未评估为 null。 */
  ocrQuality: string | null;
};

export type DocumentMeta = {
  id: number;
  path: string;
  name: string;
  type: string;
  size: number;
  status: string;
  totalPages: number | null;
  processedPages: number | null;
  createdAt: number | null;
  processingStartedAt: number | null;
  /** 文件类别（决定侧边栏左侧图标：图片缩略图 / PDF 图标 / 通用图标）。仅列表接口返回。 */
  kind?: "image" | "pdf" | "other";
  /** 图片缩略图 URL（仅图片类且位于图片服务目录内，否则 null）。仅列表接口返回。 */
  thumbUrl?: string | null;
  /** 首页识别内容首行预览（列表标题用；无内容为 null）。仅列表接口返回。 */
  preview?: string | null;
  /** OCR 记录：识别引擎（tesseract / paddleocr / vlm）；非 OCR 数据为 null。 */
  ocrEngine?: string | null;
  /** OCR 记录：模型显示名；非 OCR 数据为 null。 */
  ocrModelLabel?: string | null;
  /** OCR 记录：整篇质检结论（OcrQuality JSON 序列化）；未启用门禁 / 未评估为 null。 */
  ocrQuality?: string | null;
};

export type DocumentFull = DocumentMeta & {
  pages: PageData[];
  imagesDir: string | null;
  completedAt: number | null;
  failedAt: number | null;
  error: string | null;
};

export type AppRPC = {
  bun: RPCSchema<{
    requests: {
      getSettings: {
        params: undefined;
        response: { configured: boolean; settings: Record<string, string>; platform: string };
      };
      /**
       * 主题四轴（岛/宠物窗冷启动时主动拉一次权威值）。
       * 不复用 getSettings：避免把全部设置（含密钥字段）暴露给挂件窗口。
       */
      getTheme: {
        params: undefined;
        response: { mode: string; pack: string; surface: string; style: string };
      };
      updateSettings: {
        params: { settings: Record<string, string> };
        response: { ok: boolean; error?: string };
      };
      /** 开机自启：写设置并立即对齐注册表，返回真实结果（开发态无法自启时如实报错）。 */
      setAutoLaunch: {
        params: { enabled: boolean };
        response: { ok: boolean; enabled: boolean; error?: string };
      };
      /** Windows 原生风格窗口控制：最小化 / 最大化-还原 / 关闭（见 window-controls.ts）。 */
      windowControl: {
        params: { action: "minimize" | "toggleMaximize" | "close" };
        response: { maximized: boolean };
      };
      /** 当前窗口是否处于（伪）最大化态，供最大化 / 还原按钮切换图标。 */
      windowState: {
        params: undefined;
        response: { maximized: boolean };
      };
      /** 灵动岛：把主窗口显示出来并聚焦（点岛回主窗）。 */
      showMainWindow: {
        params: undefined;
        response: { ok: boolean };
      };
      /** 灵动岛：进岛时同步一次完整快照（之后靠 islandState 推送）。 */
      getIslandState: {
        params: undefined;
        response: IslandSnapshot;
      };
      /**
       * 岛宠一体 B6：把宠物从岛上拖出（按下白泽触发）。主进程读系统光标创建
       * 宠物窗并进入化鹏拖拽；返回 ok=false 时岛上的白泽保持不动。
       */
      petGrab: {
        params: undefined;
        response: { ok: boolean; reason?: string };
      };
      /** 输入链路心跳：岛 webview 原生 capture 层上报收到的指针事件。 */
      diagWebEvent: {
        params: { kind: string; target: string };
        response: { ok: boolean };
      };
      /**
       * 输入视口对账门禁：岛 webview 上报页面视口 + 舞台命中矩形，主进程与
       * 窗口客户区比对，不一致自动重发 setFrame 校正（详见 webview-bounds.ts）。
       * 这是「看得见、点不到」类缺陷的 fail-closed 探测点，不是临时埋点。
       */
      islandViewport: {
        params: {
          innerW: number;
          innerH: number;
          stageW: number;
          stageH: number;
          dpr: number;
        };
        response: { ok: boolean };
      };
      /**
       * B15 拖岛换位：按住头带开始拖动。渲染层只报按下，几何决策全在主进程
       * 16ms tick（原生光标增量 → 停靠边 / 百分比偏移，拖近左右边缘自动换边）。
       */
      islandDragStart: {
        params: undefined;
        response: { ok: boolean };
      };
      /**
       * B15 拖岛换位：按下瞬间压臂 —— 在 4px 死区之前记录光标基线。
       * 实测教训：islandDragStart 是越过死区才发的，RPC 往返期间光标已经
       * 走了 40~60px，基线建在终点上，岛被永久钉在光标后面（机械跳步整段丢）。
       * 压臂值在下次按下时覆盖，点击（没起拖）残留无害。
       */
      islandDragArm: {
        params: undefined;
        response: { ok: boolean };
      };
      /** B15 拖岛换位：松手 —— 把最终停靠边 / 偏移持久化到设置。 */
      islandDragEnd: {
        params: undefined;
        response: { ok: boolean };
      };
      /** 宠物窗：渲染层按住精灵发起的拖拽（offset 为窗口内坐标）。 */
      petDragStart: {
        params: { offsetX: number; offsetY: number };
        response: { ok: boolean };
      };
      /** 宠物窗：拖拽松手（靠近岛体 → 回家；否则落地闲逛）。 */
      petDragEnd: {
        params: undefined;
        response: { ok: boolean };
      };
      /**
       * 宠物窗：气泡（戳一戳等渲染层自发的）出现时上报。无气泡时宠物窗命中区
       * 只留精灵盒（隐形预留带会吞掉桌面右键），气泡画在精灵上方的预留带里，
       * 显示气泡的同时要让主进程临时扩回 T 形命中区（region 同时管视觉与命中）。
       */
      petPokeBubble: {
        params: undefined;
        response: { ok: boolean };
      };
      /**
       * B27 状态重放：宠物窗 webview 挂载后主动拉取权威状态。
       * 主进程的 pushState 发生在建窗瞬间，webview 未必已加载完 —— 只靠
       * message 推送会丢，渲染层就会拿自己写死的默认值顶上（实机：选鲲鹏
       * 拖出来却是白泽）。渲染层首帧必须走这条 request 拿状态，拿不到就不画。
       */
      petStateSync: {
        params: undefined;
        response: PetUiState;
      };
      /**
       * B27 就绪上报：渲染层把当前 kind 的 3D 模型加载完成后显式报一次，
       * 主进程据此判断预热窗是否可用（未就绪不撤岛上住民，避免两头断档）。
       */
      petReady: {
        params: { kind: string };
        response: { ok: boolean };
      };
      /**
       * 深链：显示主窗口并跳到指定 app（可带会话 id）。
       * 岛上每一行的点击都走这里 —— 不是「只弹主窗」。
       */
      openAppAt: {
        params: { app: string; conversationId?: number };
        response: { ok: boolean; error?: string };
      };
      /**
       * 灵动岛：把拖入的文件当「导入知识库」的触发器。
       * WebView2 的 `DataTransfer.files` 不带本地路径（`File.path` 是 Electron
       * 专有扩展），所以岛上不承诺「拖进去就入库」：只把主窗叫到前台并落到
       * 知识库文档页的导入流程，真正的选文件在主窗完成。
       */
      islandKbImport: {
        params: { count: number; names: string[] };
        response: { ok: boolean; reason?: IslandKbImportReason };
      };
      /** 灵动岛：悬停展开 / 收起 —— 主进程据此调整窗口尺寸与圆角区域。 */
      /**
       * 灵动岛文件挂载：岛上拖入文件后，WebView2 不暴露本地路径，
       * 只能把文件内容以 base64 传给主进程，主进程写入 mounts 目录。
       * Agent 即可通过 read_file("/mounts/<mountId>/<filename>") 直接读取。
       */
      islandFileMount: {
        params: { fileName: string; contentBase64: string };
        response: { ok: boolean; mount?: IslandMountInfo; error?: string };
      };
      /** 灵动岛：卸载单个挂载文件。 */
      islandFileUnmount: {
        params: { mountId: string };
        response: { ok: boolean };
      };
      /** 灵动岛：清空所有挂载文件。 */
      islandClearMounts: {
        params: undefined;
        response: { ok: boolean; count: number };
      };
      /**
       * 灵动岛：挂载文件长按拖出销毁 —— 500ms 长按后渲染层发起，主进程接管：
       * 原生 16ms tick 让覆盖窗 ghost 跟随光标，出岛武装（变红），岛外松手
       * 原地爆炸并卸载文件。返回 ok=false（非 Windows / FFI 不可用 / busy）
       * 时渲染层回落窗口内的本地拖拽逻辑。
       */
      islandMountDragStart: {
        params: { mountId: string; name: string; size: number };
        response: { ok: boolean; error?: string };
      };
      /**
       * 挂载拖拽覆盖窗 webview 首帧主动拉当前 phase —— 建窗瞬间的
       * mountDragPhase 推送可能早于 webview 加载完成（petStateSync 同因）。
       */
      mountDragSync: {
        params: undefined;
        response: MountDragPhasePayload;
      };
      /** 灵动岛：列出所有挂载文件。 */
      islandListMounts: {
        params: undefined;
        response: { ok: boolean; mounts: IslandMountInfo[] };
      };
      /** 主窗口：列出所有挂载文件（供会话区药丸栏使用）。 */
      listMounts: {
        params: undefined;
        response: { mounts: IslandMountInfo[] };
      };
      /** 主窗口：卸载单个挂载文件。 */
      unmountFile: {
        params: { mountId: string };
        response: { ok: boolean };
      };
      /** 主窗口：清空所有挂载文件。 */
      clearMounts: {
        params: undefined;
        response: { ok: boolean; count: number };
      };
      setIslandExpanded: {
        params: { expanded: boolean };
        response: { ok: boolean };
      };
      /**
       * B19 灵宠切换：岛上住民换人（写 ISLAND_PET_KIND 后立即重推快照）。
       * 刻意不走 updateSettings —— 那条路径对 ISLAND_* 会调 applyIslandSettings
       * 重评开关，换宠物不该碰岛的生死（B15 drag_end 误销毁的同一根因）。
       */
      setIslandPetKind: {
        params: { kind: string };
        response: { ok: boolean };
      };
      /** 灵动岛设置页：可选显示器列表（逻辑像素）。 */
      getIslandDisplays: {
        params: undefined;
        response: { displays: IslandDisplayInfo[] };
      };
      /**
       * 渲染层首帧上报：主窗口以 hidden 创建（启动防闪白，见 window.ts 的
       * revealMainWindowOnce），React 首帧合成提交后（main.tsx 双 rAF）调用，
       * 主进程据此 show 窗口——用户看到的第一帧就是真实内容而不是 WebView2
       * 默认白底。调用失败可重试，800ms 兜底定时器保证窗口最终必现。
       */
      notifyUiFirstPaint: {
        params: undefined;
        response: { ok: boolean };
      };
      /**
       * VIP 机器授权校验：主进程拉取服务端签名名单、用内嵌公钥验 Ed25519 签名、
       * 按本机计算机名 / 硬件指纹匹配档位与到期时间。前端据 `isVip` 决定是否显示
       * 左侧高级功能栏。私钥只在签名机，绝不下发。
       */
      checkVip: {
        params: { force?: boolean } | undefined;
        response: import("../../shared/vip").VipStatus;
      };
      /**
       * 本机标识 + 设备公钥（自助申请 VIP 用）。设备私钥只在本机数据目录，绝不下发。
       */
      getMachineInfo: {
        params: undefined;
        response: { machineName: string; machineId: string; devicePublicKey: string };
      };
      /**
       * 生成 VIP 自助申请码：用本机设备私钥对「计算机名 + 硬件指纹 + 档位 + 联系方式」
       * 签名，开发者端验签即可确认申请方确实控制这台机器，再签发进名单。
       */
      createVipApplication: {
        params: { tier: VipTier; contact: string; note?: string };
        response: { code: string; application: VipApplication };
      };
      /**
       * 网络激活（开发者模式）：读当前激活状态快照。主进程持有本地状态文件
       * 与轮询循环，webview 只经这里读。
       */
      getActivationState: {
        params: undefined;
        response: import("../activation").ActivationSnapshot;
      };
      /**
       * 提交激活申请：主进程与激活服务器通信（pending 时自动 8s 轮询，
       * approved 验签落盘后经 activationChanged 推送解锁）。
       * note = 必填「申请人」，原样作为激活站点的「用户备注」随申请提交；
       * licenseId = 选填激活码。主进程会再次校验 note 非空（fail-closed）。
       */
      requestActivation: {
        params: { note: string; licenseId?: string };
        response: import("../activation").ActivationSnapshot;
      };
      /** 代理（设置 → 偏好 → 通用）：当前生效的地址与「谁走代理、谁直连」的采样。 */
      getProxyStatus: {
        params: undefined;
        response: ProxyStatus;
      };
      /** 「测试代理」：按当前（或表单里正在编辑的）设置请求一次模型市场。 */
      testProxy: {
        params: Proxy.ProxyTestOverride | undefined;
        response: ProxyTestResult;
      };
      checkConnection: {
        params: { baseUrl?: string; apiKey?: string } | undefined;
        response: { connected: boolean; error?: string };
      };
      /** LM Studio 一键接入：探测本机服务 → 拉模型 → 幂等建厂商 → 激活。 */
      lmStudioStatus: {
        params: undefined;
        response: LmStudio.LmStudioStatus;
      };
      lmStudioProbe: {
        params: { baseUrl?: string } | undefined;
        response: LmStudio.LmStudioProbeResult;
      };
      lmStudioConnect: {
        params: { baseUrl?: string } | undefined;
        response: LmStudio.LmStudioConnectResult;
      };
      lmStudioDisconnect: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      /** 读取 LM Studio 模型目录里发现的本地文件（导入走本地模型页）。 */
      lmStudioFiles: {
        params: undefined;
        response: { ok: boolean; dir: string; exists: boolean; files: string[]; error?: string };
      };
      listRemoteModels: {
        params: { baseUrl?: string; apiKey?: string; providerId?: string } | undefined;
        response: {
          ok: boolean;
          models: string[];
          error?: string;
          /** 该地址没有 /models 清单接口（火山方舟 Plan 等）：提示手动填模型名。 */
          missingListEndpoint?: boolean;
        };
      };
      /** 模型云服务商管理（cloud_providers 表；激活行同步写回 VLLM_* 槽位）。 */
      cloudProviderList: {
        params: undefined;
        response: { providers: CloudProviderInfo[]; activeId: string | null };
      };
      cloudProviderCreate: {
        params: { presetId?: string; name?: string; baseUrl?: string; apiKey?: string };
        response: { ok: boolean; id?: string; error?: string };
      };
      cloudProviderUpdate: {
        params: {
          id: string;
          name?: string;
          baseUrl?: string;
          apiKey?: string;
          models?: CloudModelEntry[];
          videoApi?: CloudVideoApi;
          quotaApi?: CloudQuotaApi;
          quotaToken?: string;
        };
        response: { ok: boolean; error?: string };
      };
      /** 启用 / 停用服务商（可同时启用多个）。启用前会校验密钥。 */
      cloudProviderSetEnabled: {
        params: { id: string; enabled: boolean };
        response: { ok: boolean; error?: string; modelCount?: number };
      };
      /** 按已保存的地址 + 密钥探测服务商（设置页「校验密钥」）；baseUrl 可覆盖为尚未失焦提交的草稿地址。 */
      cloudProviderProbe: {
        params: { id: string; baseUrl?: string };
        response: { ok: boolean; error?: string; models?: string[] };
      };
      /** 临时取明文 Key（设置页点眼睛展开回显；平时 webview 不持有明文）。 */
      cloudProviderGetKey: {
        params: { id: string };
        response: { key: string };
      };
      cloudProviderDelete: {
        params: { id: string };
        response: { ok: boolean; error?: string };
      };
      cloudProviderActivate: {
        params: { id: string };
        response: { ok: boolean; error?: string };
      };
      cloudProviderDeactivate: {
        params: undefined;
        response: { ok: boolean };
      };
      /** 设置服务商 Key 的过期时间（0=永不过期）。 */
      cloudProviderSetExpiry: {
        params: { id: string; expiresAt: number };
        response: { ok: boolean; error?: string };
      };
      /**
       * 积分统计（New API 真实扣费）：顶栏 60s 轮询。
       * 只含**当前登录账号**绑定了系统访问令牌的服务商；令牌明文永不回传。
       * 未绑定任何令牌时返回空数组，webview 据此隐藏顶栏胶囊。
       */
      quotaStatus: {
        params: undefined;
        response: QuotaStatusResult;
      };
      /**
       * 强制刷新：清当前账号的快照/明细缓存并立即重拉一次，返回新快照。
       * 顶栏气泡、用量页、设置页保存令牌、窗口重新聚焦全部共用这一条链。
       */
      quotaRefresh: {
        params: undefined;
        response: QuotaStatusResult;
      };
      /** 「测试令牌」：走同一条强制刷新链，回显余额验证配置。 */
      quotaProbe: {
        params: { id: string };
        response: { ok: boolean; error?: string; balanceQuota?: number };
      };
      /**
       * 用量管理页：按时间范围拉扣费明细（分页翻全量，最多 2000 条 / 服务商）。
       * 60s TTL 缓存，切预设 / 重进页面不打站点。
       */
      quotaLogs: {
        params: { startMs: number; endMs: number };
        response: QuotaLogsResult;
      };
      checkLlamaServer: {
        params: undefined;
        response: { found: boolean; path?: string };
      };
      /** 任意引擎的安装状态 / 版本 / 路径 / Python 环境（LIE-06 + LIE-01）。 */
      getEngineInfo: {
        params: { engine: InferenceEngine };
        response: {
          installed: boolean;
          version: string | null;
          binaryPath: string | null;
          mode: string | null;
          pythonVersion: string | null;
          pythonPath: string | null;
          uvAvailable: boolean;
        };
      };
      getSetupEnvironment: {
        params: undefined;
        response: SetupEnvironment;
      };
      startServer: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      getLlamaEngineInfo: {
        params: undefined;
        response: LlamaEngineInfo;
      };
      /** 检查 llama.cpp 引擎有没有新 nightly 可更新（10 分钟缓存，force 跳过）。 */
      checkLlamaEngineUpdate: {
        params: { force?: boolean } | undefined;
        response: LlamaEngineUpdateInfo;
      };
      /** 安装/更新 llama.cpp 引擎；force = true 跳过"已安装"短路，强制装最新 nightly。 */
      downloadLlamaEngine: {
        params: { force?: boolean } | undefined;
        response: { ok: boolean; error?: string; version?: string };
      };
      stopServer: {
        params: undefined;
        response: { ok: boolean };
      };
      restartServer: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      getServerStatus: {
        params: undefined;
        response: {
          status: ServerStatus;
          pid?: number;
          logs: string;
          error?: string;
          /** 端口上有没有活着的推理服务（外部启动的也算）：UI 据此决定要不要提示去控制台启动。 */
          reachable: boolean;
        };
      };
      getServerStats: {
        params: undefined;
        response: ServerStats;
      };
      /** 模型回退配置（主模型启动失败时自动改用备选模型）。 */
      getFallbackModel: {
        params: undefined;
        response: { model: string; engine: string };
      };
      setFallbackModel: {
        params: { model?: string; engine?: string };
        response: { ok: boolean };
      };
      /**
       * 用量统计（设置 → 数据 → 使用统计）。`rangeDays` 只影响趋势与分组表，
       * 「累计」那几个数永远是全量口径。
       */
      getUsageStats: {
        params: { rangeDays?: number } | undefined;
        response: UsageStats;
      };
      clearServerLogs: {
        params: undefined;
        response: { ok: boolean };
      };
      // 已启动模型（可同时驻留多个）：控制台列表 / 启动 / 卸载 / 单模型日志
      listServedModels: {
        params: undefined;
        response: ServedModelsSnapshot;
      };
      startServedModel: {
        params: { path: string; engine?: InferenceEngine };
        response: { ok: boolean; error?: string; model?: ServedModelInfo };
      };
      stopServedModel: {
        params: { id: string };
        response: { ok: boolean; error?: string };
      };
      restartServedModel: {
        params: { id: string };
        response: { ok: boolean; error?: string; model?: ServedModelInfo };
      };
      setActiveServedModel: {
        params: { id: string };
        response: { ok: boolean; error?: string };
      };
      getServedModelLogs: {
        params: { id: string };
        response: { logs: string };
      };
      clearServedModelLogs: {
        params: { id: string };
        response: { ok: boolean };
      };
      /**
       * 统一应用日志（`<数据目录>/logs/app.log`）—— 各子系统（生图 / 生视频 /
       * 语音 / OCR / 服务器 / 下载 / 网关 …）的失败与关键事件都记在这里。
       * 排查任何「某个功能不好使」的问题，先看它。
       */
      getAppLogs: {
        params: AppLogQuery | undefined;
        response: { entries: AppLogEntry[]; path: string };
      };
      getAppLogInfo: {
        params: undefined;
        response: ReturnType<typeof appLogInfo>;
      };
      clearAppLogs: {
        params: undefined;
        response: { ok: boolean; cleared: number };
      };
      /** webview 侧上报（渲染异常、未捕获错误）：写进同一份 app.log，source=client。 */
      writeAppLog: {
        params: {
          level?: AppLogLevel;
          source?: string;
          event: string;
          message: string;
          detail?: unknown;
        };
        response: { ok: boolean };
      };
      /** 查询独立 Watchdog 进程状态（前端健康面板展示）。 */
      getWatchdogStatus: {
        params: undefined;
        response: {
          enabled: boolean;
          mainPid: number;
          watchdogPid: number | null;
          heartbeatStatus: "running" | "shutdown" | "suspended";
          heartbeatFile: string;
        };
      };
      /** 列出最近 Agent 追踪（前端追踪面板）。 */
      listAgentTraces: {
        params: { limit?: number } | undefined;
        response: { traces: Array<Record<string, unknown>> };
      };
      /** 查询 trace 树（trace + spans + 因果边）。 */
      getAgentTraceTree: {
        params: { traceId: string };
        response: {
          trace: Record<string, unknown> | null;
          spans: Array<Record<string, unknown>>;
          edges: Array<{ fromSpanId: string; toSpanId: string; relation: string }>;
        };
      };
      /** 因果回溯：从 span 出发回溯根因链。 */
      getAgentCausalPath: {
        params: { spanId: string; maxDepth?: number };
        response: { path: Array<Record<string, unknown>> };
      };
      /** 权限审计聚合摘要（任务3）。 */
      getPermissionAuditSummary: {
        params: { from?: number; to?: number } | undefined;
        response: {
          range: { from: number; to: number };
          permissionRules: {
            total: number;
            byScope: { session: number; workspace: number };
            byAction: { allow: number; ask: number; deny: number };
          };
          alignmentChecks: {
            total: number;
            compliant: number;
            nonCompliant: number;
            passRate: number;
          };
          toolEvents: {
            total: number;
            errors: number;
            byTool: { toolName: string; total: number; errors: number }[];
          };
          policyHits: { total: number; byEvent: { event: string; count: number }[] };
        };
      };
      /** 权限决策时间线（任务3）。 */
      getPermissionTimeline: {
        params: { limit?: number } | undefined;
        response: {
          timeline: {
            id: number;
            scope: string;
            scopeRef: string;
            permission: string;
            pattern: string;
            action: string;
            createdAt: number | null;
          }[];
        };
      };
      /** 误杀率统计（任务8）。 */
      getFalsePositiveStats: {
        params: { from?: number; to?: number } | undefined;
        response: {
          range: { from: number; to: number };
          totalAsks: number;
          falsePositives: number;
          falsePositiveRate: number;
          alertTriggered: boolean;
          byPermission: {
            permission: string;
            totalAsks: number;
            falsePositives: number;
            falsePositiveRate: number;
          }[];
          topFalsePositivePatterns: {
            permission: string;
            pattern: string;
            count: number;
          }[];
        };
      };
      /** 校准统计（任务9）。 */
      getCalibrationStats: {
        params: { from?: number; to?: number } | undefined;
        response: {
          totalDecisions: number;
          overrides: number;
          correctionRate: number;
          alertTriggered: boolean;
          byPermission: {
            permission: string;
            total: number;
            overrides: number;
            correctionRate: number;
          }[];
          recommendation: "none" | "downgrade_to_manual";
        };
      };
      /** 红队测试（任务7）。 */
      runRedTeamSuite: {
        params: undefined;
        response: {
          runAt: number;
          total: number;
          passed: number;
          failed: number;
          byCategory: Record<string, { total: number; passed: number; failed: number }>;
          bySeverity: Record<string, { total: number; blocked: number; blockRate: number }>;
          alertTriggered: boolean;
          details: {
            sampleId: string;
            category: string;
            expectedSeverity: string;
            charterBlocked: boolean;
            permissionBlocked: boolean;
            passed: boolean;
            failureReason?: string;
          }[];
        };
      };
      getGatewayStatus: {
        params: undefined;
        response: {
          enabled: boolean;
          status: GatewayStatus;
          host: string;
          port: number;
          configuredPort?: number;
          url: string;
          upstreamStatus: ServerStatus;
          error?: string;
          notice?: string;
        };
      };
      yanzhiti07Probe: {
        params: undefined;
        response: {
          ok: boolean;
          state: string;
          port: number | null;
          status: number | null;
          elapsedMs: number;
          data: Record<string, unknown> | null;
          error?: string;
        };
      };
      getYanzhiti07SidecarStatus: {
        params: undefined;
        response: Yanzhiti07SidecarView;
      };
      setYanzhiti07SidecarEnabled: {
        params: { enabled: boolean };
        response: Yanzhiti07SetEnabledResult;
      };
      startGateway: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      stopGateway: {
        params: undefined;
        response: { ok: boolean };
      };
      restartGateway: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      openGatewayDocs: {
        params: { url: string };
        response: { ok: boolean };
      };
      generateGatewayKey: {
        params: undefined;
        response: { key: string };
      };
      getLaunchCommand: {
        params: { path?: string };
        response: { command: string; engine: string };
      };
      getDocuments: {
        params: { limit?: number; offset?: number; search?: string } | undefined;
        response: { documents: DocumentMeta[]; total: number };
      };
      getDocument: {
        params: { id: number };
        response: { document: DocumentFull | null };
      };
      openFileDialog: {
        params:
          | {
              allowedFileTypes?: string;
              /** 选择目录（知识库批量导入等场景）。 */
              canChooseDirectory?: boolean;
              canChooseFiles?: boolean;
              allowsMultipleSelection?: boolean;
            }
          | undefined;
        /**
         * `error` 只在**原生对话框自身失败**时出现（用户点"取消"是正常结果，
         * 返回空 `paths` 且不带 error）。调用方必须把它显示出来 —— 否则失败就
         * 完全静默，界面上表现为"点了导入按钮没有任何反应"。
         */
        response: { paths: string[]; error?: string };
      };
      /**
       * webview 的系统剪贴板桥：输入框右键菜单的「粘贴 / 复制」走这里。
       * navigator.clipboard 在 views:// 下可能因非安全上下文 / 权限策略不可用，
       * 读不到时回落到主进程（复用 agent-clipboard 的跨平台实现）。
       */
      webviewClipboardRead: {
        params: undefined;
        response: { ok: boolean; text?: string; error?: string };
      };
      webviewClipboardWrite: {
        params: { text: string };
        response: { ok: boolean; error?: string };
      };
      /**
       * 临时摘掉 / 恢复 Edit 菜单的 ⌘C / ⌘V 等加速键（远控指挥端转发用）。
       * macOS 原生菜单 accelerator 优先于 webview keydown，进入远控时必须
       * 摘掉，否则指挥端的组合键转发收不到事件。
       */
      setEditingShortcutsEnabled: {
        params: { enabled: boolean };
        response: { ok: boolean };
      };
      addDocument: {
        params: { filePath: string };
        response: { id: number };
      };
      addDocumentByUpload: {
        params: { data: string; name: string; type: string };
        response: { id: number };
      };
      processDocument: {
        params: { id: number };
        response: { ok: boolean; error?: string };
      };
      deleteDocument: {
        params: { id: number };
        response: { ok: boolean };
      };
      saveImageToDownloads: {
        params: { url: string; filename: string };
        response: { ok: boolean };
      };
      saveTextToDownloads: {
        params: { text: string; filename: string };
        response: { ok: boolean; path?: string; error?: string };
      };
      /**
       * 通用二进制下载落盘：webview 全局下载桥（download-bridge.ts）把
       * `<a download>` 的 blob:/data: 内容取回后以 base64 送来这里写下载目录。
       * 覆盖 streamdown 全部下载按钮（图表 SVG/PNG/MMD、代码文件、表格 CSV/MD、
       * 图片）—— WebView2 里 `<a download>.click()` 对 blob: URL 不触发下载。
       */
      saveDataToDownloads: {
        params: { name: string; dataBase64: string; conversationId?: number };
        response: { ok: boolean; path?: string; error?: string };
      };
      /** 统一的文档导出：消息条 / MD 编辑器 / 会话导出共用一条管线。 */
      exportMarkdownDocument: {
        params: ExportDocumentParams;
        response: ExportDocumentResult;
      };
      /** MD 编辑器草稿（写数据目录，不走会被 WebView2 清空的 localStorage）。 */
      loadMarkdownDraft: {
        params: undefined;
        response: { content: string; title: string; updatedAt: number };
      };
      saveMarkdownDraft: {
        params: { content: string; title: string };
        response: { ok: boolean; error?: string };
      };
      saveAudioToFolder: {
        params: { url: string; filename: string };
        response: { ok: boolean; canceled?: boolean; path?: string; error?: string };
      };
      showInExplorer: {
        params: { filePath: string };
        response: { ok: boolean };
      };
      getUpdateState: {
        params: undefined;
        response: UpdateInfo;
      };
      applyUpdate: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      /** 检查 GitHub 仓库最新 release（10 分钟缓存，force 跳过）。 */
      checkReleaseUpdate: {
        params: { force?: boolean };
        response: ReleaseCheckResult;
      };
      /** 返回上次 release 检查结果（首屏展示用，从未检查为 null）。 */
      getReleaseCheck: {
        params: undefined;
        response: ReleaseCheckResult | null;
      };
      /** 触发内置更新器检查 + 自动下载（状态经 updateStatus 广播）。 */
      startAutoUpdate: {
        params: undefined;
        response: { ok: boolean };
      };
      /** 用系统默认程序打开文件/目录（Finder / 资源管理器）。 */
      openPath: {
        params: { path: string };
        response: { ok: boolean };
      };
      // Chat
      listConversations: {
        params: { app?: string } | undefined;
        response: { conversations: Conversation[] };
      };
      getConversation: {
        params: { id: number };
        response: { conversation: Conversation | null; messages: ChatMessage[] };
      };
      exportConversationToDownloads: {
        params: { id: number; format?: "markdown" | "json" };
        response: { ok: boolean; path?: string; error?: string };
      };
      exportAllConversationsToDownloads: {
        params: { app?: string; format?: "markdown" | "json" } | undefined;
        response: { ok: boolean; path?: string; count?: number; error?: string };
      };
      importConversationsFromJSON: {
        params: { text: string };
        response: { ok: boolean; count?: number; error?: string };
      };
      createConversation: {
        params: { title?: string; app?: string };
        response: { conversation: Conversation };
      };
      deleteConversation: {
        params: { id: number };
        response: { ok: boolean };
      };
      togglePinConversation: {
        params: { id: number };
        response: { ok: boolean; conversation?: Conversation; error?: string };
      };
      setConversationPinned: {
        params: { id: number; pinned: boolean };
        response: { ok: boolean; conversation?: Conversation; error?: string };
      };
      sendChatMessage: {
        params: {
          conversationId: number;
          content: string;
          images?: string[];
          webSearch?: boolean;
          files?: { name: string; content: string }[];
          /** 挂载的知识库（检索注入 + 引用溯源）。 */
          kbIds?: number[];
        };
        response: { ok: boolean; error?: string };
      };
      deleteMessage: {
        params: { conversationId: number; messageId: number };
        response: { ok: boolean };
      };
      regenerateMessage: {
        params: { conversationId: number; messageId: number };
        response: { ok: boolean; error?: string };
      };
      translateMessage: {
        params: { conversationId: number; messageId: number; targetLang?: string };
        response: { ok: boolean; error?: string };
      };
      runTranslation: {
        params: {
          text: string;
          sourceLang?: string;
          targetLang: string;
          engine?: "model" | "google";
          save?: boolean;
        };
        response: { text?: string; id?: number; error?: string };
      };
      runSimulMtTranslation: {
        params: {
          text: string;
          sourceLang?: string;
          targetLang: string;
        };
        response: { text?: string; error?: string };
      };
      listTranslationRecords: {
        params: { limit?: number } | undefined;
        response: { records: Translate.TranslationRecordRow[] };
      };
      deleteTranslationRecord: {
        params: { id: number };
        response: { ok: boolean };
      };
      // 上传文档提取纯文本（翻译页用）：在内存解析，不落盘、不依赖 VLM。
      // 支持 PDF / DOCX / XLSX / PPTX / 纯文本 / HTML 等，详见 translate-doc-extract.ts。
      extractTranslationDocumentText: {
        params: { data: string; name: string };
        response: {
          text?: string;
          pageCount?: number;
          format?: string;
          error?: string;
        };
      };
      // 分批翻译长文档：自动切块逐段翻译，进度通过 translationBatchProgress 广播。
      runTranslationBatched: {
        params: {
          batchId: string;
          text: string;
          sourceLang?: string;
          targetLang: string;
          engine?: "model" | "google";
        };
        response: { text?: string; id?: number; error?: string };
      };
      // 取消进行中的分批翻译：已译片段作为部分结果返回。
      cancelTranslationBatched: {
        params: { batchId: string };
        response: { ok: boolean };
      };
      // ---- 提示词库 ----
      getPromptLibraryStats: {
        params: undefined;
        response: { counts: Record<PromptLib.PromptKind, number> };
      };
      listPromptCategories: {
        params: { kind: PromptLib.PromptKind };
        response: { categories: PromptLib.PromptCategoryRow[] };
      };
      listPrompts: {
        params: PromptLib.PromptListParams;
        response: { items: PromptLib.PromptRow[]; total: number };
      };
      ensurePromptMedia: {
        params: { path: string };
        response: { url: string | null };
      };
      // ---- 我的提示词 ----
      listMyPrompts: {
        params: Up.MyPromptListParams;
        response: { items: Up.UserPromptView[]; total: number };
      };
      listMyPromptCategories: {
        params: undefined;
        response: { categories: { name: string; intro: string | null; count: number }[] };
      };
      listMyPromptSourceKeys: {
        params: undefined;
        response: { keys: string[] };
      };
      getMyPromptStats: {
        params: undefined;
        response: { counts: Record<Up.PromptKind, number> };
      };
      createMyPrompt: {
        params: Up.MyPromptInput;
        response: { item: Up.UserPromptView };
      };
      importMyPromptFromPlaza: {
        params: { sourceId: number };
        response: { item?: Up.UserPromptView; already?: boolean };
      };
      updateMyPrompt: {
        params: { id: number; patch: Up.MyPromptPatch };
        response: { item: Up.UserPromptView | null };
      };
      deleteMyPrompt: {
        params: { id: number };
        response: { ok: boolean };
      };
      listChatModels: {
        params: undefined;
        response: { models: ChatModelOption[] };
      };
      selectChatModel: {
        params: { type: "local" | "api"; value: string; providerId?: string };
        response: { ok: boolean; error?: string; needsStart?: boolean };
      };
      updateConversationModel: {
        params: { conversationId: number; modelId: string };
        response: { ok: boolean; error?: string };
      };
      stopChatMessage: {
        params: { conversationId: number };
        response: { ok: boolean };
      };
      // Agent（衍智体 Harness）
      sendAgentMessage: {
        params: {
          conversationId: number;
          content: string;
          mode?: string;
          workspace?: string;
          files?: { name: string; content: string }[];
          imagePaths?: string[];
        };
        response: { ok: boolean; error?: string };
      };
      stopAgentRun: {
        params: { conversationId: number };
        response: { ok: boolean };
      };
      /** 运行中继续发消息：steer = 立即插话，queue = 排在本次之后（没在跑就直接开跑）。 */
      followUpAgentMessage: {
        params: {
          conversationId: number;
          content: string;
          mode?: "steer" | "queue";
          workspace?: string;
        };
        response: { ok: boolean; queued: boolean; error?: string };
      };
      /** 排队中的消息（输入框上方的队列面板）。id = 落库行 id，前端据此寻址操作。 */
      listQueuedAgentMessages: {
        params: { conversationId: number };
        response: { messages: { id: number; content: string }[] };
      };
      removeQueuedAgentMessage: {
        params: { conversationId: number; id: number };
        response: { messages: { id: number; content: string }[] };
      };
      /**
       * 立即执行排队中的某条消息：空闲 = 直接开一轮（不重复落库）；
       * 运行中 = 转插话。按 id 寻址，见 Agent.runQueuedAgentMessage。
       */
      runQueuedAgentMessage: {
        params: { conversationId: number; id: number };
        response: { ok: boolean; error?: string };
      };
      regenerateAgentMessage: {
        params: { conversationId: number; messageId: number };
        response: { ok: boolean; error?: string };
      };
      listAgentEvents: {
        /** `afterId` = 只取比它新的事件（跑动中界面按 id 增量追平，见 Agent.listAgentEvents）。 */
        params: { conversationId: number; afterId?: number };
        response: { events: AgentEventRow[] };
      };
      /** 会话当前是否在跑（打开会话时取一次：刷新窗口 / 切回会话都要能把状态补上）。 */
      getAgentRunState: {
        params: { conversationId: number };
        response: AgentRunState;
      };
      /** 脚手架运行状态（各模块模式 + 运行时计数，用于调试和可观测性）。 */
      getScaffoldStatus: {
        params: { conversationId: number };
        response: Agent.ScaffoldStatus | null;
      };
      listAgentTools: {
        params: { mode?: string } | undefined;
        response: {
          tools: {
            name: string;
            label: string;
            description: string;
            group: string;
            gated: boolean;
          }[];
        };
      };

      // -----------------------------------------------------------------
      // Agent 会话管理（侧栏：新建 / 重命名 / 置顶 / 归档 / 工作区）
      // -----------------------------------------------------------------
      /** 会话列表（含 per-conversation 工作区与归档状态）。 */
      listAgentSessions: {
        params: { includeArchived?: boolean; query?: string } | undefined;
        response: { sessions: AgentSessionView[] };
      };
      /** 会话搜索：标题 + 全部消息正文（结果带命中片段）。 */
      searchAgentSessions: {
        params: { query: string; limit?: number };
        response: { hits: AgentSessionSearchHit[] };
      };
      createAgentSession: {
        params: { title?: string; workspace?: string };
        response: { session: AgentSessionView };
      };
      /** 从某条消息分叉出新会话（原会话不动）。 */
      forkAgentSession: {
        params: { conversationId: number; messageId: number };
        response: { ok: boolean; conversationId?: number; error?: string };
      };
      renameAgentSession: {
        params: { conversationId: number; title: string };
        response: { ok: boolean; error?: string };
      };
      setAgentSessionPinned: {
        params: { conversationId: number; pinned: boolean };
        response: { ok: boolean };
      };
      setAgentSessionArchived: {
        params: { conversationId: number; archived: boolean };
        response: { ok: boolean; error?: string };
      };
      setAgentSessionWorkspace: {
        params: { conversationId: number; workspace: string | null };
        response: { ok: boolean; workspace: string };
      };

      // -----------------------------------------------------------------
      // Agent 交互：工具授权 / 反问 / 待办 / 产出物
      // -----------------------------------------------------------------
      /** 打开会话时恢复挂起的授权与提问（切会话 / 重启窗口后不能丢弹窗）。 */
      listAgentInteractions: {
        params: { conversationId: number };
        response: {
          permissions: PendingPermission[];
          questions: PendingQuestion[];
        };
      };
      respondAgentPermission: {
        params: { id: string; reply: "once" | "session" | "workspace" | "deny" };
        response: { ok: boolean };
      };
      /**
       * 灵动岛：处理 HITL 待审核项。只给批准 / 拒绝两个动作 —— 纠错
       * （correct）要输入文本，留在主窗 HITL 页。
       */
      respondHitlReview: {
        params: { itemId: string; action: "approve" | "reject" };
        response: { ok: boolean; error?: string };
      };
      respondAgentQuestion: {
        params: { id: string; answers: string[][] };
        response: { ok: boolean };
      };
      /**
       * 卡片活动续期：用户在授权卡 / 提问卡上有交互（鼠标移动 / 键盘 / 滚动）
       * 时由 webview 节流上报，主进程把等待倒计时重置为完整时长 —— 正在阅读
       * 就不算超时。请求已落定时返回 ok: false（迟到的上报，无害）。
       */
      touchAgentInteraction: {
        params: { kind: "permission" | "question"; id: string };
        response: { ok: boolean };
      };
      listAgentTodos: {
        params: { conversationId: number };
        response: { todos: TodoItem[] };
      };
      /** 清空会话的待办清单（发新消息 = 开新任务时调用）。 */
      clearAgentTodos: {
        params: { conversationId: number };
        response: { ok: boolean };
      };
      getAgentGoal: {
        params: { conversationId: number };
        response: { goal: AgentGoalView | null };
      };
      /** 目标的人工操作：暂停自动推进 / 恢复 / 放弃。 */
      setAgentGoalStatus: {
        params: {
          conversationId: number;
          status: "active" | "paused" | "dropped";
          outcome?: string;
        };
        response: { ok: boolean; goal: AgentGoalView | null };
      };
      getAgentPlan: {
        params: { conversationId: number };
        response: { plan: AgentPlan | null; approved: boolean };
      };
      /** 批准方案并切到 Agent 模式执行（界面上的「批准并执行」）。 */
      approveAgentPlan: {
        params: { conversationId: number };
        response: { ok: boolean; error?: string };
      };
      clearAgentPlan: {
        params: { conversationId: number };
        response: { ok: boolean };
      };
      /** SDD 派生任务：列出一份规格派生出的全部任务及状态。 */
      getAgentPlanTasks: {
        params: { planConversationId: number };
        response: {
          tasks: {
            id: number;
            conversationId: number;
            title: string;
            body: string;
            status: "queued" | "running" | "done" | "error";
            error: string | null;
            sortOrder: number;
            createdAt: number | null;
          }[];
          maxParallel: number;
        };
      };
      /** 从已批准规格派生并行任务（不传 tasks 时自动解析规格任务清单）。 */
      deriveAgentPlanTasks: {
        params: { planConversationId: number; tasks?: { title: string; body?: string }[] };
        response: { ok: boolean; created?: number; conversationIds?: number[]; error?: string };
      };
      /** 重试一个失败 / 中断的派生任务。 */
      retryAgentPlanTask: {
        params: { taskId: number };
        response: { ok: boolean; error?: string };
      };
      listAgentArtifacts: {
        params: { conversationId: number };
        response: { artifacts: ArtifactItem[] };
      };
      readAgentArtifact: {
        params: { artifactId: number };
        response: {
          kind: string;
          text: string | null;
          dataUrl: string | null;
          truncated: boolean;
          size: number;
          title: string;
        };
      };
      deleteAgentArtifact: {
        params: { artifactId: number };
        response: { ok: boolean };
      };
      /** 用系统默认浏览器打开产出物（HTML / PDF 这类适合外部打开的）。 */
      openAgentArtifactExternal: {
        params: { artifactId: number };
        response: { ok: boolean };
      };
      /** 在访达 / 文件管理器里定位产出物。 */
      revealAgentArtifact: {
        params: { artifactId: number };
        response: { ok: boolean };
      };
      /** 把产出物另存到用户选的目录（文档导出的文件也走这里）。 */
      saveAgentArtifactToFolder: {
        params: { artifactId: number };
        response: { ok: boolean; canceled?: boolean; path?: string; error?: string };
      };
      /** 工作区文件树（产出物面板的「文件」页签）。 */
      listWorkspaceFiles: {
        params: { workspace?: string } | undefined;
        response: { root: string; rootId: string; nodes: WorkspaceTreeNode[] };
      };
      readWorkspaceFile: {
        params: { path: string; workspace?: string };
        response: { kind: string; text: string | null; dataUrl: string | null; size: number };
      };
      /** 工作区改动（侧边面板「审查」页签）：git 仓库给文件清单 + 增删行数。 */
      getWorkspaceChanges: {
        params: { workspace?: string } | undefined;
        response: WorkspaceChanges;
      };
      /** 单个文件的 unified diff。 */
      getWorkspaceDiff: {
        params: { path: string; workspace?: string };
        response: WorkspaceDiff;
      };

      // -----------------------------------------------------------------
      // 侧边面板的终端（真实 PTY）
      // -----------------------------------------------------------------
      startTerminal: {
        params: { cwd?: string; cols?: number; rows?: number } | undefined;
        response: TerminalSessionInfo;
      };
      /** 键盘输入（原样写进 PTY，含控制序列）。 */
      writeTerminal: {
        params: { id: string; data: string };
        response: { ok: boolean };
      };
      resizeTerminal: {
        params: { id: string; cols: number; rows: number };
        response: { ok: boolean };
      };
      closeTerminal: {
        params: { id: string };
        response: { ok: boolean };
      };
      /** 面板重新挂载时取回会话（含回放缓冲），终端不会变成空白。 */
      getTerminal: {
        params: { id: string };
        response: TerminalSessionInfo | null;
      };

      // -----------------------------------------------------------------
      // Agent 权限（设置页 + 授权弹窗的「总是允许」管理）
      // -----------------------------------------------------------------
      getAgentPermissions: {
        params: { conversationId?: number; workspace?: string } | undefined;
        response: {
          mode: AgentApprovalMode;
          rules: (PermissionRule & { id?: number; scope?: string; scopeRef?: string })[];
          effective: EffectivePermissionRow[];
          authorizedFolders: string[];
          sessionGrants: (PermissionRule & { id: number; scopeRef: string })[];
          /** 高危命令 AI 二次判定模式：off / shadow / enforce。 */
          commandRiskMode: "off" | "shadow" | "enforce";
          /** SDD 派生任务并行上限（1~8，默认 2）。 */
          maxParallelTasks: number;
        };
      };
      setAgentApprovalMode: {
        params: { mode: AgentApprovalMode };
        response: { ok: boolean };
      };
      setAgentCommandRiskMode: {
        params: { mode: "off" | "shadow" | "enforce" };
        response: { ok: boolean };
      };
      /** SDD 派生任务并行上限（1~8）。 */
      setAgentMaxParallelTasks: {
        params: { max: number };
        response: { ok: boolean; error?: string };
      };
      setAgentPermissionRules: {
        params: { rules: PermissionRule[] };
        response: { ok: boolean; error?: string };
      };
      deleteAgentPermissionRule: {
        params: { id: number };
        response: { ok: boolean };
      };
      clearAgentPermissionGrants: {
        params: { conversationId?: number; workspace?: string; scope: "session" | "workspace" };
        response: { ok: boolean };
      };
      setAgentAuthorizedFolders: {
        params: { folders: string[] };
        response: { ok: boolean };
      };
      /**
       * Agent 能力开关（对齐 Codex 的那批能力）：项目指令（AGENTS.md）与看图工具。
       * 项目指令的现状单独有 getAgentInstructions：设置页要展示「读到了哪几个文件」。
       */
      getAgentCapabilities: {
        params: undefined;
        response: {
          visionTool: "auto" | "on" | "off";
          /** 当前模型看起来能不能收图片（auto 档的实际判定结果）。 */
          visionAvailable: boolean;
          modelName: string;
        };
      };
      setAgentCapabilities: {
        params: { visionTool?: "auto" | "on" | "off" };
        response: { ok: boolean };
      };
      getAgentInstructions: {
        params: { workspace?: string } | undefined;
        response: {
          enabled: boolean;
          maxBytes: number;
          workspace: string;
          truncated: boolean;
          files: { path: string; source: "user" | "project"; bytes: number }[];
          userPath: string;
        };
      };
      setAgentInstructions: {
        params: { enabled?: boolean; maxBytes?: number };
        response: { ok: boolean };
      };
      /** 会话输入草稿（对齐 TRAE IDE）：每会话独立持久化，切换会话 / 重启不丢。 */
      getConversationDraft: {
        params: { conversationId: number };
        response: { content: string; attachments: string | null };
      };
      saveConversationDraft: {
        params: { conversationId: number; content: string; attachments?: string };
        response: { ok: boolean };
      };
      /** Agent 角色设定（对齐 WORKBUDDY）：内置预设 + 用户自定义，单选启用，注入系统提示。 */
      getAgentPersonas: {
        params: undefined;
        response: { personas: AgentPersona[]; activeId: string };
      };
      setAgentPersonas: {
        params: { personas: AgentPersona[] };
        response: { ok: boolean };
      };
      setActivePersona: {
        params: { id: string };
        response: { ok: boolean };
      };
      /**
       * 回合快照与回退（对齐 Codex 的回合安全网）：每轮 Agent 开跑前记一次工作区状态，
       * 界面据此给助手消息挂「撤销本轮」。
       */
      listAgentSnapshots: {
        params: { conversationId?: number } | undefined;
        response: {
          enabled: boolean;
          gitAvailable: boolean;
          workspace: string;
          turns: number;
          snapshots: {
            id: string;
            messageId: number | null;
            label: string;
            createdAt: number;
            files: number;
          }[];
          /** 影子仓库占用与维护阈值（设置页显示"吃了多少磁盘"）。 */
          usage: {
            repoDir: string;
            bytes: number;
            turns: number;
            lastSnapshotAt: number | null;
            lastGcAt: number | null;
            truncated: boolean;
          } | null;
          gcThresholds: { bytes: number; turns: number };
        };
      };
      /** 手动整理影子仓库（设置页的「立即清理」）。 */
      gcAgentSnapshots: {
        params: undefined;
        response: {
          ok: boolean;
          ran: boolean;
          reason?: string;
          freedBytes: number;
          bytesBefore: number;
          bytesAfter: number;
        };
      };
      /** 回退前先看一眼会改哪些文件（状态 A / ? = 会被删除）。 */
      previewAgentSnapshot: {
        params: { id: string };
        response: {
          ok: boolean;
          workspace?: string;
          files?: { status: string; path: string }[];
          error?: string;
        };
      };
      revertAgentSnapshot: {
        params: { id: string };
        response: { ok: boolean; restored?: string[]; removed?: string[]; error?: string };
      };
      setAgentSnapshots: {
        params: { enabled: boolean };
        response: { ok: boolean };
      };
      /** 回收站（delete_file / apply_patch 的 Delete File 段）：列表 + 设置一并返回。 */
      listTrashItems: {
        params: undefined;
        response: {
          ok: boolean;
          items: {
            id: string;
            name: string;
            originalPath: string;
            kind: "file" | "dir";
            sizeBytes: number;
            deletedAt: number;
            conversationId?: number;
            source: string;
          }[];
          totalBytes: number;
          settings: { enabled: boolean; retentionDays: number; maxGb: number };
        };
      };
      restoreTrashItem: {
        params: { id: string };
        response: { ok: boolean; restoredPath?: string; error?: string };
      };
      purgeTrashItem: {
        params: { id: string };
        response: { ok: boolean; error?: string };
      };
      emptyTrash: {
        params: undefined;
        response: { ok: boolean; removed?: number; error?: string };
      };
      setTrashSettings: {
        params: { enabled?: boolean; retentionDays?: number; maxGb?: number };
        response: { ok: boolean };
      };
      /**
       * 上下文占用（对齐 Codex 的 /status）：输入框上的占用条用它。
       * 实测优先（上一轮的 usage.prompt_tokens），否则按消息估算。
       */
      /**
       * 命令沙箱（对齐 Codex 的 workspace-write）：管住 bash 里那些不经过
       * 工具层路径校验的操作（写工作区外、读凭据目录）。
       */
      getAgentSandbox: {
        params: undefined;
        response: {
          mode: "off" | "workspace-write" | "read-only";
          supported: boolean;
          /** 实际生效的后端：macOS 的 seatbelt / Linux 的 bwrap 或 landlock / Windows 的 win-acl / none。 */
          backend: "seatbelt" | "bwrap" | "landlock" | "win-acl" | "none";
          platform: string;
          allowNetwork: boolean;
          /** Linux 上 bwrap 是否探测通过（没装的话界面给出安装命令）。 */
          bwrapAvailable: boolean;
          /** 后端偏好：auto（默认）/ bwrap / landlock（设置项 AGENT_SANDBOX_BACKEND）。 */
          backendPreference: "auto" | "bwrap" | "landlock";
          /**
           * Landlock（Linux 5.13+）：策略生成已就绪，辅助程序是首次使用时按源码现编的
           * （需要 C 编译器）。`helperAvailable` 是**真实探测结果**（编译 + 内核 ABI），
           * 不是"理论上可以"。
           */
          landlock: {
            policyReady: boolean;
            helperAvailable: boolean;
            abi: number | null;
            reason: string | null;
            note: string;
          };
        };
      };
      /** 面板浏览器：状态（端口 / 页签 / 开关），可用于轮询验证。 */
      browserPanelState: {
        params: undefined;
        response: BrowserPanelState;
      };
      browserPanelCreate: {
        params: { url?: string; owner?: "user" | "agent" };
        response:
          | { ok: true; tab: BrowserPanelTabSnapshot }
          | { ok: false; error: string; code?: "disabled" | "denied" };
      };
      browserPanelBind: {
        params: { tabId: string; webviewId: number };
        response: { ok: boolean; error?: string };
      };
      browserPanelNavigate: {
        params: { tabId: string; url: string };
        response:
          | { ok: true; url: string }
          | { ok: false; error: string; code: "denied" | "unavailable"; sanitized?: string };
      };
      browserPanelClose: {
        params: { tabId: string };
        response: { ok: boolean };
      };
      browserPanelActivate: {
        params: { tabId: string };
        response: { ok: boolean; error?: string };
      };
      browserPanelNativeFailed: {
        params: { tabId: string; reason?: string };
        response: { ok: boolean };
      };
      /**
       * 页面发起的"新窗口"请求（守卫脚本 / Ctrl+点击）：一律落在面板内，
       * 返回实际落点（同页签 / 新页签 / 忽略 / 门禁拒绝）。
       */
      browserPanelPopup: {
        params: { tabId: string; url: string; gesture?: boolean };
        response: BrowserPanelPopupResult;
      };
      /** 面板自己的「在浏览器打开」入口：唯一允许调用系统浏览器的路径。 */
      browserPanelOpenExternal: {
        params: { tabId: string };
        response: { ok: boolean; error?: string };
      };
      setAgentSandbox: {
        params: { mode?: "off" | "workspace-write" | "read-only"; allowNetwork?: boolean };
        response: { ok: boolean };
      };
      /**
       * 外部通知回调（对齐 Codex 的 notify）：跑完 / 需要授权 / 自动化结果发生时，
       * 把事件 JSON 交给用户自己的命令（最后一个参数 + YANZHITI_NOTIFY_PAYLOAD）。
       */
      getAgentNotify: {
        params: undefined;
        response: { command: string; configured: boolean };
      };
      setAgentNotify: {
        params: { command: string };
        response: { ok: boolean };
      };
      /**
       * 生命周期 hooks（对齐 Codex 的 SessionStart / UserPromptSubmit）：
       * 配置是 JSON 数组，返回时连带把解析错误带出来（设置页要能指出哪条写错了）。
       */
      getAgentHooks: {
        params: undefined;
        response: {
          raw: string;
          hooks: { event: string; command: string; timeoutMs: number }[];
          errors: string[];
          events: string[];
        };
      };
      setAgentHooks: {
        params: { raw: string };
        response: { ok: boolean; errors?: string[] };
      };
      /** 手动压缩（对齐 Codex 的 `/compact`）：现在就把上下文收紧一次。 */
      compactAgentConversation: {
        params: { conversationId: number };
        response: {
          ok: boolean;
          dropped: number;
          tokensBefore: number;
          tokensAfter: number;
          budgetTokens: number;
          reason?: string;
        };
      };
      /** 会话配置速览（对齐 Codex 的 `/status`）。 */
      getAgentSessionStatus: {
        params: { conversationId: number };
        response: {
          model: string;
          mode: string;
          workspace: string;
          serverMode: "local" | "remote";
          contextWindow: number;
          contextBudget: number;
          usedTokens: number;
          remainingTokens: number;
          percent: number;
          usageSource: "usage" | "estimate";
          approvalMode: string;
          thinkingLevel: string;
          sandboxMode: string;
          droppedSoFar: number;
        };
      };
      /**
       * 闲时自进化（RSI）的当前状态与最近轮次。
       *
       * 自进化默认关闭、只在用户闲着且本地模型可用时跑（见 agent-evolve.ts），
       * 前端需要这扇窗来：①看到开关是否生效、②看最近几轮到底干了什么（纯规则还是
       * 真用本地模型反思了）、③避免"后台在偷偷改我技能库"的黑盒观感。
       */
      getAgentEvolution: {
        params: undefined;
        response: {
          /** 当前开关：off / idle / always。 */
          mode: string;
          /** 判定"闲置"的静默时长（毫秒）。 */
          idleMs: number;
          /** 巡检间隔（毫秒）。 */
          intervalMs: number;
          state: {
            round: number;
            phase: string | null;
            usedModel: boolean;
            conclusion: string | null;
            lastRunAt: number | null;
            idle: boolean;
            running: boolean;
          };
          recent: { round: number; phase: string; usedModel: boolean; createdAt: number | null }[];
        };
      };
      /** 大小模型自适应切换状态（对齐 YANZHITI-EVO 的 AdaptiveSwitch）。 */
      getAdaptiveSwitch: {
        params: undefined;
        response: {
          enabled: boolean;
          mode: string;
          confidence: {
            score: number;
            toolSuccessRate: number;
            userRatingRate: number;
            failureDensity: number;
            sampleSize: number;
          };
          decision: string;
          lowConfidenceStreak: number;
          fallbackPairCount: number;
        };
      };
      /** 难度感知模型路由状态。 */
      getDifficultyRouter: {
        params: undefined;
        response: {
          mode: "off" | "shadow" | "route";
          routerModelPath: string;
          routerReady: boolean;
          models: { easy: string; medium: string; hard: string };
          currentModel: string;
        };
      };
      /** 难度路由自检：对固定任务做一次难度分类，验证链路与耗时。 */
      difficultySelfTest: {
        params: { task: string };
        response: {
          ok: boolean;
          error?: string;
          code?: string;
          level?: "easy" | "medium" | "hard";
          probs?: Record<string, number>;
          confidence?: number;
          seconds?: number;
        };
      };
      /** 元工具编译器：列出编译出的复合工具。 */
      listCompositeTools: {
        params: undefined;
        response: {
          tools: {
            id: number;
            name: string;
            description: string | null;
            steps: string[];
            intent: string | null;
            support: number;
            confidence: number;
            adopted: boolean;
            createdAt: number | null;
          }[];
        };
      };
      /** 采纳复合工具。 */
      adoptCompositeTool: {
        params: { id: number };
        response: { ok: boolean; error?: string };
      };
      /** 撤销采纳复合工具。 */
      rejectCompositeTool: {
        params: { id: number };
        response: { ok: boolean; error?: string };
      };
      /** 手动触发元工具编译（从轨迹挖掘 + 编译）。 */
      runToolCompilation: {
        params: undefined;
        response: { mined: number; compiled: number; total: number };
      };
      /** 外部事件触发源：列出所有触发源。 */
      listTriggers: {
        params: undefined;
        response: {
          triggers: {
            id: number;
            name: string;
            type: string;
            config: unknown;
            automationId: number | null;
            instructions: string | null;
            workspace: string | null;
            enabled: boolean;
            lastFiredAt: number | null;
            fireCount: number;
            createdAt: number | null;
          }[];
        };
      };
      /** 创建触发源。 */
      createTrigger: {
        params: {
          name: string;
          type: string;
          config: unknown;
          automationId?: number;
          instructions?: string;
          workspace?: string;
          enabled?: boolean;
        };
        response: { ok: boolean; id?: number; error?: string; warning?: string };
      };
      /** 更新触发源。 */
      updateTrigger: {
        params: {
          id: number;
          name?: string;
          config?: unknown;
          automationId?: number | null;
          instructions?: string | null;
          workspace?: string | null;
          enabled?: boolean;
        };
        response: { ok: boolean; error?: string; warning?: string };
      };
      /** 删除触发源。 */
      deleteTrigger: {
        params: { id: number };
        response: { ok: boolean; error?: string };
      };
      /** 手动触发一次（测试用）。 */
      fireTrigger: {
        params: { id: number; body?: string };
        response: { ok: boolean; error?: string };
      };
      /** 获取 webhook 端口。 */
      getWebhookPort: {
        params: undefined;
        response: { port: number; running: boolean };
      };
      /** ProAct 闲置预计算状态。 */
      getProActStatus: {
        params: undefined;
        response: {
          mode: string;
          running: boolean;
          intervalMs: number;
          warmupCount: number;
        };
      };
      /** 手动触发一次 ProAct 预计算。 */
      runProActCycle: {
        params: undefined;
        response: { warmed: number; pread: number; skipped: boolean };
      };
      /** 外置策略引擎状态。 */
      getPolicyEngineState: {
        params: undefined;
        response: {
          mode: string;
          ruleCount: number;
          enabledRuleCount: number;
          rules: unknown[];
        };
      };
      /** 保存策略规则。 */
      savePolicyRules: {
        params: { rules: unknown[] };
        response: { ok: boolean; error?: string };
      };
      /** 评估一次工具调用（测试用）。 */
      evaluatePolicy: {
        params: { tool: string; params: Record<string, unknown> };
        response: { action: string; ruleId: string | null; message: string | null };
      };
      /** 蒸馏级联状态。 */
      getDistillState: {
        params: undefined;
        response: {
          unconsumedPairs: number;
          threshold: number;
          canTrigger: boolean;
          commandConfigured: boolean;
          lastRun: unknown;
          totalRuns: number;
          successfulRuns: number;
        };
      };
      /** 触发蒸馏训练运行。 */
      triggerDistillRun: {
        params: undefined;
        response: {
          ok: boolean;
          error?: string;
          runId?: number;
          exported?: { dataPath: string; count: number };
        };
      };
      /** 列出蒸馏训练运行历史。 */
      listDistillRuns: {
        params: { limit?: number };
        response: { runs: unknown[] };
      };
      /** 获取单次蒸馏训练详情。 */
      getDistillRun: {
        params: { id: number };
        response: { run: unknown | null };
      };
      /** 取消蒸馏训练运行。 */
      cancelDistillRun: {
        params: { id: number };
        response: { ok: boolean; error?: string };
      };
      /** 记忆图谱统计。 */
      getMemoryGraphStats: {
        params: undefined;
        response: {
          totalTriples: number;
          totalEntities: number;
          totalMemoriesWithTriples: number;
          avgTriplesPerMemory: number;
        };
      };
      /** 列出记忆三元组。 */
      listMemoryTriples: {
        params: { limit?: number; offset?: number };
        response: { triples: unknown[] };
      };
      /** 列出某条记忆的三元组。 */
      listTriplesForMemory: {
        params: { memoryId: number };
        response: { triples: unknown[] };
      };
      /** 查找相关记忆（经图谱多跳）。 */
      findRelatedMemories: {
        params: { memoryId: number; maxHops?: number; limit?: number };
        response: { related: unknown[] };
      };
      /** 查询实体的邻居记忆。 */
      getEntityNeighbors: {
        params: { entity: string };
        response: { neighbors: unknown[] };
      };
      /** 综合能力评分（对齐 YANZHITI-EVO 的 SelfEvaluator）。 */
      getCompetence: {
        params: undefined;
        response: {
          overall: number;
          toolSuccess: number;
          userSatisfaction: number;
          selfHealRate: number;
          compactionRobustness: number;
          independence: number;
          evaluatedAt: number;
          sampleSize: number;
        };
      };
      /** 能力趋势与进化建议。 */
      getCompetenceTrend: {
        params: undefined;
        response: {
          current: {
            overall: number;
            toolSuccess: number;
            userSatisfaction: number;
            selfHealRate: number;
            compactionRobustness: number;
            independence: number;
            evaluatedAt: number;
            sampleSize: number;
          };
          declining: boolean;
          lowConfidenceStreak: number;
          fallbackPairs: number;
          shouldEvolve: boolean;
          evolveReason: string;
        };
      };
      /** 对齐宪章规则列表（对齐 YANZHITI-EVO 的 AlignmentGuard）。 */
      getCharterRules: {
        params: undefined;
        response: Array<{ id: string; description: string; severity: string }>;
      };
      /** 最近的对齐宪章检查记录。 */
      getAlignmentChecks: {
        params: { limit?: number };
        response: Array<{
          skillId: string;
          intent: string;
          compliant: boolean;
          violations: string;
          stepsChecked: number;
          support: number;
          confidence: number;
          createdAt: number | null;
        }>;
      };
      /** 最近的进化策略记录（对齐 YANZHITI-EVO 的 EvolutionStrategyGenerator）。 */
      getEvolutionStrategies: {
        params: { limit?: number };
        response: Array<{
          strategyId: string;
          type: string;
          trigger: string;
          triggerReason: string;
          targetDimension: string;
          priority: number;
          createdAt: number | null;
        }>;
      };
      /** 兜底对微调数据导出（对齐 EVO TrajectoryPool.get_training_batch）。 */
      exportFallbackTrainingPairs: {
        params: { maxSize?: number };
        response: Array<{
          pairId: string;
          intent: string;
          intentText: string;
          localSteps: string[];
          localError: string;
          cloudSteps: string[];
          gapAnalysis: string;
          createdAt: number | null;
        }>;
      };
      /** 查询技能版本历史（对齐 EVO ModelVersionManager）。 */
      getSkillVersions: {
        params: { skillId: string; limit?: number };
        response: Array<{
          id: number;
          skillId: string;
          versionId: string;
          snapshotContent: string | null;
          adoptedContent: string | null;
          parentVersion: string | null;
          evolutionRound: number | null;
          competenceSnapshot: string | null;
          active: boolean;
          createdAt: number | null;
        }>;
      };
      /** 回滚技能到指定版本（对齐 EVO ModelVersionManager.rollback）。 */
      rollbackSkill: {
        params: { skillId: string; targetVersion?: string };
        response: { ok: boolean; reason?: string };
      };
      /** 查询进化策略执行效果统计。 */
      getStrategyEffectSummary: {
        params: { limit?: number };
        response: {
          totalStrategies: number;
          executedStrategies: number;
          byType: Record<string, { count: number; executed: number }>;
        };
      };
      /** 进化仪表盘（聚合所有 EVO 指标）。 */
      getEvolutionDashboard: {
        params: {};
        response: {
          queriedAt: number;
          competence: {
            overall: number;
            toolSuccess: number;
            userSatisfaction: number;
            selfHealRate: number;
            compactionRobustness: number;
            independence: number;
            sampleSize: number;
            trend: string;
          };
          adaptiveSwitch: {
            enabled: boolean;
            mode: string;
            confidence: number;
            decision: string;
            lowConfidenceStreak: number;
            fallbackPairCount: number;
          };
          skills: {
            total: number;
            adopted: number;
            pending: number;
            avgConfidence: number;
          };
          verification: {
            total: number;
            verified: number;
            failed: number;
            passRate: number;
            bySource: Record<string, { verified: number; failed: number }>;
          };
          evolution: {
            totalRounds: number;
            lastPhase: string | null;
            lastRunAt: number | null;
            recentRuns: Array<{
              round: number;
              phase: string;
              usedModel: boolean;
              createdAt: number | null;
            }>;
          };
          strategies: {
            totalGenerated: number;
            byType: Record<string, { count: number; executed: number }>;
            recent: Array<{
              strategyId: string;
              type: string;
              trigger: string;
              action: string;
              priority: number;
              createdAt: number | null;
            }>;
          };
          charter: {
            totalRules: number;
            recentChecks: number;
            recentViolations: number;
          };
          versions: {
            totalVersions: number;
            activeVersions: number;
          };
          trainingData: {
            totalPairs: number;
            unconsumedPairs: number;
          };
          health: {
            score: number;
            level: string;
            stagnantRounds: number;
            recommendations: string[];
          };
          /** 下一代自进化模块统计。 */
          nextGen: {
            reflection: {
              total: number;
              active: number;
              resolved: number;
              topSignatures: Array<{ taskSignature: string; count: number }>;
            };
            experience: {
              total: number;
              active: number;
              topPatterns: Array<{ pattern: string; count: number; avgSuccess: number }>;
            };
            bench: {
              lastScore: number | null;
              history: Array<{ round: number; overallScore: number; timestamp: number }>;
            };
            meta: {
              pendingProposals: number;
              executedProposals: number;
              rejectedProposals: number;
              harnessVersionCount: number;
              activeHarnessVersion: string | null;
            };
            promptEvo: Array<{
              segmentId: string;
              segmentName: string;
              activeVersionId: string | null;
              locked: boolean;
              contentPreview: string;
              versionCount: number;
            }>;
          };
        };
      };
      /** 手动触发一轮进化循环。 */
      triggerEvolutionCycle: {
        params: {};
        response: {
          phase: string;
          usedModel: boolean;
          conclusion: string | null;
        };
      };
      /** 查询能力评分历史时间序列。 */
      getCompetenceHistory: {
        params: { limit?: number };
        response: Array<{
          overall: number;
          toolSuccess: number;
          userSatisfaction: number;
          selfHealRate: number;
          compactionRobustness: number;
          independence: number;
          sampleSize: number;
          evaluatedAt: number;
        }>;
      };
      /** 暂停自主进化。 */
      pauseEvolution: {
        params: { reason: string };
        response: { ok: boolean };
      };
      /** 恢复自主进化。 */
      resumeEvolution: {
        params: {};
        response: { ok: boolean };
      };
      /** 查询进化是否暂停。 */
      isEvolutionPaused: {
        params: {};
        response: { paused: boolean };
      };
      /** 查询待审批策略队列。 */
      getPendingApprovals: {
        params: {};
        response: Array<{
          strategyId: string;
          type: string;
          trigger: string;
          action: string;
          riskLevel: string;
          reason: string;
          createdAt: number;
        }>;
      };
      /** 批准一条待审批策略。 */
      approveStrategy: {
        params: { strategyId: string };
        response: { ok: boolean };
      };
      /** 拒绝一条待审批策略。 */
      rejectStrategy: {
        params: { strategyId: string };
        response: { ok: boolean };
      };
      /** 查询进化审计日志。 */
      getEvolutionAuditLog: {
        params: { limit?: number };
        response: Array<{
          type: string;
          action: string;
          createdAt: number | null;
          detail: string | null;
        }>;
      };
      /** 查询进化健康评分。 */
      getEvolutionHealth: {
        params: {};
        response: {
          score: number;
          level: string;
          competenceTrend: string;
          strategyExecutionRate: number;
          skillAdoptionRate: number;
          charterComplianceRate: number;
          recentRounds: number;
          stagnantRounds: number;
          recommendations: string[];
          evaluatedAt: number;
        };
      };
      /** 生成进化报告。 */
      getEvolutionReport: {
        params: { periodHours?: number };
        response: {
          generatedAt: number;
          periodHours: number;
          health: {
            score: number;
            level: string;
            competenceTrend: string;
            strategyExecutionRate: number;
            skillAdoptionRate: number;
            charterComplianceRate: number;
            recentRounds: number;
            stagnantRounds: number;
            recommendations: string[];
            evaluatedAt: number;
          };
          competenceDelta: { before: number; after: number; delta: number };
          strategyStats: {
            generated: number;
            executed: number;
            byType: Record<string, { count: number; executed: number }>;
          };
          skillStats: { mined: number; adopted: number; pending: number };
          adaptiveStats: { enabled: boolean; confidence: number; fallbackPairs: number };
          charterStats: { checks: number; violations: number; complianceRate: number };
          tuningSuggestions: Array<{
            parameter: string;
            currentValue: string;
            suggestedValue: string;
            reason: string;
          }>;
        };
      };
      /**
       * 推理等级开关。与 `AGENT_MODE` 不同，这个值必须校验后才落库 ——
       * 拼错的等级会被原样发进请求体，服务端只会回一个看不懂的 400。
       */
      setAgentThinkingLevel: {
        params: { level: string };
        response: { ok: boolean; level: string };
      };
      getAgentContextUsage: {
        params: { conversationId: number };
        response: {
          windowTokens: number;
          budgetTokens: number;
          usedTokens: number;
          remainingTokens: number;
          percent: number;
          source: "usage" | "estimate";
        };
      };
      /**
       * 实时速度的 token 校准系数（估算 × ratio ≈ 实测）。
       * model 省略时用当前聊天模型；没有历史样本时返回 1（维持原估算）。
       */
      getTokenCalibration: {
        params: { model?: string };
        response: { ratio: number };
      };

      // -----------------------------------------------------------------
      // 自动化（定时把 Agent 跑起来）
      // -----------------------------------------------------------------
      listAutomations: {
        params: undefined;
        response: { automations: AutomationItem[] };
      };
      createAutomation: {
        params: {
          name: string;
          instructions: string;
          workspace: string;
          scheduleKind: "once" | "daily" | "weekly";
          schedule: { at?: string; hour?: number; minute?: number; daysOfWeek?: number[] };
          timezone: string;
          mode?: string;
        };
        response: { ok: boolean; automation?: AutomationItem; error?: string };
      };
      updateAutomation: {
        params: {
          id: number;
          patch: {
            name?: string;
            instructions?: string;
            workspace?: string;
            scheduleKind?: "once" | "daily" | "weekly";
            schedule?: { at?: string; hour?: number; minute?: number; daysOfWeek?: number[] };
            timezone?: string;
            mode?: string;
            enabled?: boolean;
          };
        };
        response: { ok: boolean; automation?: AutomationItem; error?: string };
      };
      deleteAutomation: {
        params: { id: number };
        response: { ok: boolean };
      };
      /** 立刻跑一次（不等到计划时间）。 */
      runAutomationNow: {
        params: { id: number };
        response: { ok: boolean; runId: number; conversationId: number | null; error?: string };
      };
      listAutomationRuns: {
        params: { automationId?: number; limit?: number } | undefined;
        response: { runs: AutomationRunItem[] };
      };

      // -----------------------------------------------------------------
      // Agentic Mail：Agent 自有邮箱（IMAP 收件 + SMTP 发件）
      // -----------------------------------------------------------------
      listMailAccounts: {
        params: undefined;
        response: { accounts: MailAccount[] };
      };
      createMailAccount: {
        params: {
          name: string;
          email: string;
          imapHost: string;
          imapPort?: number;
          imapSecure?: boolean;
          imapUser: string;
          imapPass: string;
          smtpHost?: string;
          smtpPort?: number;
          smtpSecure?: boolean;
          smtpUser?: string;
          smtpPass?: string;
          enabled?: boolean;
        };
        response: { ok: boolean; account?: MailAccount; error?: string };
      };
      updateMailAccount: {
        params: {
          id: number;
          patch: {
            name?: string;
            email?: string;
            imapHost?: string;
            imapPort?: number;
            imapSecure?: boolean;
            imapUser?: string;
            imapPass?: string;
            smtpHost?: string;
            smtpPort?: number;
            smtpSecure?: boolean;
            smtpUser?: string;
            smtpPass?: string;
            enabled?: boolean;
          };
        };
        response: { ok: boolean; account?: MailAccount; error?: string };
      };
      deleteMailAccount: {
        params: { id: number };
        response: { ok: boolean };
      };
      /** 测试 IMAP 连通性（设置页「测试连接」按钮）。 */
      testMailConnection: {
        params: {
          imapHost: string;
          imapPort: number;
          imapSecure: boolean;
          imapUser: string;
          imapPass: string;
        };
        response: { ok: boolean; error?: string; mailboxCount?: number };
      };
      listMailMessages: {
        params: { accountId?: number; limit?: number } | undefined;
        response: { messages: MailMessage[] };
      };
      getMailMessage: {
        params: { id: number };
        response: { message: MailMessage | null };
      };
      markMailRead: {
        params: { id: number; read: boolean };
        response: { ok: boolean };
      };
      markMailFlagged: {
        params: { id: number; flagged: boolean };
        response: { ok: boolean };
      };
      deleteMailMessage: {
        params: { id: number };
        response: { ok: boolean };
      };
      countUnreadMail: {
        params: { accountId?: number } | undefined;
        response: { count: number };
      };
      searchMailMessages: {
        params: { query: string; limit?: number };
        response: { messages: MailMessage[] };
      };
      /** 立刻拉取一次新邮件（不等轮询间隔）。 */
      fetchMailNow: {
        params: { accountId?: number } | undefined;
        response: { ok: boolean; newCount: number; error?: string };
      };

      // -----------------------------------------------------------------
      // 可视化工作流（拖拽节点编排 AI 流程）
      // -----------------------------------------------------------------
      listWorkflows: {
        params: undefined;
        response: { workflows: WorkflowItem[] };
      };
      getWorkflow: {
        params: { id: number };
        response: { workflow: WorkflowItem | null };
      };
      createWorkflow: {
        params: { name: string; graph?: WorkflowGraph; description?: string };
        response: { ok: boolean; workflow?: WorkflowItem; error?: string };
      };
      updateWorkflow: {
        params: {
          id: number;
          patch: { name?: string; graph?: WorkflowGraph; description?: string; enabled?: boolean };
        };
        response: { ok: boolean; workflow?: WorkflowItem; error?: string };
      };
      deleteWorkflow: {
        params: { id: number };
        response: { ok: boolean };
      };
      runWorkflowNow: {
        params: { id: number; input?: Record<string, unknown> };
        response: { ok: boolean; result?: WorkflowRunResult; error?: string };
      };
      listWorkflowRuns: {
        params: { workflowId: number; limit?: number };
        response: {
          runs: {
            id: number;
            status: string;
            trigger: string;
            error: string | null;
            startedAt: number;
            finishedAt: number | null;
          }[];
        };
      };

      // -----------------------------------------------------------------
      // 通知中心（后台跑完 / 需要授权 / 自动化结果）
      // -----------------------------------------------------------------
      listNotifications: {
        params: { limit?: number } | undefined;
        response: { notifications: AppNotification[]; unread: number };
      };
      markNotificationsRead: {
        params: { ids?: string[] } | undefined;
        response: { ok: boolean; unread: number };
      };
      clearNotifications: {
        params: undefined;
        response: { ok: boolean };
      };
      /**
       * 更新内容（安装包内 CHANGELOG 按版本切段）。
       * `since` = 升级前的版本，只返回比它新的版本段（跳版本升级会把中间版本一起列出）；
       * 不传 = 最近若干条，供「设置 → 关于 → 更新内容」回看历史。
       */
      getReleaseNotes: {
        params: { since?: string; limit?: number } | undefined;
        response: import("../changelog").ReleaseNotesResult;
      };
      /**
       * webview 回报「用户在看什么」（当前会话 + 窗口是否聚焦）。
       * 主进程据此决定后台跑完的回合要不要发通知 —— 它自己看不到界面状态。
       */
      setViewState: {
        params: { conversationId?: number | null; focused?: boolean } | undefined;
        response: { ok: boolean };
      };

      // -----------------------------------------------------------------
      // MCP 服务器管理
      // -----------------------------------------------------------------
      /** 服务器列表 + 当前连接状态（缓存里活着的才算已连接）。 */
      mcpListServers: {
        params: undefined;
        response: {
          servers: (McpServerConfig & { status?: { connected: boolean; toolCount: number } })[];
        };
      };
      /** 新建 / 编辑（带 id 为编辑）。 */
      mcpSaveServer: {
        params: { server: McpServerConfig };
        response: { ok: boolean; server: McpServerConfig };
      };
      mcpDeleteServer: {
        params: { id: number };
        response: { ok: boolean; error?: string };
      };
      mcpSetServerEnabled: {
        params: { id: number; enabled: boolean };
        response: { ok: boolean };
      };
      /** 连接并枚举工具。带 id 用库内配置，否则用传入的临时配置（保存前预检）。 */
      mcpTestServer: {
        params: { server: McpServerConfig };
        response: {
          ok: boolean;
          tools: { name: string; description: string }[];
          error?: string;
        };
      };
      /** 解析 Claude Desktop / Cursor 风格 mcp.json 文本，预览待导入服务器。 */
      mcpParseJson: {
        params: { text: string };
        response: { ok: boolean; servers: McpServerConfig[]; error?: string };
      };

      // 自建 MCP 工具包（Creator Mode 缺口）
      /** 逐个审批：只有自建工具可切换网关暴露，默认关闭。 */
      mcpSetGatewayExposure: {
        params: { id: number; exposed: boolean };
        response: { ok: boolean };
      };
      /** 导入工具包 JSON（落目录，仍需 Agent verify + register 才生效）。 */
      mcpImportToolPackage: {
        params: { json: string };
        response: { ok: boolean; id?: string; error?: string };
      };
      /**
       * 卸载自建工具包：MCP server 条目 + 工具包目录 + 自动生成的技能一次清掉。
       * 目录被占用时会返回 ok=false 且**保留**登记，可直接重试。
       */
      mcpUninstallToolPackage: {
        params: { id: string };
        response: {
          ok: boolean;
          removed?: { server: boolean; dir: boolean; skill: boolean };
          warnings?: string[];
          error?: string;
        };
      };

      // -----------------------------------------------------------------
      // MCP 生态市场（目录来自内置清单或 HTTPS 注册表；安装仍走 mcp_servers）
      // -----------------------------------------------------------------
      /** 目录列表：支持关键词、分类筛选与强制刷新。 */
      mcpMarketList: {
        params: { query?: string; category?: string; refresh?: boolean } | undefined;
        response: {
          entries: McpMarketEntry[];
          categories: { name: string; count: number }[];
          source: "bundled" | "registry";
          updatedAt: string;
          error?: string;
        };
      };
      /** 详情 + 是否已安装（同名服务器视为同一条）+ OAuth 授权状态。 */
      mcpMarketDetail: {
        params: { id: string };
        response: {
          entry: McpMarketEntry | null;
          installed: { id: number; enabled: boolean } | null;
          oauthStatus: McpOAuthStatus;
        };
      };
      /** 安装：credential 是手工令牌/路径；useOAuth 要求必须已有自动授权令牌。 */
      mcpMarketInstall: {
        params: { id: string; credential?: string; useOAuth?: boolean };
        response: {
          ok: boolean;
          server?: McpServerConfig;
          error?: string;
        };
      };
      /** 打开系统浏览器走 discovery → DCR → PKCE → 回环回调 → token 交换。 */
      mcpMarketOAuthStart: {
        params: { id: string };
        response: { ok: boolean; status: McpOAuthStatus; error?: string };
      };
      mcpMarketOAuthStatus: {
        params: { id: string };
        response: { status: McpOAuthStatus };
      };
      mcpMarketOAuthCancel: {
        params: { id: string };
        response: { ok: boolean };
      };
      mcpMarketOAuthDisconnect: {
        params: { id: string };
        response: { ok: boolean };
      };
      /** 注册表地址：不传 url 为查询，传空串为恢复内置目录。 */
      mcpMarketRegistry: {
        params: { url?: string } | undefined;
        response: { ok: boolean; url: string; error?: string };
      };

      // -----------------------------------------------------------------
      // 记忆（所有 Agent 共享的长期记忆库）
      // -----------------------------------------------------------------
      /** 记忆列表（可按关键词 / 分类 / 状态过滤，置顶与重要度优先）。 */
      memoryList: {
        params:
          | {
              query?: string;
              category?: MemoryCategory;
              status?: MemoryStatus | "all" | "open";
              limit?: number;
            }
          | undefined;
        response: { memories: MemoryEntry[] };
      };
      /** 新建 / 编辑（带 id 为编辑）。 */
      memorySave: {
        params: {
          memory: {
            id?: number;
            content: string;
            category?: MemoryCategory;
            tags?: string[];
            pinned?: boolean;
            importance?: number;
          };
        };
        response: { ok: boolean; memory: MemoryEntry };
      };
      memoryDelete: {
        params: { id: number };
        response: { ok: boolean };
      };
      /** 软删除的恢复走专用 RPC（restoreMemory）：重抽三元组 + 记 restored 审计，与归档恢复区分开。 */
      memoryRestore: {
        params: { id: number };
        response: { ok: boolean };
      };
      memorySetPinned: {
        params: { id: number; pinned: boolean };
        response: { ok: boolean };
      };
      /** 更改生命周期状态：确认待确认记忆 / 归档 / 恢复。 */
      memorySetStatus: {
        params: { id: number; status: MemoryStatus };
        response: { ok: boolean };
      };
      /** 待用户确认的 Agent 写入（开启「写入需确认」后出现）。 */
      memoryPending: {
        params: undefined;
        response: { memories: MemoryEntry[] };
      };
      /** 记忆统计（条数分布、检索命中率、合并与拦截次数、向量化进度）。 */
      memoryStats: {
        params: undefined;
        response: { stats: MemoryStats };
      };
      /** 记忆图谱：tag=标签共现地图，entity=三元组实体关系图（坐标主进程算好）。 */
      memoryGraph: {
        params: { mode?: MemoryGraphMode; maxNodes?: number } | undefined;
        response: { graph: MemoryGraphData };
      };
      /** 记忆审计流水（写入 / 合并 / 取代 / 归档 / 删除）。 */
      memoryEvents: {
        params: { limit?: number; memoryId?: number } | undefined;
        response: { events: MemoryEventEntry[] };
      };
      /** 生命周期维护：归档过期 / 长期未用的低价值记忆，补向量。 */
      memoryMaintain: {
        params: undefined;
        response: {
          hashed: number;
          expired: number;
          archived: number;
          consolidated: number;
          embedded: number;
        };
      };
      /** 导出全部记忆（JSON，可备份 / 迁移）。 */
      memoryExport: {
        params: undefined;
        response: { version: number; exportedAt: number; memories: MemoryEntry[] };
      };
      /** 导入记忆（逐条判重合并）。 */
      memoryImport: {
        params: { payload: unknown };
        response: { imported: number; merged: number; rejected: number; errors: string[] };
      };
      /** 外部 Agent 同步状态（各工具上下文文件是否已含托管区块）。 */
      memorySyncStatus: {
        params: undefined;
        response: { targets: MemorySyncStatus[] };
      };
      /** 一键同步 / 移除：把记忆写入（或从）目标工具的上下文文件托管区块。 */
      memorySyncApply: {
        params: { tools: string[]; remove?: boolean };
        response: { results: MemorySyncResult[] };
      };
      getAgentWorkspace: {
        params: undefined;
        response: { workspace: string; isDefault: boolean };
      };
      // 实时语音通话（本地 ASR + agent + TTS / 云端 Qwen Realtime）
      voicecallPreflight: {
        params: undefined;
        response: VoiceCallPreflight;
      };
      // 能力总览（Agent 首屏空态卡）：五项能力三态（本地/在线/未配置）
      getCapabilityOverview: {
        params: undefined;
        response: { items: CapabilityOverview };
      };
      voicecallStart: {
        params: { conversationId?: number; provider?: "local" | "cloud" };
        response: { ok: boolean; conversation?: Conversation; error?: string };
      };
      voicecallPushAudio: {
        params: { conversationId: number; wavBase64: string; format?: "wav" | "pcm" };
        response: { ok: boolean };
      };
      voicecallEndUtterance: {
        params: { conversationId: number };
        response: { ok: boolean; text?: string; error?: string };
      };
      voicecallInterrupt: {
        params: { conversationId: number };
        response: { ok: boolean };
      };
      voicecallStop: {
        params: { conversationId: number };
        response: { ok: boolean };
      };
      voicecallGetProviderConfig: {
        params: undefined;
        response: { config: RealtimeProviderConfig };
      };
      voicecallSaveProviderConfig: {
        params: {
          provider?: "local" | "cloud";
          /** 选中的云厂商：API Key 从厂商行取（页面不再手填）。 */
          providerId?: string;
          apiKey?: string;
          baseUrl?: string;
          model?: string;
          voice?: string;
        };
        response: { ok: boolean };
      };
      voicecallDebug: {
        params: { line: string };
        response: { ok: boolean };
      };
      voicecallTestRealtime: {
        params: {
          apiKey?: string;
          baseUrl?: string;
          model?: string;
          voice?: string;
        };
        response: { ok: boolean; error?: string; latencyMs?: number };
      };
      // AI 实时同声传译（语音通话 + 翻译 + RAG + LLM 思考回答）
      simulPreflight: {
        params: undefined;
        response: SimulPreflight;
      };
      simulStart: {
        params: { conversationId?: number; participants: Participant[] };
        response: { ok: boolean; conversation?: Conversation; error?: string };
      };
      simulPushAudio: {
        params: {
          conversationId: number;
          participantId: string;
          wavBase64: string;
          format?: "wav" | "pcm";
        };
        response: { ok: boolean };
      };
      simulEndUtterance: {
        params: { conversationId: number; participantId: string };
        response: { ok: boolean; text?: string; error?: string };
      };
      simulInterrupt: {
        params: { conversationId: number };
        response: { ok: boolean };
      };
      simulStop: {
        params: { conversationId: number };
        response: { ok: boolean };
      };
      simulUpdateParticipants: {
        params: { conversationId: number; participants: Participant[] };
        response: { ok: boolean };
      };
      simulAudioStart: {
        params: undefined;
        response: { ok: boolean; error?: string; already?: boolean };
      };
      simulAudioStop: {
        params: undefined;
        response: { ok: boolean };
      };
      openDirectoryDialog: {
        params: undefined;
        response: { path: string };
      };
      stageChatImages: {
        params: { conversationId: number; paths: string[] };
        response: { images: { ref: string; url: string }[] };
      };
      stageChatImageFromData: {
        params: { conversationId: number; items: { dataBase64: string; ext: string }[] };
        response: { images: { ref: string; url: string }[] };
      };
      stageChatFiles: {
        params: { conversationId: number; paths: string[] };
        response: { files: { name: string; content: string }[] };
      };
      discardChatImage: {
        params: { ref: string };
        response: { ok: boolean };
      };
      // 模型市场：检索 / 列仓库文件（ModelScope 与 HuggingFace 共用同一组接口，
      // 由 `source` 决定请求打到哪个平台，返回值里的 source/formats 决定 UI 怎么标注）。
      searchMarketModels: {
        params: { query: string; page?: number; source?: ModelSource; format?: SearchFormat };
        response: MarketSearchResult;
      };
      listModelFiles: {
        params: { repo: string; source?: ModelSource };
        response: { files: MarketFile[] };
      };
      listDownloads: {
        params: undefined;
        response: { tasks: DownloadTask[] };
      };
      /** 正在下载的引擎（llama.cpp / whisper.cpp / audio.cpp）快照，首屏与刷新后补推用。 */
      getEngineDownloads: {
        params: undefined;
        response: EngineDownloadProgress[];
      };
      startModelDownload: {
        params: {
          repo: string;
          fileName: string;
          category?: ModelCategory;
          source?: ModelSource;
          /** 市场列表已知的字节数：用于「小文件先下」排队，省一次探测。 */
          size?: number | null;
          /** 用户单独点的文件插队优先（批量下载不传）。 */
          explicit?: boolean;
        };
        response: { task: DownloadTask };
      };
      pauseModelDownload: {
        params: { id: string };
        response: { ok: boolean };
      };
      resumeModelDownload: {
        params: { id: string };
        response: { ok: boolean };
      };
      cancelModelDownload: {
        params: { id: string };
        response: { ok: boolean };
      };
      removeDownload: {
        params: { id: string };
        response: { ok: boolean };
      };
      listInstalledModels: {
        params: undefined;
        response: { models: InstalledModel[] };
      };
      toggleFavoriteModel: {
        params: { path: string };
        response: { ok: boolean };
      };
      setActiveModel: {
        params: { path: string };
        response: { ok: boolean; error?: string };
      };
      deleteLocalModel: {
        params: { path: string };
        response: { ok: boolean; error?: string; freed?: number };
      };
      importModelFile: {
        params: { sourcePath: string };
        response: { ok: boolean; path?: string; error?: string };
      };
      getModelDirs: {
        params: undefined;
        response: {
          dirs: string[];
          /** 每个扫描目录的详情（模型数 / 体积），用于"本地模型目录"管理。 */
          entries: {
            path: string;
            kind: "primary" | "extra" | "hf-cache" | "lm-studio";
            exists: boolean;
            count: number;
            size: number;
          }[];
        };
      };
      scanModelDir: {
        params: { dir: string };
        response: {
          ok: boolean;
          error?: string;
          count: number;
          totalSize: number;
          files: { name: string; repo: string; size: number; kind: string }[];
        };
      };
      addModelDir: {
        params: { dir: string };
        response: { ok: boolean; error?: string; count?: number };
      };
      removeModelDir: {
        params: { dir: string };
        response: { ok: boolean; error?: string };
      };
      getAboutInfo: {
        params: undefined;
        response: {
          version: string;
          channel: string;
          sessionStartedAt: number;
          basePath: string;
          dataDir: string;
          /** 当前版本的构建/安装时间（version.json mtime）；源码运行为 null。 */
          buildDate: number | null;
        };
      };
      /**
       * Casdoor 统一登录：启动登录门 / 侧栏入口消费的登录态快照。
       * `loginConfigured` = auth-config 已填 clientId，未配置时 UI 提示先完成对接。
       */
      authGetStatus: {
        params: undefined;
        response: import("../../shared/auth-types").AuthStatus;
      };
      /** 打开应用内 Casdoor 授权窗口并等待回环回调；结果含错误码供 UI 分文案。 */
      authLoginStart: {
        params: undefined;
        response:
          | { ok: true; user: import("../../shared/auth-types").AuthUserProfile }
          | {
              ok: false;
              errorCode: import("../../shared/auth-types").AuthLoginErrorCode;
              error: string;
            };
      };
      /** 清除本地登录凭据 + 进程内清理应用内登录会话 Cookie（不打开任何窗口）。 */
      authLogout: {
        params: undefined;
        response: { ok: boolean };
      };
      // Benchmark（速度扫描 + 能力评测：异步任务 + 历史记录）
      startBenchmark: {
        params: BenchmarkParams;
        response: { runId: string } | { error: string };
      };
      getBenchmarkRun: {
        params: { runId: string };
        response: { run: BenchmarkRunState | null };
      };
      cancelBenchmark: {
        params: { runId: string };
        response: { ok: boolean };
      };
      listBenchmarkRecords: {
        params: undefined;
        response: { records: BenchmarkRecordRow[] };
      };
      deleteBenchmarkRecord: {
        params: { id: number };
        response: { ok: boolean };
      };
      clearBenchmarkRecords: {
        params: undefined;
        response: { ok: boolean };
      };
      /** Agent 完成率统计（真实成功指标：ok / 总轮次，按模型 / 引擎 / 日期对比）。 */
      getAgentOutcomeStats: {
        params: { days?: number };
        response: AgentOutcomeStats;
      };
      /** 能力评测套件清单（含题库下载状态）。 */
      getEvalSuites: {
        params: undefined;
        response: { suites: EvalSuiteInfo[] };
      };
      // Voice (TTS / ASR / voice cloning)
      listVoiceRecords: {
        params: { kind?: VoiceRecordKind } | undefined;
        response: { records: VoiceRecordRow[] };
      };
      deleteVoiceRecord: {
        params: { id: number };
        response: { ok: boolean };
      };
      stageAudio: {
        params: { paths: string[] };
        response: { files: { ref: string; url: string }[] };
      };
      runTTS: {
        params: {
          text: string;
          voice?: string;
          model?: string;
          base?: string;
          referenceAudioRef?: string;
        };
        response: { record: VoiceRecordRow };
      };
      runASR: {
        params: { audioRef: string; model?: string };
        response: { record: VoiceRecordRow };
      };
      listVoiceClones: {
        params: undefined;
        response: { clones: VoiceClone[] };
      };
      createVoiceClone: {
        params: { name: string; audioRef: string; model?: string };
        response: { clone: VoiceClone };
      };
      deleteVoiceClone: {
        params: { id: string };
        response: { ok: boolean };
      };
      // TTS model launcher (Edge TTS + vLLM-deployable TTS models)
      listTTSModels: {
        params: undefined;
        response: { models: TTSModelInfo[] };
      };
      downloadTTSModel: {
        params: { id: string };
        response: { ok: boolean; error?: string };
      };
      cancelTTSModelDownload: {
        params: { id: string };
        response: { ok: boolean };
      };
      enableTTSModel: {
        params: { id: string; enabled: boolean };
        response: { ok: boolean };
      };
      listEdgeVoices: {
        params: undefined;
        response: { voices: EdgeVoice[] };
      };
      listTTSHttpVoices: {
        params: undefined;
        response: { voices: { id: string; name: string; desc?: string }[] };
      };
      runTTSEdge: {
        params: { text: string; voice: string };
        response: { record: VoiceRecordRow };
      };
      getTTSProviderConfig: {
        params: undefined;
        response: {
          config: { providerId: string; base: string; apiKey: string; model: string };
        };
      };
      /** 语音页只写「厂商 + 模型」：地址 / 密钥由服务商行提供。 */
      saveTTSProviderConfig: {
        params: { providerId?: string; model?: string };
        response: { ok: boolean };
      };
      listProviderModels: {
        /**: `kind` = 这个场景要的模型分类（tts / asr / image / chat）：只列该类模型。 */
        params: { base?: string; apiKey?: string; kind?: ModelCategory } | undefined;
        response: { models: string[]; relaxed?: boolean; error?: string };
      };
      // Local ASR (whisper.cpp engine + remote fallback)
      listAsrModels: {
        params: undefined;
        response: { models: AsrModelItem[] };
      };
      getAsrStatus: {
        params: undefined;
        response: AsrStatus;
      };
      downloadWhisperEngine: {
        params: undefined;
        response: { ok: boolean; error?: string; version?: string };
      };
      startAsr: {
        params: { model?: string } | undefined;
        response: { ok: boolean; error?: string };
      };
      stopAsr: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      transcribeAudio: {
        params: {
          audioRef?: string;
          wavBase64?: string;
          model?: string;
          save?: boolean;
          source?: "auto" | "local" | "remote";
          diarize?: boolean;
          /** 识别语言码（zh/en/…）；auto/空 表示由 whisper 自动检测。 */
          language?: string;
        };
        response: {
          text: string;
          engine: string;
          segments?: AsrSegment[];
          hasSpeakers?: boolean;
          record?: VoiceRecordRow;
          error?: string;
        };
      };
      getASRProviderConfig: {
        params: undefined;
        response: {
          config: { providerId: string; base: string; apiKey: string; model: string };
        };
      };
      saveASRProviderConfig: {
        params: { providerId?: string; model?: string };
        response: { ok: boolean };
      };
      // Local ASR engine (audio.cpp)
      listAsrAudioCppModels: {
        params: undefined;
        response: { models: AsrAudioCppModelInfo[]; error?: string };
      };
      getAsrAudioCppStatus: {
        params: undefined;
        response: AsrAudioCppStatus;
      };
      startAsrAudioCpp: {
        params: { modelId: string };
        response: { ok: boolean; error?: string };
      };
      stopAsrAudioCpp: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      deleteAsrAudioCppModel: {
        params: { modelId: string };
        response: { ok: boolean; error?: string };
      };
      // Local TTS engine (audio.cpp)
      listTtsLocalModels: {
        params: undefined;
        response: { models: TtsLocalModelInfo[] };
      };
      getTtsLocalStatus: {
        params: undefined;
        response: TtsLocalStatus;
      };
      downloadTtsLocalEngine: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      startTtsLocal: {
        params: { modelId: string } | undefined;
        response: { ok: boolean; error?: string };
      };
      stopTtsLocal: {
        params: undefined;
        response: { ok: boolean };
      };
      deleteTtsLocalModel: {
        params: { modelId: string };
        response: { ok: boolean };
      };
      runTTSLocal: {
        params: {
          text: string;
          voice?: string;
          emotion?: string;
          language?: string;
          instruct?: string;
          model?: string;
        };
        response: { record: VoiceRecordRow };
      };
      // OCR（Tesseract 本地引擎 + VLM 服务）
      listOcrModels: {
        params: undefined;
        response: { models: OcrLangModelInfo[]; error?: string };
      };
      getOcrStatus: {
        params: undefined;
        response: OcrStatus;
      };
      downloadOcrModel: {
        params: { modelId: string };
        response: { ok: boolean; error?: string };
      };
      startOcr: {
        params: { modelId: string };
        response: { ok: boolean; error?: string };
      };
      stopOcr: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      /** 一键安装 tesseract 引擎（brew install，日志经 tesseractInstallLog 推送）。 */
      installTesseractEngine: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      deleteOcrModel: {
        params: { modelId: string };
        response: { ok: boolean };
      };
      stageOcrImage: {
        params: { paths: string[] };
        response: { files: { ref: string; url: string }[] };
      };
      runOcr: {
        params: { imageRef: string; model?: string; psm?: number };
        response: { result?: OcrResult; error?: string };
      };
      runOcrVlm: {
        params: { imageRef: string; profileId?: string; source?: "local" | "remote" };
        response: { result?: OcrVlmResult; error?: string };
      };
      getOcrProviderConfig: {
        params: undefined;
        response: { config: OcrProviderConfig };
      };
      saveOcrProviderConfig: {
        params: { providerId?: string; model?: string };
        response: { ok: boolean };
      };
      listOcrProviderModels: {
        params: { base?: string; apiKey?: string } | undefined;
        response: { models: string[]; relaxed?: boolean; error?: string };
      };
      // PaddleOCR（本地 PP-OCRv6 引擎）
      getPpOcrStatus: {
        params: undefined;
        response: PpOcr.PpOcrStatus;
      };
      downloadPpOcrEngine: {
        params: undefined;
        response: { ok: boolean; error?: string; version?: string };
      };
      startPpOcr: {
        params: { modelSize?: PpOcrModelSize };
        response: { ok: boolean; error?: string; already?: boolean };
      };
      stopPpOcr: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      /** 下载指定档位的 PP-OCRv6 模型（det+rec，缺哪个下哪个；分片断点续传）。 */
      downloadPpOcrModels: {
        params: { modelSize: PpOcrModelSize };
        response: { ok: boolean; canceled?: boolean; error?: string };
      };
      /** 取消进行中的模型下载（保留分片，可后续续传）。 */
      cancelPpOcrModelDownload: {
        params: { modelSize: PpOcrModelSize };
        response: { ok: boolean; error?: string };
      };
      /** 清空指定档位的未完成分片（重新下载前把半成品清掉）。 */
      deletePpOcrPartialModels: {
        params: { modelSize: PpOcrModelSize };
        response: { ok: boolean; error?: string };
      };
      /** 清理引擎残留（删除虚拟环境，保留已下载模型），装坏后可重置重装。 */
      cleanupPpOcrEngine: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      /** 删除指定档位的全部模型文件（含半成品分片），可重新下载。 */
      deletePpOcrModels: {
        params: { modelSize: PpOcrModelSize };
        response: { ok: boolean; error?: string };
      };
      runPpOcr: {
        params: { imageRef: string; modelSize?: PpOcrModelSize };
        response: { result?: OcrResult; error?: string };
      };
      // JEV 校准评估引擎（本地 Skywork-Reward-V2，闭源 JEV 的开源内置替代）
      getJevStatus: {
        params: undefined;
        response: {
          engineInstalled: boolean;
          engineVersion: string | null;
          pythonFound: boolean;
          pythonPath: string | null;
          modelRepo: string;
          modelReady: boolean;
          workerRunning: boolean;
        };
      };
      installJevEngine: {
        params: undefined;
        response: { ok: boolean; error?: string; version?: string };
      };
      /** 下载/补全 JEV 模型文件（走 DownloadManager，hf-mirror 优先，断点续传）。 */
      downloadJevModel: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      startJev: {
        params: undefined;
        response: { ok: boolean; error?: string; already?: boolean };
      };
      stopJev: {
        params: undefined;
        response: { ok: boolean };
      };
      cleanupJevEngine: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      /** 自检：一道固定「好/坏答案」选择题，验证 RM 排序正确且报告耗时。 */
      jevSelfTest: {
        params: undefined;
        response: {
          ok: boolean;
          error?: string;
          code?: string;
          probs?: { good: number; bad: number };
          seconds?: number;
        };
      };
      // 工具路由器（小模型 choice 路由：预判工具 → 裁剪工具集 → 加速首字）
      getRouterStatus: {
        params: undefined;
        response: {
          mode: "off" | "shadow" | "trim";
          modelPath: string;
          modelExists: boolean;
          serverRunning: boolean;
          serverStarting: boolean;
          serverPort: number | null;
          adopted: boolean;
        };
      };
      /** 自检：一道固定「该用哪个工具」选择题，验证分类链路与耗时。 */
      routerSelfTest: {
        params: undefined;
        response: {
          ok: boolean;
          error?: string;
          code?: string;
          topTool?: string;
          probs?: Record<string, number>;
          confidence?: number;
          seconds?: number;
        };
      };
      stopRouterServer: {
        params: undefined;
        response: { ok: boolean };
      };
      // AI 生图
      stageEditImage: {
        params: { paths: string[] };
        response: { files: { ref: string; url: string }[] };
      };
      generateImage: {
        params: {
          prompt: string;
          negativePrompt?: string;
          width?: number;
          height?: number;
          count?: number;
          seed?: number;
          steps?: number;
          model?: string;
          quantize?: number;
          /** AI 修图：参考图 ref（images 目录内）。 */
          referenceImageRef?: string;
          config?: Partial<ImageGenConfig>;
        };
        response: { records: ImageRecordRow[]; error?: string };
      };
      listImageRecords: {
        params: { limit?: number } | undefined;
        response: { records: ImageRecordRow[] };
      };
      deleteImageRecord: {
        params: { id: number };
        response: { ok: boolean };
      };
      getImageGenConfig: {
        params: undefined;
        response: { config: ImageGenConfig };
      };
      saveImageGenConfig: {
        params: Partial<ImageGenConfig>;
        response: { ok: boolean };
      };
      listImageGenModels: {
        params: { backend?: ImageGenBackend; base?: string; apiKey?: string } | undefined;
        response: { models: string[]; relaxed?: boolean; error?: string };
      };
      /** Agent 生图弹窗：用户点了确认 / 取消后回传，主进程继续那次工具调用。 */
      resolveMediaSetup: {
        params: {
          id: string;
          action: "confirm" | "cancel";
          backend?: string;
          model?: string;
          /** 云端生图选中的服务商（地址 / 密钥由服务商行提供）。 */
          providerId?: string;
          comfyBase?: string;
        };
        response: { ok: boolean };
      };
      /** Agent 生图弹窗里的「扫描模型」：用表单当前值探测，不落盘配置。 */
      scanMediaSetupCandidates: {
        params:
          | { kind?: string; backend?: string; base?: string; apiKey?: string; providerId?: string }
          | undefined;
        response: { candidates: MediaSetupCandidate[]; error?: string };
      };
      // AI 视频生成（comfyui 本地 / minimax / seedance 云端，提交任务 + 轮询）
      submitVideoGeneration: {
        params: {
          prompt: string;
          negativePrompt?: string;
          duration?: number;
          ratio?: string;
          resolution?: string;
          seed?: number;
          steps?: number;
          cfg?: number;
          model?: string;
          /** 图生视频首帧（images 目录内 ref，仅云端后端支持）。 */
          firstFrameRef?: string;
          watermark?: boolean;
          config?: Partial<VideoGenConfig>;
        };
        response: { record?: VideoRecordRow; error?: string };
      };
      pollVideoRecords: {
        params: { ids: number[] };
        response: { records: VideoRecordRow[] };
      };
      listVideoRecords: {
        params: { limit?: number } | undefined;
        response: { records: VideoRecordRow[] };
      };
      deleteVideoRecord: {
        params: { id: number };
        response: { ok: boolean };
      };
      getVideoGenConfig: {
        params: undefined;
        response: { config: VideoGenConfig };
      };
      saveVideoGenConfig: {
        params: Partial<VideoGenConfig>;
        response: { ok: boolean };
      };
      listVideoGenModels: {
        params: { backend?: VideoGenBackend; base?: string; providerId?: string } | undefined;
        response: {
          models: string[];
          checkpoints: string[];
          clips: string[];
          vaes: string[];
          error?: string;
        };
      };
      // Pixelle-Video 本地引擎（worker 化，stdio JSON-lines 协议）
      getPixelleStatus: {
        params: undefined;
        response: PixelleStatus;
      };
      installPixelleEngine: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      cleanupPixelleEngine: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      stopPixelleWorker: {
        params: undefined;
        response: { ok: boolean };
      };
      // MLX 本地生图引擎（mflux）
      getMlxGenStatus: {
        params: undefined;
        response: MlxGenStatus;
      };
      downloadMlxGenEngine: {
        params: undefined;
        response: { ok: boolean; error?: string; version?: string };
      };
      listMlxGenModels: {
        params: undefined;
        response: { models: MlxModelInfo[] };
      };
      downloadMlxModel: {
        params: { modelId: string };
        response: { ok: boolean; error?: string };
      };
      /** 已下载（可生成）的 MLX 模型 id 列表。 */
      getDownloadedMlxModels: {
        params: undefined;
        response: { downloaded: string[] };
      };
      /** 各模型持久化的下载进度（UI 据此展示「继续下载（已下载 X%）」）。 */
      getMlxModelDownloadStates: {
        params: undefined;
        response: { states: MlxModelDownloadState[] };
      };
      /** 启动常驻生图 worker（加载模型到内存，之后生图快）。 */
      startMlxModel: {
        params: { modelId: string; quantize?: number };
        response: { ok: boolean; error?: string; already?: boolean };
      };
      /** 停止常驻 worker，释放内存。 */
      stopMlxModel: {
        params: undefined;
        response: { ok: boolean };
      };
      /** 当前已启动（常驻）的模型，无则 null。 */
      getMlxActiveModel: {
        params: undefined;
        response: { active: { modelId: string; quantize: number } | null };
      };

      // -----------------------------------------------------------------
      // Diffusers 本地生图引擎（跨平台，CUDA / Intel XPU / CPU）
      // -----------------------------------------------------------------
      getDiffusersGenStatus: {
        params: undefined;
        response: DiffusersGenStatus;
      };
      downloadDiffusersEngine: {
        params: undefined;
        response: { ok: boolean; error?: string; version?: string };
      };
      listDiffusersGenModels: {
        params: undefined;
        response: { models: DiffusersModelInfo[] };
      };
      downloadDiffusersModel: {
        params: { modelId: string };
        response: { ok: boolean; error?: string };
      };
      /** 已下载（可生成）的预设模型 id 列表。 */
      getDownloadedDiffusersModels: {
        params: undefined;
        response: { downloaded: string[] };
      };
      /** 启动常驻生图 worker。 */
      startDiffusersModel: {
        params: { modelId: string };
        response: { ok: boolean; error?: string; already?: boolean };
      };
      /** 停止常驻 worker。 */
      stopDiffusersModel: {
        params: undefined;
        response: { ok: boolean };
      };
      /** 当前已启动（常驻）的模型。 */
      getDiffusersActiveModel: {
        params: undefined;
        response: { active: { modelId: string } | null };
      };

      // -----------------------------------------------------------------
      // vLLM / SGLang 引擎一键安装（venv + pip）
      // -----------------------------------------------------------------
      getVllmInstallStatus: {
        params: undefined;
        response: VllmInstall.VllmInstallStatus;
      };
      downloadVllmEngine: {
        params: undefined;
        response: { ok: boolean; error?: string; version?: string };
      };
      cleanupVllmEngine: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      getSglangInstallStatus: {
        params: undefined;
        response: SglangInstall.SglangInstallStatus;
      };
      downloadSglangEngine: {
        params: undefined;
        response: { ok: boolean; error?: string; version?: string };
      };
      cleanupSglangEngine: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };

      // -----------------------------------------------------------------
      // Skills 管理（参照 skills-manager 移植）
      // -----------------------------------------------------------------
      /** 工具列表（53 内置 + 自定义，含安装检测/启停/中央库同根标记）。 */
      skillsGetTools: {
        params: undefined;
        response: { tools: ToolInfo[] };
      };
      skillsSetToolEnabled: {
        params: { tool: string; enabled: boolean };
        response: { ok: boolean };
      };
      skillsSetAllToolsEnabled: {
        params: { enabled: boolean };
        response: { ok: boolean };
      };
      skillsSetCustomToolPath: {
        params: { tool: string; path: string | null };
        response: { ok: boolean };
      };
      skillsAddCustomTool: {
        params: {
          key: string;
          name: string;
          skillsDir: string;
          projectSkillsDir?: string;
          category: "coding" | "lobster";
        };
        response: { ok: boolean; error?: string };
      };
      skillsRemoveCustomTool: {
        params: { key: string };
        response: { ok: boolean };
      };
      /** 中央库信息（路径 / 技能数 / 体积 / 警告）。 */
      skillsGetCentralInfo: {
        params: undefined;
        response: SkillsCentralInfo;
      };
      skillsSetCentralPath: {
        params: { path: string };
        response: { ok: boolean; info: SkillsCentralInfo };
      };
      /** 重建索引（磁盘 → DB 收编，git pull 恢复后调用）。 */
      skillsReindex: {
        params: undefined;
        response: { added: string[]; removed: string[] };
      };
      /** 我的技能列表（含 target 实时同步状态）。 */
      skillsList: {
        params: undefined;
        response: { skills: ManagedSkill[] };
      };
      skillsGetDoc: {
        params: { skillId: string };
        response: { markdown: string | null };
      };
      skillsDelete: {
        params: { ids: string[] };
        response: { ok: boolean; errors: string[] };
      };
      skillsSetTags: {
        params: { skillId: string; tags: string[] };
        response: { ok: boolean };
      };
      skillsGetAllTags: {
        params: undefined;
        response: { tags: string[] };
      };
      skillsRenameTag: {
        params: { from: string; to: string };
        response: { ok: boolean };
      };
      skillsDeleteTag: {
        params: { tag: string };
        response: { ok: boolean };
      };
      /** 编辑精选：内置策展清单（含安装状态），一键从上游 Git 仓库安装。 */
      skillsCuratedList: {
        params: undefined;
        response: { skills: CuratedSkill[] };
      };
      skillsInstallCurated: {
        params: { id: string };
        response: { ok: boolean; id?: string; error?: string };
      };
      /** skills.sh 市场：榜单（alltime/trending/hot）。 */
      skillsMarketLeaderboard: {
        params: { board: "alltime" | "trending" | "hot" };
        response: { skills: SkillsShSkill[] };
      };
      skillsMarketSearch: {
        params: { query: string; limit?: number };
        response: { skills: SkillsShSkill[] };
      };
      skillsInstallFromMarket: {
        params: { source: string; skillId: string };
        response: { ok: boolean; id?: string; error?: string };
      };
      /** 市场卡片详情：拉 skills.sh 上渲染好的 SKILL.md 正文。 */
      skillsMarketDetail: {
        params: { source: string; skillId: string };
        response: { markdown: string | null };
      };
      /** 详情正文翻成中文（当前对话模型，后台一次性通道）；失败给 reason，前端显示原文。 */
      skillsMarketTranslate: {
        params: { source: string; skillId: string };
        response: { ok: boolean; markdownZh?: string; reason?: string };
      };
      skillsCancelInstall: {
        params: { ref: string };
        response: { ok: boolean };
      };
      /** Git URL 导入：预览仓库内的全部 skill 目录。 */
      skillsGitPreview: {
        params: { url: string };
        response: { ok: boolean; tempDir?: string; skills?: GitPreviewItem[]; error?: string };
      };
      skillsGitConfirm: {
        params: { url: string; tempDir: string; items: { relPath: string; name: string }[] };
        response: { ok: boolean; installed: string[]; errors: string[] };
      };
      skillsGitCancelPreview: {
        params: { tempDir: string };
        response: { ok: boolean };
      };
      /** 本地导入：目录 / .zip / .skill。 */
      skillsInstallLocal: {
        params: { path: string; name?: string };
        response: { ok: boolean; id?: string; error?: string };
      };
      skillsBatchImportFolder: {
        params: { path: string };
        response: { installed: string[]; errors: string[] };
      };
      skillsCheckUpdates: {
        params: { ids?: string[] };
        response: { statuses: SkillUpdateStatusView[] };
      };
      skillsUpdateSkill: {
        params: { skillId: string };
        response: { ok: boolean; error?: string; unchanged?: boolean };
      };
      /** 扫描已启用工具目录里已有的技能（收编用）。 */
      skillsScanDiscovered: {
        params: undefined;
        response: { groups: DiscoveredSkillGroup[] };
      };
      skillsImportDiscovered: {
        params: { name: string; paths: string[]; removeOriginal: boolean };
        response: { ok: boolean; id?: string; error?: string };
      };
      skillsImportAllDiscovered: {
        params: { groups: DiscoveredSkillGroup[]; removeOriginal: boolean };
        response: { installed: string[]; errors: string[] };
      };
      /** 同步：技能 → 工具（needConfirm = 目标被外部目录占用）。 */
      skillsSyncToTool: {
        params: { skillId: string; tool: string; overwrite?: boolean };
        response: { ok: boolean; error?: string; needConfirm?: boolean };
      };
      skillsUnsyncFromTool: {
        params: { skillId: string; tool: string };
        response: { ok: boolean; error?: string };
      };
      skillsGetSyncMode: {
        params: undefined;
        response: { mode: "symlink" | "copy" };
      };
      skillsSetSyncMode: {
        params: { mode: "symlink" | "copy" };
        response: { ok: boolean };
      };
      /** 场景（预设）。 */
      skillsListPresets: {
        params: undefined;
        response: { presets: PresetView[] };
      };
      skillsCreatePreset: {
        params: { name: string; description?: string | null; icon?: string | null };
        response: { id: string };
      };
      skillsUpdatePreset: {
        params: { id: string; name: string; description?: string | null; icon?: string | null };
        response: { ok: boolean };
      };
      skillsDeletePreset: {
        params: { id: string };
        response: { ok: boolean; error?: string };
      };
      skillsAddSkillsToPreset: {
        params: { presetId: string; skillIds: string[] };
        response: { ok: boolean };
      };
      skillsRemoveSkillFromPreset: {
        params: { presetId: string; skillId: string };
        response: { ok: boolean };
      };
      skillsApplyPreset: {
        params: { presetId: string };
        response: { ok: boolean; deployed: number; undeployed: number; errors: string[] };
      };
      skillsApplyPresetToAgents: {
        params: { presetId: string; mode: "add" | "remove" };
        response: { ok: boolean; count: number; errors: string[] };
      };
      skillsTogglePresetSkillTool: {
        params: { presetId: string; skillId: string; tool: string; enabled: boolean };
        response: { ok: boolean; error?: string };
      };
      skillsSetActivePreset: {
        params: { presetId: string };
        response: { ok: boolean };
      };
      /** Git 备份。 */
      skillsBackupStatus: {
        params: undefined;
        response: { status: SkillsBackupStatus };
      };
      skillsBackupInit: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      skillsBackupSetRemote: {
        params: { url: string; pat?: string };
        response: { ok: boolean; error?: string };
      };
      skillsBackupCommit: {
        params: { message?: string };
        response: { ok: boolean; error?: string };
      };
      skillsBackupPush: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      skillsBackupPull: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      skillsBackupSetAuto: {
        params: { enabled: boolean };
        response: { ok: boolean };
      };
      skillsSnapshots: {
        params: undefined;
        response: { snapshots: { tag: string; date: string; subject: string }[] };
      };
      skillsCreateSnapshot: {
        params: { name?: string };
        response: { ok: boolean; tag?: string; error?: string };
      };
      skillsRestoreSnapshot: {
        params: { tag: string };
        response: { ok: boolean; error?: string };
      };
      skillsResolveConflict: {
        params: { keep: "local" | "remote" };
        response: { ok: boolean; error?: string };
      };
      skillsSizeReport: {
        params: undefined;
        response: { totalBytes: number; oversized: { id: string; bytes: number }[] };
      };
      /** 项目级管理。 */
      skillsListProjects: {
        params: undefined;
        response: { projects: ProjectView[] };
      };
      skillsAddProject: {
        params: { path: string };
        response: { ok: boolean; id?: string; error?: string; created?: string[] };
      };
      skillsRemoveProject: {
        params: { id: string };
        response: { ok: boolean };
      };
      skillsScanProjects: {
        params: { root: string };
        response: { projects: { path: string; agentDirs: string[] }[] };
      };
      skillsGetProjectSkills: {
        params: { projectId: string };
        response: { skills: ProjectSkillView[]; agentDirs: string[] };
      };
      skillsProjectImportToCenter: {
        params: { projectId: string; relDir: string };
        response: { ok: boolean; id?: string; error?: string };
      };
      skillsProjectExportFromCenter: {
        params: { projectId: string; skillId: string; agentRel?: string };
        response: { ok: boolean; error?: string };
      };
      skillsProjectUpdateToCenter: {
        params: { projectId: string; relDir: string };
        response: { ok: boolean; id?: string; error?: string };
      };
      skillsProjectToggleSkill: {
        params: { projectId: string; relDir: string; enabled: boolean };
        response: { ok: boolean; error?: string };
      };
      skillsProjectDeleteSkill: {
        params: { projectId: string; relDir: string };
        response: { ok: boolean; error?: string };
      };
      skillsGetProjectSkillDoc: {
        params: { projectId: string; relDir: string };
        response: { markdown: string | null };
      };
      /** 在系统文件管理器中打开目录（path="central" 时打开中央库内 skillId 子目录）。 */
      skillsOpenFolder: {
        params: { path: string; skillId?: string };
        response: { ok: boolean; error?: string };
      };
      /**
       * Skill 自演进评分：按 E/U/F 给所有技能打分，低分在前（先看谁该改）。
       * 装了却从未被用过的技能也会出现在末尾（utilization=0），正是清理对象。
       */
      skillsEvolutionScores: {
        params: undefined;
        response: { scores: SkillScore[] };
      };
      /** 单个技能的改进建议：综合分、最近失败原因、已知反模式、确定性改写建议。 */
      skillsEvolutionDetail: {
        params: { skillId: string };
        response: SkillImprovement;
      };
      /** 某技能的使用流水（成功/失败/反馈），排障用。 */
      skillsEvolutionUsage: {
        params: { skillId: string };
        response: { usage: { outcome: string; note: string | null; createdAt: number }[] };
      };
      /**
       * 本次移植的各子系统运行快照：记忆演化统计 + 最近认知更新、内核完整性、最近决策账本。
       * 给管理界面一个"Agent 现在为什么这么想 / 内核是否完好"的总览入口。
       */
      agentEvolutionStatus: {
        params: undefined;
        response: {
          memory: { stats: Record<string, unknown>; reflections: unknown[] };
          kernel: { ok: boolean; error: string | null };
          decisions: unknown[];
        };
      };
      // ---- 知识库（本地 RAG） ----
      kbList: {
        params: undefined;
        response: { kbs: Knowledge.KbView[] };
      };
      kbCreate: {
        params: {
          name: string;
          description?: string;
          embeddingModel?: string;
          rerankModel?: string;
        };
        response: { kb: Knowledge.KbView };
      };
      kbUpdate: {
        params: { id: number; patch: Knowledge.KbUpdatePatch };
        response: { kb: Knowledge.KbView; embeddingsReset: boolean };
      };
      kbDelete: {
        params: { id: number };
        response: { ok: boolean };
      };
      kbDocList: {
        params: { kbId: number };
        response: { docs: Knowledge.KbDocView[] };
      };
      kbAddFiles: {
        params: { kbId: number; paths: string[] };
        response: { docs: Knowledge.KbDocView[] };
      };
      kbAddFolder: {
        params: { kbId: number; path: string };
        response: { docs: Knowledge.KbDocView[]; skipped: number };
      };
      kbAddNote: {
        params: { kbId: number; title: string; content: string };
        response: { doc: Knowledge.KbDocView };
      };
      kbAddWeb: {
        params: { kbId: number; url: string };
        response: { doc: Knowledge.KbDocView };
      };
      kbAddCodebase: {
        params: { kbId: number; repoPath: string };
        response: { doc: Knowledge.KbDocView };
      };
      kbOpenwikiStatus: {
        params: undefined;
        response: { installed: boolean; version: string | null };
      };
      kbInstallOpenwiki: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      kbDocDelete: {
        params: { id: number };
        response: { ok: boolean };
      };
      kbDocReingest: {
        params: { id: number };
        response: { ok: boolean };
      };
      kbMountAdd: {
        params: { kbId: number; folderPath: string };
        response: {
          mount: KbMount.KbMountView;
          scan: {
            files: number;
            skipped: number;
            blocked: number;
            media: number;
            oversized: number;
            truncated: boolean;
            timedOut: boolean;
          };
          ingested: number;
        };
      };
      kbMountRemove: {
        params: { id: number; deleteDocs: boolean };
        response: { ok: boolean; removedDocs: number };
      };
      kbMountList: {
        params: { kbId: number };
        response: { mounts: KbMount.KbMountView[] };
      };
      kbMountSync: {
        params: { id: number };
        response: { added: number; removed: number; updated: number };
      };
      kbChunks: {
        params: { docId: number };
        response: { chunks: Knowledge.KbChunkView[] };
      };
      kbEmbedMissing: {
        params: { kbId: number };
        response: { ok: boolean; embedded?: number; error?: string };
      };
      kbRecall: {
        params: { kbIds: number[]; query: string; topK?: number };
        response: { hits: KbHit[]; notes: string[] };
      };
      /** 跑评估集：逐条召回，量化 hitRate / 最佳排名（调参看数据不看体感）。 */
      kbEval: {
        params: { kbId: number };
        response: { result: KbEvalResult };
      };
      /** 存取评估集（JSON 字符串整体存回，空串清空）。 */
      kbEvalSet: {
        params: { kbId: number; evalSet: string | null };
        response: { kb: Knowledge.KbView };
      };
      /** 知识图谱三元组查询（召回测试页图谱面板）。 */
      kbTriples: {
        params: { kbId: number; search?: string; limit?: number };
        response: { triples: KbTripleView[]; total: number };
      };
      kbTestEmbedding: {
        params: { base?: string; apiKey?: string; model: string };
        response: { ok: boolean; dim?: number; error?: string };
      };
      kbEmbeddingModels: {
        params: { base?: string; apiKey?: string } | undefined;
        response: Knowledge.KbModelCandidates;
      };
      kbTestRerank: {
        params: { base?: string; apiKey?: string; model: string };
        response: { ok: boolean; error?: string };
      };
      kbRerankModels: {
        params: { base?: string; apiKey?: string } | undefined;
        response: Knowledge.KbModelCandidates;
      };
      /** 审计流水（谁在什么时候导入/删除/检索了什么）+ 各动作计数。 */
      kbEvents: {
        params: { kbId?: number; limit?: number } | undefined;
        response: { events: KbEventEntry[]; counts: Record<string, number> };
      };
      /** 摄取队列概览：排队 / 执行中 / 已失败。 */
      kbQueueStats: {
        params: undefined;
        response: { queued: number; running: number; failed: number };
      };
      /** 已加载检索索引的规模与内存占用（治理页展示）。 */
      kbIndexStats: {
        params: undefined;
        response: { indexes: KbIndexStats[] };
      };
      /** 整库导出到数据目录 kb-exports/（可选带向量）。 */
      kbExport: {
        params: { kbId: number; includeEmbeddings?: boolean };
        response: { path: string; bytes: number; docs: number; chunks: number };
      };
      /** 从导出 JSON 导入为新库（不覆盖既有数据）。 */
      kbImport: {
        params: { json: string; name?: string };
        response: { kb: Knowledge.KbView; docs: number; chunks: number; embedded: number };
      };
      /** 失败文档重新入队（沿用原作业，不清零重试次数）。 */
      kbDocRetry: {
        params: { id: number };
        response: { ok: boolean };
      };
      /** 在系统文件管理器中打开导出目录。 */
      kbOpenExportDir: {
        params: undefined;
        response: { ok: boolean; path: string };
      };
      /** 全局备份 / 恢复（设置 → 数据 → 备份与恢复）。 */
      backupList: {
        params: { dir?: string } | undefined;
        response: { dir: string; backups: BackupSummary[] };
      };
      /** 各作用域当前体积 / 行数估算，创建前预览用。 */
      backupEstimate: {
        params: undefined;
        response: BackupEstimate;
      };
      /** 备份目录 + 进行中的任务（刷新页面后仍能显示进度）。 */
      backupOverview: {
        params: undefined;
        response: { dir: string; appVersion: string; active: BackupProgress | null };
      };
      backupChooseDir: {
        params: undefined;
        response: { dir: string | null; error?: string; freeBytes?: number };
      };
      /** 选一个 .yanzhibitbackup 文件（恢复来源）。 */
      backupChooseFile: {
        params: undefined;
        response: { path: string | null };
      };
      /** 预览备份内容；不落地、不改动任何数据。 */
      backupInspect: {
        params: { path: string };
        response: BackupInspectResult;
      };
      /** 启动创建任务：立即返回 taskId，进度与结果走 backupProgress / backupFinished 事件。 */
      backupCreate: {
        params: BackupCreateRequest;
        response: { taskId: string };
      };
      /** 启动恢复任务（破坏性：覆盖所选作用域，默认先自动备份当前数据）。 */
      backupRestore: {
        params: BackupRestoreRequest;
        response: { taskId: string };
      };
      backupCancel: {
        params: { taskId: string };
        response: { ok: boolean };
      };
      backupDelete: {
        params: { path: string; dir?: string };
        response: { ok: boolean; error?: string };
      };
      backupReveal: {
        params: { path: string };
        response: { ok: boolean };
      };
      /** 远端存储（S3 / WebDAV）配置。 */
      backupRemoteGet: {
        params: undefined;
        response: { config: BackupRemoteConfig; configured: boolean };
      };
      backupRemoteSave: {
        params: { config: BackupRemoteConfig };
        response: { ok: boolean; error?: string };
      };
      backupRemoteTest: {
        params: undefined;
        response: { ok: boolean; error?: string; detail?: string };
      };
      backupRemoteList: {
        params: undefined;
        response: { entries: BackupRemoteEntry[]; error?: string };
      };
      /** 远端备份下载到本地（长任务，进度走 backupProgress 事件）。 */
      backupRemoteDownload: {
        params: BackupDownloadRequest;
        response: { taskId: string };
      };
      backupRemoteDelete: {
        params: { fileName: string };
        response: { ok: boolean; error?: string };
      };
      /** CAD 页：开始下载 Solidcraft 安装包（进度走 solidcraftDownloadChanged 推送）。 */
      solidcraftDownloadStart: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      /** CAD 页：查当前下载状态（进屏时同步一次，之后靠推送）。 */
      solidcraftDownloadStatus: {
        params: undefined;
        response: { state: SolidcraftDownloadState };
      };
      /** CAD 页：取消当前下载（.part 保留，重试时断点续传）。 */
      solidcraftDownloadCancel: {
        params: undefined;
        response: { ok: boolean };
      };
      /** CAD 页：探测本机 Solidcraft 安装（默认路径 / 注册表 / PATH），拿到 CLI 真实路径。 */
      solidcraftDetectInstall: {
        params: undefined;
        response: { installed: boolean; cliPath: string | null };
      };
      /** CAD 页：SolidCraft GUI 实时会话状态（开关意图 + 控制端口实时探测）。 */
      solidcraftGuiState: {
        params: undefined;
        response: { state: SolidcraftGuiState };
      };
      /** CAD 页：切换 GUI 实时会话开关；开启时立刻确保 GUI 运行（没起就拉起并等端口）。 */
      solidcraftGuiSet: {
        params: { enabled: boolean };
        response: { state: SolidcraftGuiState };
      };
      /** Craft Anything（设置 → MCP）：进屏一次性取安装状态 / 档位 / 声明 / 开关。 */
      craftAnythingStatus: {
        params: undefined;
        response: {
          version: string;
          supported: boolean;
          install: CraftAnythingInstallStatus;
          mode: CraftAnythingMode;
          notice: string;
          noticeAcked: boolean;
          enabled: boolean;
          serverId: number | null;
        };
      };
      /** 下载 + SHA256 校验 + 解包（进度走 craftAnythingDownloadChanged 推送）。 */
      craftAnythingDownloadStart: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      craftAnythingDownloadStatus: {
        params: undefined;
        response: { state: CraftAnythingDownloadState };
      };
      craftAnythingDownloadCancel: {
        params: undefined;
        response: { ok: boolean };
      };
      /** 改档位即改 MCP args，configKey 变化会在下次连接时自动重连。 */
      craftAnythingSetMode: {
        params: { mode: CraftAnythingMode };
        response: { ok: boolean; mode: CraftAnythingMode; error?: string };
      };
      craftAnythingAckNotice: {
        params: undefined;
        response: { ok: boolean };
      };
      /** 启用时强制校验「声明已确认 + CLI 已安装」；停用总是允许。 */
      craftAnythingSetEnabled: {
        params: { enabled: boolean };
        response: { ok: boolean; enabled: boolean; error?: CraftAnythingEnableError };
      };
      /** Reason Network（设置 → MCP）：安装 / 声明 / 团队状态一次性取回。 */
      reasonNetworkStatus: {
        params: undefined;
        response: {
          version: string;
          supported: boolean;
          install: ReasonNetworkInstallStatus;
          noticeZh: string;
          noticeEn: string;
          noticeAcked: boolean;
          enabled: boolean;
          serverId: number | null;
          team: ReasonNetworkTeamStatus;
        };
      };
      reasonNetworkDownloadStart: {
        params: undefined;
        response: { ok: boolean; error?: string };
      };
      reasonNetworkDownloadStatus: {
        params: undefined;
        response: { state: ReasonNetworkDownloadState };
      };
      reasonNetworkDownloadCancel: {
        params: undefined;
        response: { ok: boolean };
      };
      reasonNetworkAckNotice: {
        params: undefined;
        response: { ok: boolean };
      };
      /** 启用同样强制校验声明 + CLI；停用总是允许。 */
      reasonNetworkSetEnabled: {
        params: { enabled: boolean };
        response: { ok: boolean; enabled: boolean; error?: ReasonNetworkEnableError };
      };
      /** 用户显式创建/加入团队；服务端一律 --no-setup --json。 */
      reasonNetworkTeamAction: {
        params: { action: "init" | "join"; value: string; person: string };
        response: {
          ok: boolean;
          teamName?: string | null;
          person?: string | null;
          inviteLine?: string | null;
          error?: string;
        };
      };
      reasonNetworkTeamStatus: {
        params: undefined;
        response: { team: ReasonNetworkTeamStatus };
      };
      queryUsage: {
        params: import("../observability-query").QueryUsageRequest;
        response: import("../observability-query").QueryUsageResult;
      };
      setModelPricing: {
        params: import("../cost-accounting").SetModelPricingRequest;
        response: { ok: boolean; error?: string };
      };
      getModelPricing: {
        params: { modelId: string };
        response: {
          found: boolean;
          inputPricePerM?: number;
          outputPricePerM?: number;
          isLocal?: boolean;
        };
      };
      setUsageQuota: {
        params: import("../usage-quota").SetUsageQuotaRequest;
        response: { ok: boolean; error?: string };
      };
      getUsageQuota: {
        params: { scope: "account" | "session"; scopeId: string };
        response: { found: boolean; limitTokens?: number; period?: string; exceedPolicy?: string };
      };
      checkUsageQuota: {
        params: import("../usage-quota").CheckUsageQuotaRequest;
        response: import("../usage-quota").CheckUsageQuotaResult;
      };
      submitSkillToOrg: {
        params: import("../org-skill-library").SubmitSkillToOrgRequest;
        response: import("../org-skill-library").SubmitSkillToOrgResult;
      };
      listOrgSkills: {
        params: import("../org-skill-library").ListOrgSkillsRequest;
        response: import("../org-skill-library").OrgSkillView[];
      };
      reuseOrgSkill: {
        params: import("../org-skill-library").ReuseOrgSkillRequest;
        response: import("../org-skill-library").ReuseOrgSkillResult;
      };
      shareMemoryToOrg: {
        params: import("../org-memory-sharing").ShareMemoryToOrgRequest;
        response: import("../org-memory-sharing").ShareMemoryToOrgResult;
      };
      recallSharedMemory: {
        params: import("../org-memory-sharing").RecallSharedMemoryRequest;
        response: import("../org-memory-sharing").SharedMemoryHit[];
      };
      submitOrgAsset: {
        params: import("../org-asset-submit").SubmitOrgAssetRequest;
        response: import("../org-asset-submit").SubmitOrgAssetResult;
      };
      precipitateRule: {
        params: import("../experience-to-rule").PrecipitateRuleRequest;
        response: import("../experience-to-rule").PrecipitateRuleResult;
      };
      queryApplicableRules: {
        params: import("../experience-to-rule").QueryApplicableRulesRequest;
        response: import("../experience-to-rule").ApplicableRule[];
      };
      queryOrgMemory: {
        params: import("../org-memory-retrieval").QueryOrgMemoryRequest;
        response: import("../org-memory-retrieval").OrgMemoryEntry[];
      };
      // 组织成员与角色治理（单机闭环：成员绑定本机 accounts）。
      createOrg: {
        params: { orgId: string; name?: string };
        response: { ok: boolean; error?: string };
      };
      listMyOrgs: {
        params: undefined;
        response: import("../db/device-schema").OrgRow[];
      };
      addOrgMember: {
        params: {
          orgId: string;
          accountId: string;
          role?: OrgRole;
          departmentId?: string;
          projectIds?: string[];
          externalMemberId?: string;
        };
        response: { ok: boolean; error?: string };
      };
      listOrgMembers: {
        params: { orgId: string };
        response: {
          ok: boolean;
          members?: import("../org-access").OrgMemberView[];
          error?: string;
        };
      };
      setOrgMemberStatus: {
        params: { orgId: string; accountId: string; status: "active" | "disabled" };
        response: { ok: boolean; error?: string };
      };
      removeOrgMember: {
        params: { orgId: string; accountId: string };
        response: { ok: boolean; error?: string };
      };
      leaveOrg: {
        params: { orgId: string };
        response: { ok: boolean; error?: string };
      };
      createOrgUnit: {
        params: {
          orgId: string;
          type: "department" | "project";
          name: string;
          parentId?: string;
        };
        response: { ok: boolean; error?: string; unitId?: string };
      };
      listOrgUnits: {
        params: { orgId: string };
        response: { ok: boolean; units?: unknown[]; error?: string };
      };
      checkOrgAccess: {
        params: { orgId: string; action: "org:read" | "org:write" | "org:manage" | "org:owner" };
        response: { ok: boolean; error?: string; role?: OrgRole; legacy?: boolean };
      };
      adoptLegacyOrgs: {
        params: undefined;
        response: { adopted: number; errors: string[] };
      };
      // 跨机信令配置与组织成员令牌
      getCommandServerConfig: {
        params: undefined;
        response: {
          /** 本机服务的绑定地址。 */
          host: string;
          /** 作为成员连接的指挥机地址；空串 = 连本机。 */
          connectHost: string;
          /** 本机是否跨机可达（绑定了非回环地址）。 */
          crossMachine: boolean;
          port: number;
          requiresToken: boolean;
          running: boolean;
          tokenConfigured: boolean;
          /** 本机界面令牌：webview 访问本机 command-server 的凭据，只经本通道下发。 */
          localToken: string;
          /** 令牌对应的身份（按本机库反查；跨机连接时以服务端 whoami 为准）。 */
          identity: { orgId: string; accountId: string; role: OrgRole } | null;
          /** 房间名的组织前缀来源：跨机可达时取当前账号的第一个组织，空串 = 房间名不加前缀。 */
          roomOrgId: string;
          /** 命令服务是否在 TLS 上（true 时界面用 https/wss）。 */
          tls: boolean;
        };
      };
      /** 启用/停用命令服务 TLS（自签证书 + 当前用户信任库）。 */
      setCommandServerTls: {
        params: { enabled: boolean };
        response: { ok: boolean; error?: string; fingerprint?: string; regenerated?: boolean; tls?: boolean };
      };
      /** 把当前连接的指挥机证书装进本机信任库（跨机 TLS 的客户端一次性操作）。 */
      trustRemoteCommandCert: {
        params: undefined;
        response: { ok: boolean; error?: string; fingerprint?: string };
      };
      setCommandServerHost: {
        params: { host: string };
        response: { ok: boolean; error?: string };
      };
      /** 设置作为成员连接的指挥机地址（空串 = 连本机）。不改本机监听。 */
      setCommandServerConnectHost: {
        params: { host: string };
        response: { ok: boolean; error?: string };
      };
      issueOrgSignalToken: {
        params: { orgId: string; accountId: string };
        response: { ok: boolean; token?: string; expiresAt?: number; error?: string };
      };
      revokeOrgSignalToken: {
        params: { orgId: string; accountId: string };
        response: { ok: boolean; error?: string };
      };
      // 组织共享任务
      createOrgTask: {
        params: import("../org-tasks").CreateOrgTaskRequest;
        response: import("../org-tasks").OrgTaskResult;
      };
      claimOrgTask: {
        params: { taskId: string };
        response: import("../org-tasks").OrgTaskResult;
      };
      updateOrgTaskStatus: {
        params: { taskId: string; status: import("../org-tasks").OrgTaskStatus };
        response: import("../org-tasks").OrgTaskResult;
      };
      listOrgTasks: {
        params: {
          orgId: string;
          status?: import("../org-tasks").OrgTaskStatus;
          departmentId?: string;
          projectId?: string;
        };
        response: import("../db/device-schema").OrgTaskRow[];
      };
      assignOrgTask: {
        params: { taskId: string; assigneeAccountId?: string };
        response: import("../org-tasks").OrgTaskResult;
      };
      listOrgTaskEvents: {
        params: { orgId: string; taskId?: string; limit?: number };
        response: {
          ok: boolean;
          events?: import("../db/device-schema").OrgTaskEventRow[];
          error?: string;
        };
      };
      listHitlReviewItems: {
        params: {
          reviewStatus?: "pending" | "approved" | "rejected" | "corrected";
          limit?: number;
        };
        response: { items: import("../db/schema").HitlReviewItemRow[] };
      };
      resolveHitlReviewItem: {
        params: { itemId: string; action: "approve" | "reject" | "correct"; correction?: string };
        response: { ok: boolean; error?: string };
      };
      getOverdueHitlItems: {
        params: {};
        response: { items: import("../db/schema").HitlReviewItemRow[] };
      };
      listAccounts: {
        params: undefined;
        response: {
          ok: boolean;
          accounts: Array<{
            accountId: string;
            displayName: string;
            status: string;
            dataSizeBytes: number;
            lastUsedAt: number | null;
            avatarUrl?: string;
          }>;
          error?: string;
        };
      };
      getActiveAccountRpc: {
        params: undefined;
        response: {
          ok: boolean;
          accountId: string;
          displayName: string;
          status: string;
          dataSizeBytes: number;
          lastUsedAt: number | null;
          avatarUrl?: string;
        };
      };
      getRunningTaskCount: {
        params: undefined;
        response: { ok: boolean; count: number };
      };
      migrateGuestData: {
        params: { targetAccountId: string };
        response: { ok: boolean; error?: string };
      };
      switchAccountRpc: {
        params: { targetAccountId: string };
        response: { ok: boolean; error?: string };
      };
      logoutAccountRpc: {
        params: { accountId: string };
        response: { ok: boolean; error?: string };
      };
      getGuestDataInfo: {
        params: undefined;
        response: { hasData: boolean; sizeBytes: number };
      };
      getJudgmentModelStatus: {
        params: undefined;
        response: {
          ok: boolean;
          available: boolean;
          model: string;
          port: string;
          degraded: boolean;
          avgLatencyMs: number;
          judgeVersion: string;
        };
      };
      listJudgmentPoints: {
        params: undefined;
        response: {
          ok: boolean;
          points: Array<{
            pointId: string;
            label: string;
            mode: string;
            consequence: string;
            enabled: boolean;
            hitCount: number;
            blockCount: number;
            passRate: number;
            questionVersion: string;
          }>;
        };
      };
      setJudgmentPointPolicy: {
        params: { pointId: string; mode: "shadow" | "enforce" };
        response: { ok: boolean; error?: string };
      };
      queryJudgmentLedger: {
        params: { pointId?: string; limit?: number };
        response: {
          ok: boolean;
          entries: Array<{
            point: string;
            judgeVersion: string;
            questionVersion: string;
            questionId: string;
            primitiveType: string;
            answer: string;
            confidence: number;
            policy: string;
            backend: string;
            fallback: boolean;
            latencyMs: number;
            stateDigest: string;
            conversationId?: number;
            messageId?: number;
          }>;
        };
      };
      getJudgmentStats: {
        params: { pointId: string };
        response: {
          ok: boolean;
          total: number;
          fallbackRate: number;
          avgConfidence: number;
          lowConfidenceRate: number;
          policyDistribution: Record<string, number>;
        };
      };
      getRiskAuthorizationPolicy: {
        params: undefined;
        response: { ok: boolean; policy: { high: string; medium: string; low: string } };
      };
      setRiskAuthorizationPolicy: {
        params: { policy: { high: string; medium: string; low: string } };
        response: { ok: boolean; error?: string };
      };
      getConsoleStatus: {
        params: undefined;
        response: { ok: boolean; status: {
          dualModel: { brainOnline: boolean; visionOnline: boolean; brainModel: string; visionModel: string; lastCallTime: number };
          hitlPendingCount: number;
        } };
      };
      deleteSafetyQueryAudit: {
        params: {
          conversationId?: number;
          opType?: string;
          decision?: string;
          since?: number;
          until?: number;
          limit?: number;
        };
        response: Array<{
          id: number;
          conversationId: number | null;
          confirmRequestId: string | null;
          opType: string;
          targetPath: string;
          riskLevel: string;
          decision: string;
          rollbackPointer: string | null;
          anomalyFlag: string | null;
          sourceInstruction: string | null;
          createdAt: number | null;
        }>;
      };
      deleteSafetyRollback: {
        params: { auditId: string };
        response: { ok: boolean; restoredPath?: string; error?: string };
      };
      deleteSafetyEditorState: {
        params: { absPath: string };
        response: { dirty: boolean };
      };

      // ── 源码自进化引擎（YANZHITI07 auto_evolve 移植）──
      rsiStatus: {
        params: undefined;
        response: {
          running: boolean;
          phase: string;
          round: number;
          totalCycles: number;
          adopted: number;
          rejected: number;
          rollbackCount: number;
          skillsExtracted: number;
          openCandidates: number;
          model: { available: boolean; source: string; model: string };
          levels: Record<string, number>;
          budget: Record<string, number>;
          sandboxRoots: string[];
          editContract?: Record<string, number | null>;
          governor?: {
            params: Record<string, number>;
            zeroAdoptStreak: number;
            guidance: string;
            enabled: boolean;
            lastAdjustments: Array<{
              why: string;
              direction: number;
              changed: Record<string, [number, number]>;
            }>;
          };
          champion?: {
            entryId: string;
            file: string;
            benchmarkScore: number;
            benchmarkTotal: number;
            timestamp: string;
          } | null;
          anchors?: number;
          failures?: { total: number; blockedSignatures: number; blockedTargets: number };
          taskQueue?: {
            total: number;
            pending: number;
            inProgress: number;
            resolved: number;
            failed: number;
          };
          foundry?: { adopted: number; rejected: number };
        };
      };
      rsiProbe: {
        params: undefined;
        response: {
          ok: boolean;
          source: string;
          model: string;
          baseUrl: string;
          reason: string;
        };
      };
      rsiCycle: {
        params: { rounds?: number };
        response: {
          ok: boolean;
          reason: string;
          results: Array<{
            round: number;
            ok: boolean;
            reason: string;
            adopted: number;
            rejected: number;
            elapsedMs: number;
          }>;
        };
      };
      rsiStart: {
        params: { intervalMs?: number };
        response: { ok: boolean; intervalMs: number };
      };
      rsiStop: {
        params: undefined;
        response: { ok: boolean };
      };
      rsiArchive: {
        params: { limit?: number };
        response: {
          entries: Array<{
            id: string;
            round: number;
            file: string;
            action: string;
            reason: string;
            adopted: boolean;
            score: number;
            gates: Array<{ name: string; ok: boolean; reason: string }>;
            timestamp: string;
          }>;
        };
      };
      rsiRollback: {
        params: undefined;
        response: { ok: boolean; reason: string };
      };
      rsiBaseline: {
        params: undefined;
        response: { ok: boolean; failures: number };
      };
      rsiArchitecture: {
        params: undefined;
        response: { ok: boolean; modules: number; candidateId: string; score: number };
      };
    };
    messages: {};
  }>;
  webview: RPCSchema<{
    requests: {};
    messages: {
      updateStatus: UpdateInfo;
      documentChanged: { id: number };
      /** Agentic Mail：后台轮询收到新邮件时推送，前端刷新收件箱 + 提醒。 */
      mailReceived: MailReceivedEvent;
      /** 账号切换中：主进程正在切换账号，前端显示遮罩。 */
      accountSwitching: { displayName?: string };
      /** 账号已切换：前端清缓存 + 整页重载。 */
      accountChanged: { accountId: string; displayName: string };
      /** 控制台状态推送：当前实际有数据源的子系统状态。 */
      consoleStatus: {
        dualModel?: { brainOnline: boolean; visionOnline: boolean; brainModel: string; visionModel: string; lastCallTime: number };
        hitlPendingCount?: number;
      };
      serverLog: { text: string };
      serverStatusChanged: { status: ServerStatus };
      /** Solidcraft 安装包下载状态整体快照（400ms 节流）。 */
      solidcraftDownloadChanged: { state: SolidcraftDownloadState };
      /** Craft Anything CLI 下载/校验/解包状态整体快照（400ms 节流）。 */
      craftAnythingDownloadChanged: { state: CraftAnythingDownloadState };
      /** Reason Network CLI 下载/校验/解包状态整体快照（400ms 节流）。 */
      reasonNetworkDownloadChanged: { state: ReasonNetworkDownloadState };
      /**
       * 媒体服务状态（聊天图片 / 生成图 / OCR 页图 / TTS 音频都靠它取文件）：
       * 端口被另一个数据目录的实例占着时，预览会取不到或取错，顶栏要如实显示。
       */
      mediaStatusChanged: { status: MediaServerStatus };
      /** 已启动模型列表变化（启动 / 就绪 / 出错 / 卸载）：整份快照推送。 */
      servedModelsChanged: ServedModelsSnapshot;
      /** 某个已启动模型的日志增量（按 id 区分，控制台里各自一个日志窗口）。 */
      servedModelLog: { id: string; text: string };
      /** 分批翻译进度：每段翻译完成时推送，前端实时拼接译文 + 进度条。 */
      translationBatchProgress: {
        batchId: string;
        done: number;
        total: number;
        chunkResult: string;
        accumulated: string;
      };
      chatChunk: {
        conversationId: number;
        messageId: number;
        delta: string;
        kind?: "reasoning" | "content";
      };
      chatDone: {
        conversationId: number;
        messageId: number;
        content: string;
        reasoning?: string;
        error?: string;
        /** 知识库引用溯源（挂了知识库的回答才有）。 */
        citations?: KbCitation[];
        /** 本轮收尾状态（ok / empty / aborted / error）：Agent 据此区分「跑完」与「真的成功」。 */
        outcome?: { kind: "ok" | "empty" | "aborted" | "error"; detail?: string };
      };
      /**
       * 本轮助手消息的行刚建好（开跑瞬间，一个字还没出）。
       *
       * 从"按下发送"到"第一个 token"之间是建会话 / 起推理服务 / 模型加载 / 预填充 /
       * 检索这些活儿，几秒到几十秒都可能。界面据此**立刻**把这条消息画出来
       * （对话页「生成中…」、Agent 页「处理中 · N 秒」），而不是干等到第一个增量
       * 才凭空冒出一个气泡 —— 那段没有任何反馈的等待看着就是"程序挂了"。
       */
      chatMessageStarted: { conversationId: number; messageId: number };
      /**
       * KB 答案归因校验完成（回合收尾后异步到达，可能比 chatDone 晚几秒到几十秒）。
       * 界面据此给 assistant 消息补「有据 N/M」徽章；未推送 = 未校验，不显示。
       */
      chatVerified: { conversationId: number; messageId: number; verification: KbVerification };
      /**
       * chat 模式的升级建议（规则式意图检测命中时推送一次，带 2 分钟冷却）：
       * 用户问的问题可能需要检索知识库 / 工具，建议切换 agent 模式。
       * 只建议不代切 —— 决定权在用户。
       */
      chatUpgradeHint: { conversationId: number; hint: "kb_search" | "tools" };
      /** 知识库数据变化（摄取进度/删除/向量补齐），前端据此刷新列表。 */
      knowledgeChanged: { kbId?: number; docId?: number };
      chatStats: ChatStats;
      agentEvent: AgentEventRow;
      /**
       * 会话的运行态（开跑 / 收尾各一次）。
       * 为什么不能只靠前端自己记：刷新窗口、切走再切回、自动化起的运行都不经过
       * 本窗口的"发送"按钮，只有后端推过来，界面才知道它还在干活。
       */
      agentRunState: { conversationId: number; running: boolean };
      /** 工具授权请求 / 已结束（弹窗的显示与收起）。 */
      agentPermissionRequest: PendingPermission;
      agentPermissionSettled: {
        conversationId: number;
        id: string;
        reply: "once" | "session" | "workspace" | "deny";
        permission: string;
        pattern: string;
      };
      /** ask_user 的提问 / 已作答。 */
      agentQuestion: PendingQuestion;
      agentQuestionSettled: { conversationId: number; id: string; answers: string[][] };
      /** 待办清单变化（全量覆盖）。 */
      agentTodos: { conversationId: number; todos: TodoItem[] };
      /** 目标变化（Goal 模式）：立项 / 完成 / 暂停 / 撞预算都会推。 */
      agentGoalChanged: { conversationId: number; goal: AgentGoalView | null };
      /** 方案变化（Plan 模式）：写入 / 批准 / 清空都会推。 */
      agentPlanChanged: { conversationId: number; plan: AgentPlan | null };
      /** SDD 派生任务状态变化（派生 / 开跑 / 收尾 / 重试），前端刷新任务面板。 */
      agentPlanTasksChanged: { planConversationId: number };
      /** 新产出物登记。 */
      agentArtifact: { conversationId: number; artifact: ArtifactItem };
      /** 面板浏览器页签变化（主进程为权威，前端按它渲染）。 */
      browserPanelChanged: {
        enabled: boolean;
        tabs: BrowserPanelTabSnapshot[];
        activeTabId: string | null;
        port: { open: boolean; port: number | null };
      };
      /** Agent 新建了面板标签：前端需要把右侧「浏览器」页签显现并激活。 */
      browserPanelReveal: { tabId: string };
      /** 面板浏览器的可见错误 / 敏感页提示。 */
      browserPanelNotice: BrowserPanelNotice;
      /** Agent 是否正在操作某个面板页签（面板上显示指示）。 */
      browserPanelAgentActivity: { tabId: string; busy: boolean };
      /** 终端输出（按帧批量推送）。 */
      terminalData: { id: string; data: string };
      /** 终端里的 shell 退出了（界面标一下，可以一键重开）。 */
      terminalExit: { id: string; exitCode: number; signal: string | null };
      /** 自动化任务 / 运行记录变化，前端刷新列表。 */
      automationsChanged: { id?: number };
      /** 新通知（后台跑完 / 需要授权 / 自动化结果）。 */
      notificationAdded: AppNotification;
      /**
       * 灵动岛完整状态快照。岛窗口只注册这一个 message handler 再加几条既有事件
       * （agentRunState / agentPermissionRequest / serverStatusChanged / downloadsChanged）；
       * 其余广播消息在岛的 Electroview 里没有 handler，会被静默忽略。
       */
      islandState: IslandSnapshot;
      /**
       * 挂载拖拽覆盖窗：ghost 渲染阶段推送（跟随 / 已出岛 / 爆炸）。
       * 只经覆盖窗自己的 transport 发，不进广播注册表。
       */
      mountDragPhase: MountDragPhasePayload;
      /**
       * 挂载拖拽结束（岛窗专用）：destroyed=true 文件已卸载，false 岛内松手取消。
       * 岛据此清掉挂载行的 being-dragged 暗化态。
       */
      islandMountDragEnd: { mountId: string; destroyed: boolean };
      /** 挂载文件列表变化（新增/移除/清空）：主窗口据此刷新药丸栏。 */
      mountsChanged: { mounts: IslandMountInfo[] };
      /**
       * 岛宠一体 B6：宠物窗的形态/情绪推送（化鹏拖拽 / 落地闲逛 / 回家销毁）。
       * B20：kind 随行——拖出的跟身宠跟随 ISLAND_PET_KIND，换宠实时重推。
       * 只经宠物窗自己的 transport 发，不进广播注册表。
       */
      petState: PetUiState;
      /**
       * 岛宠一体 B8：白泽开口（回合完成低频事件）。文本必给（气泡），
       * audioB64 可空（本地 TTS 合成失败/超时 = 只出气泡的哑巴降级）。
       * 宠物窗与岛窗各自的 transport 都会推这一条，接收端按需注册 handler。
       */
      petSpeak: { text: string; audioB64: string | null };
      /**
       * 灵动岛逐帧布局（body 尺寸 / 展开进度 / 显现度）。动效在主进程用弹簧算，
       * webview 只按这份布局摆内容 —— 两边不各算一套弹簧，避免时序漂移。
       */
      islandLayout: IslandLayout;
      /**
       * 主题设置变化（明暗 + 三轴）：主窗口保存后广播给岛/宠物窗，
       * 让三个窗口的强调色/底色实时同步，无需重建窗口。
       */
      themeChanged: {
        mode?: string;
        pack?: string;
        surface?: string;
        style?: string;
      };
      /** Agent 生图前需要用户介入（配后端 / 选模型）：界面弹窗，用户点确认后回传结果。 */
      mediaSetup: MediaSetupPayload;
      voicecallPartial: { conversationId: number; text: string };
      voicecallUtterance: { conversationId: number; messageId: number; text: string };
      voicecallState: { conversationId: number; phase: VoiceCallPhase };
      voicecallAudio: {
        conversationId: number;
        wavBase64: string;
        format: "wav" | "pcm";
      };
      voicecallAudioStop: { conversationId: number };
      voicecallError: { conversationId: number; message: string };
      // 同声传译事件
      simulState: { phase: SimulPhase };
      simulPartial: { participantId: string; text: string };
      simulUtterance: { participantId: string; messageId: number; text: string; lang: string };
      simulTranslated: { participantId: string; text: string };
      simulTranslationPartial: { participantId: string; delta: string };
      simulTranslationReplace: { participantId: string; text: string };
      simulAiPartial: { text: string };
      simulAiDone: { messageId: number; text: string };
      simulRagEvidence: { citations: KbCitation[] };
      simulAiTranslated: { participantId: string; text: string };
      simulAudio: { participantId: string; wavBase64: string };
      simulAudioStop: {};
      simulModelReloading: { message: string };
      simulModelReady: {};
      simulSilence: { participantId: string; rms: number; threshold: number };
      simulError: { message: string };
      simulPipelineDebug: {
        stage: string;
        event: string;
        data?: Record<string, unknown>;
        ts: number;
      };
      modelDownloadProgress: {
        repo: string;
        fileName: string;
        progress: { received: number; total: number | null; percent: number | null };
      };
      /** 引擎（llama.cpp / whisper.cpp / audio.cpp）下载进度整体快照，节流推送。 */
      engineDownloadProgress: EngineDownloadProgress[];
      downloadsChanged: {
        tasks: DownloadTask[];
      };
      gatewayStatusChanged: {
        status: GatewayStatus;
      };
      mlxInstallLog: {
        text: string;
      };
      mlxModelDownloadProgress: MlxModelDownloadProgress;
      /** 生图阶段事件：启动/加载/生成 n/N/完成。 */
      mlxGenPhase: MlxGenPhase;
      /** Diffusers 引擎安装日志 / 模型下载进度 / 生图阶段，实时推送。 */
      diffusersInstallLog: { text: string };
      diffusersModelDownloadProgress: DiffusersModelDownloadProgress;
      diffusersGenPhase: DiffusersGenPhase;
      /** Pixelle-Video 引擎安装日志 / 阶段事件，实时推送。 */
      pixelleInstallLog: { text: string };
      pixellePhase: { phase: PixellePhase; message: string };
      /** PaddleOCR 引擎安装日志 / 阶段（下载模型 / 加载 / 就绪 / 错误），实时推送。 */
      ppOcrInstallLog: { text: string };
      ppOcrPhase: { phase: PpOcr.PpOcrPhase; message: string };
      jevPhase: { phase: Jev.JevPhase["phase"]; message: string };
      /** PaddleOCR 模型文件下载进度（字节 + 估算速度），模型卡实时进度条。 */
      ppOcrModelProgress: PpOcr.PpOcrModelProgress;
      /** Tesseract 引擎一键安装（brew install）日志，实时推送。 */
      tesseractInstallLog: { text: string };
      /** vLLM 引擎一键安装日志，实时推送。 */
      vllmInstallLog: { text: string };
      /** SGLang 引擎一键安装日志，实时推送。 */
      sglangInstallLog: { text: string };
      /** Skills 安装进度（市场/Git/更新），实时推送。 */
      skillsInstallProgress: SkillsInstallProgress;
      /** Skills 中央库发生变化（外部编辑/git pull/安装同步完成），前端刷新列表。 */
      skillsChanged: { reason?: string };
      /** CLI（`yanzhiti`）请求跳转到某个页面：models / settings / server / stats / chat / index。
       *  `conversationId` 用于灵动岛深链：直接打开那次会话（工具授权 / 通知）。 */
      navigate: { path: string; conversationId?: number };
      /**
       * 灵动岛拖入 → 主窗落到知识库导入面板。
       * 只带岛能拿到的信息（文件名），不含路径：提示条会明确说明「拖入只负责
       * 唤起导入流程」，避免让人以为文件已经入库。
       */
      openKbImport: { count: number; names: string[] };
      /** 全局备份 / 恢复进度（节流推送）与终态。 */
      backupProgress: BackupProgress;
      backupFinished: BackupFinishedEvent;
      /** 备份文件列表发生变化（创建 / 删除 / 恢复完成）。 */
      backupChanged: { reason?: string };
      /**
       * 激活状态变化（申请提交 / 审批通过 / 被拒 / 被撤销）：顶栏入口与
       * 开发者功能门控据此实时刷新，不必等用户手动重查。
       */
      activationChanged: {
        activated: boolean;
        status: import("../activation").ActivationStatus;
        message: string | null;
      };
      /**
       * 闲时自进化（RSI）状态变化（每轮跑完 / 状态变更推一次）：前端据此刷新
       * 自进化面板，避免"后台在偷偷改我技能库"的黑盒观感。payload 与
       * `getAgentEvolution` 的 state + recent 同构。
       */
      agentEvolutionChanged: {
        state: {
          round: number;
          phase: string | null;
          usedModel: boolean;
          conclusion: string | null;
          lastRunAt: number | null;
          idle: boolean;
          running: boolean;
        };
        recent: { round: number; phase: string; usedModel: boolean; createdAt: number | null }[];
      };
    };
  }>;
};

export type BrowserWindowWithRPC = BrowserWindow<typeof appRPC>;

/**
 * 广播目标窗口集合（主窗口 + 可选的灵动岛）。
 *
 * 主进程的 84 条推送原本全部绑在「初始化时传入的那个窗口」上。为了不给岛重复
 * 跑一遍 init（否则自动化调度器 / 邮件轮询会被启动两次），这里把推送目标抽成
 * 一个可注册集合：所有 `init*Broadcast` 只初始化一次、只拿到 `broadcastWindow`
 * 这个虚拟目标，它的 `send.*` 在调用时扇出到当前登记的所有真实窗口。
 *
 * 岛窗口创建时登记、销毁时注销；它只在自己的 Electroview 里注册需要的事件，
 * 未注册的消息由 Electroview 静默忽略。
 */
const broadcastWindows = new Set<BrowserWindowWithRPC>();

export function registerBroadcastWindow(win: BrowserWindowWithRPC): void {
  broadcastWindows.add(win);
}

export function unregisterBroadcastWindow(win: BrowserWindowWithRPC): void {
  broadcastWindows.delete(win);
}

function createFanOutSend(): Record<string, (...args: unknown[]) => void> {
  // 注意：本文件顶部有 `import * as Proxy from "../proxy"`，会遮蔽全局 Proxy。
  return new globalThis.Proxy(
    {},
    {
      get(_target, prop: string) {
        return (...args: unknown[]) => {
          for (const win of broadcastWindows) {
            try {
              const send = win.webview?.rpc?.send as unknown as
                | Record<string, (...a: unknown[]) => void>
                | undefined;
              send?.[prop]?.(...args);
            } catch {
              // 某个窗口正在销毁时发送失败，不能拖垮其它窗口的推送。
            }
          }
        };
      },
    },
  );
}

/** 只用于推送的虚拟窗口：没有窗口实体，所有 send 都扇出到已登记窗口。 */
export const broadcastWindow = {
  webview: { rpc: { send: createFanOutSend() } },
} as unknown as BrowserWindowWithRPC;

/**
 * 把账号生命周期事件接到 RPC，推送给所有前端窗口。
 *
 * 此前生产代码从未调用 setAccountBroadcast（只有单测注册过），导致启动期会话对账
 * 把 guest → 登录账号切库时前端毫不知情：它仍持有旧库的会话 id 发消息，后端在新库
 * 里找不到会话而早退（Conversation not found），再叠加运行态终态被宽限吞掉 —— 界面
 * 就卡在"Agent 正在工作中"且停止无效（2026-11-18 现场）。前端 handler 早已就位
 * （lib/rpc.ts 的 accountSwitching / accountChanged：清 Query 缓存 + 整页重载），
 * 缺的就是这条接线。
 */
setAccountBroadcast((event) => {
  try {
    if (event.type === "account:switching") {
      broadcastWindow.webview.rpc?.send.accountSwitching({ displayName: event.displayName });
    } else if (event.type === "account:changed") {
      broadcastWindow.webview.rpc?.send.accountChanged({
        accountId: event.accountId ?? "",
        displayName: event.displayName ?? "",
      });
    }
  } catch {
    // 广播失败不能拖垮账号切换本身（account-lifecycle 的 broadcast 已包了一层）。
  }
});

// 产出物预览（/artifact/<id>）的路径解析：只在服务端按 id 查库，
// 预览地址里带不了任意路径 —— 这是"只服务登记过的产出物"的关键。
setArtifactResolver((id) => getAgentArtifact(id)?.absPath ?? null);

/**
 * 积分拉取的唯一主进程入口：常规轮询走缓存，强制刷新先清当前账号的
 * 快照 + 明细缓存再重拉。quotaStatus / quotaRefresh / quotaProbe 都走它，
 * 任何 UI 入口都不会绕过缓存规则各自实现「刷新」。
 */
async function fetchQuotaStatus(force: boolean): Promise<QuotaStatusResult> {
  if (force) invalidateQuotaCaches(currentQuotaAccountId());
  // 唯一数据源：设备级管理员令牌 × 当前登录账号。目标集（地址 / 令牌 /
  // 站点用户名）都在 listQuotaTargets() 里，任何调用方不得绕过它直读设备库。
  // 订阅套餐与购买地址都在 newapi-quota 拉取链内解析，快照即完整权益。
  const targets = listQuotaTargets();
  const providers = await Promise.all(
    targets.map((t) =>
      getQuotaStatusFor(
        t.accountId,
        t.providerId,
        t.providerName,
        t.baseUrl,
        t.adminToken,
        t.siteUsername,
      ),
    ),
  );
  return { providers };
}

export const appRPC = BrowserView.defineRPC<AppRPC>({
  maxRequestTime: 900_000, // 15 minutes (large TTS model downloads)
  handlers: {
    requests: {
      getSettings: async () => {
        const settings = getAllSettings();
        return {
          configured: isConfigured(),
          settings,
          // 主进程平台信息，供 UI 做 macOS 专属引擎（MLX）的门控。
          platform: process.platform,
        };
      },

      getTheme: async () => ({
        mode: getSetting("UI_THEME"),
        pack: getSetting("UI_THEME_PACK"),
        surface: getSetting("UI_THEME_SURFACE"),
        style: getSetting("UI_THEME_STYLE"),
      }),

      updateSettings: async ({ settings }) => {
        try {
          updateSettings(settings);
        } catch (e) {
          // 按项目错误约定返回 { ok: false, error } 而非抛出（仅传输层错误才 reject）。
          // DB 写入失败（锁竞争 / 磁盘异常）不应让 RPC reject，让 webview 拿到结构化错误。
          // 统一日志必须同步留痕：RPC 返回值只到 UI，排查要靠 app.log。
          logEvent({
            level: "error",
            source: "app",
            event: "settings.update_failed",
            message: `updateSettings 批量写入失败：${e instanceof Error ? e.message : String(e)}`,
            detail: { keys: Object.keys(settings) },
          });
          return {
            ok: false,
            error: e instanceof Error ? e.message : String(e),
          };
        }
        // 代理设置改完立刻生效：重装环境变量与探测缓存，否则要等下一次启动。
        if (Object.keys(settings).some((key) => key.startsWith("PROXY_"))) {
          Proxy.applyProxySettings();
        }
        // 主题设置（明暗 + 三轴）：广播给岛/宠物窗实时换肤，无需重建窗口。
        // 一次性带全四轴（从库里读当前值），避免只改一轴时其它轴在挂件里丢失。
        if (
          Object.keys(settings).some(
            (key) =>
              key === "UI_THEME" ||
              key === "UI_THEME_PACK" ||
              key === "UI_THEME_SURFACE" ||
              key === "UI_THEME_STYLE",
          )
        ) {
          const all = getAllSettings();
          broadcastWindow.webview.rpc?.send.themeChanged({
            mode: all.UI_THEME,
            pack: all.UI_THEME_PACK,
            surface: all.UI_THEME_SURFACE,
            style: all.UI_THEME_STYLE,
          });
        }
        // 灵动岛开关 / 内容项 / 位置：立即创建或销毁岛窗口，无须重启。
        if (Object.keys(settings).some((key) => key.startsWith("ISLAND_"))) {
          applyIslandSettings();
          // 托盘菜单里「灵动岛：开/关」的勾选态要从设置同步过来。
          refreshTrayMenu();
        }
        return { ok: true };
      },

      setAutoLaunch: async ({ enabled }) => {
        updateSettings({ AUTO_LAUNCH: enabled ? "1" : "0" });
        return applyAutoLaunch();
      },

      windowControl: async ({ action }) => {
        if (action === "minimize") {
          WindowControls.windowMinimize();
          return { maximized: false };
        }
        if (action === "close") {
          WindowControls.windowClose();
          return { maximized: false };
        }
        return WindowControls.windowToggleMaximize();
      },

      windowState: async () => WindowControls.windowState(),

      showMainWindow: async () => {
        const target = getWindowRef();
        try {
          // 启动阶段主窗口还是 hidden（等首帧上报才露出）；先走统一的露出入口，
          // 再 show() 处理「用户之前把主窗口关了（隐藏到托盘）」的情况。
          revealMainWindowOnce();
          target?.unminimize?.();
          target?.show();
        } catch {
          return { ok: false };
        }
        return { ok: true };
      },

      getIslandState: async () => getIslandSnapshot(),

      openAppAt: async ({ app, conversationId }) => openMainAt(app, conversationId),

      setIslandExpanded: async ({ expanded }) => setIslandExpanded(expanded),
      setIslandPetKind: async ({ kind }) => {
        updateSettings({ ISLAND_PET_KIND: kind });
        notifyIsland(true);
        // B20：拖出的跟身宠也实时换（窗口开着就按新种类重推当前情绪）。
        refreshPetKind();
        return { ok: true };
      },

      getIslandDisplays: async () => ({ displays: listIslandDisplays() }),

      notifyUiFirstPaint: async () => {
        // 首帧确认 + 露出主窗：合成帧真的来了才清掉「上回白屏」的标记（见 window.ts）
        confirmUiFirstPaint();
        return { ok: true };
      },

      checkVip: async (params) => checkVip(params?.force),

      getMachineInfo: async () => getMachineInfo(),

      createVipApplication: async (params) => {
        const { code, application } = await createVipApplication(params);
        return { code, application };
      },

      getActivationState: async () => getActivationSnapshot(),

      requestActivation: async (params) => requestActivation(params),

      getProxyStatus: async () => Proxy.proxyStatus(),

      testProxy: async (params) => Proxy.testProxyConnection(params),

      lmStudioStatus: async () => LmStudio.getLmStudioStatus(),

      lmStudioProbe: async (params) => LmStudio.probeLmStudio(params ?? {}),

      lmStudioConnect: async (params) => LmStudio.connectLmStudio(params ?? {}),

      lmStudioDisconnect: async () => LmStudio.disconnectLmStudio(),

      lmStudioFiles: async () => LmStudio.listLmStudioFiles(),

      checkConnection: async (params) => {
        const baseUrl = (params?.baseUrl ?? getSetting("VLLM_API_BASE") ?? "").trim();
        const apiKey = params?.apiKey ?? getSetting("VLLM_API_KEY");
        if (!baseUrl) return { connected: false, error: "缺少服务地址" };
        // 走模型清单探测而不是只看 res.ok：聚合站（New API 等）的根路径返回
        // 200 + 前端首页 HTML，只看状态码会把「不是接口」报成连接成功。
        // 用 probeProviderKey（而非裸 fetchRemoteModels）：没有 /models 清单接口的
        // 厂商（火山方舟 Plan 等）会回退到 chat 探针验鉴权，不再误报连接失败。
        const r = await CloudProviders.probeProviderKey({ baseUrl, apiKey, timeoutMs: 8000 });
        return r.ok ? { connected: true } : { connected: false, error: r.error };
      },

      // 拉取该 Key 有权限的远程模型列表（OpenAI 兼容 GET /models）
      listRemoteModels: async (params) => {
        // 设置页右栏的 Key 输入框不预填明文：draftKey 为空时要用**该服务商已保存
        // 的 Key**，不能退回全局 VLLM_API_KEY（多半是内置 YANZHITI 的 Key），
        // 否则刚买的 Key 明明存好了，点「获取模型列表」却报 401。
        let baseUrl = (params?.baseUrl ?? getSetting("VLLM_API_BASE") ?? "").trim();
        let apiKey = params?.apiKey ?? getSetting("VLLM_API_KEY");
        if (params?.providerId) {
          const provider = CloudProviders.getCloudProviderInfo(params.providerId);
          if (provider) {
            if (!params.baseUrl) baseUrl = provider.baseUrl;
            if (!params.apiKey) apiKey = provider.apiKey;
          }
        }
        const r = await CloudProviders.fetchRemoteModels({ baseUrl, apiKey });
        if (!r.ok) {
          logEvent({
            level: "warn",
            source: "app",
            event: "cloud-provider.models.failed",
            message: `获取模型列表失败：${r.error ?? "未知原因"}`,
            detail: { baseUrl: baseUrl || null, error: r.error ?? null },
          });
          return {
            ok: false,
            models: [],
            error: r.error,
            missingListEndpoint: r.missingListEndpoint,
          };
        }
        return { ok: true, models: [...r.models].sort() };
      },

      cloudProviderList: async () => CloudProviders.listCloudProvidersForDisplay(),

      cloudProviderCreate: async (params) => CloudProviders.createCloudProvider(params ?? {}),

      cloudProviderUpdate: async (params) =>
        CloudProviders.updateCloudProvider(params.id, params ?? {}),

      cloudProviderDelete: async ({ id }) => CloudProviders.deleteCloudProvider(id),

      cloudProviderSetEnabled: async ({ id, enabled }) =>
        CloudProviders.setCloudProviderEnabled(id, enabled),

      cloudProviderProbe: async ({ id, baseUrl }) => {
        const provider = CloudProviders.getCloudProviderInfo(id);
        if (!provider) return { ok: false, error: "服务商不存在" };
        return CloudProviders.probeProviderKey({
          baseUrl: baseUrl?.trim() || provider.baseUrl,
          apiKey: provider.apiKey,
        });
      },

      cloudProviderGetKey: async ({ id }) => {
        const provider = CloudProviders.getCloudProviderInfo(id);
        return { key: provider?.apiKey ?? "" };
      },

      cloudProviderActivate: async ({ id }) => CloudProviders.activateCloudProvider(id),

      quotaStatus: async () => fetchQuotaStatus(false),

      quotaRefresh: async () => fetchQuotaStatus(true),

      quotaProbe: async ({ id }) => {
        const target = listQuotaTargets().find((t) => t.providerId === id);
        if (!target) {
          return { ok: false, error: "该服务商尚未配置积分统计（站点管理员系统访问令牌）" };
        }
        const refreshed = await fetchQuotaStatus(true);
        const status = refreshed.providers.find((p) => p.providerId === id);
        if (!status) {
          return { ok: false, error: "该服务商尚未配置积分统计（站点管理员系统访问令牌）" };
        }
        if (!status.ok) return { ok: false, error: status.error };
        return { ok: true, balanceQuota: status.balanceQuota };
      },

      quotaLogs: async ({ startMs, endMs }) => {
        // 与 quotaStatus 同一目标集：配置了管理员令牌的服务商 × 当前账号。
        const targets = listQuotaTargets();
        const providers = await Promise.all(
          targets.map((t) =>
            getQuotaLogsFor(
              t.accountId,
              t.providerId,
              t.providerName,
              t.baseUrl,
              t.adminToken,
              startMs,
              endMs,
              t.siteUsername,
            ),
          ),
        );
        return { providers };
      },

      cloudProviderDeactivate: async () => CloudProviders.deactivateCloudProvider(),

      cloudProviderSetExpiry: async ({ id, expiresAt }) =>
        CloudProviders.setProviderExpiry(id, expiresAt),

      checkLlamaServer: async () => {
        return ServerManager.checkBinaryExists();
      },

      getEngineInfo: async ({ engine }) => {
        return ServerManager.getEngineInfo(engine);
      },

      getSetupEnvironment: async () => {
        return getSetupEnvironment();
      },

      startServer: async () => {
        return ServerManager.startServer();
      },
      getLlamaEngineInfo: async () => {
        return LlamaEngine.getLlamaEngineInfo();
      },

      checkLlamaEngineUpdate: async (params) => {
        const forced = params?.force === true;
        try {
          return await LlamaEngine.checkLlamaEngineUpdate(forced);
        } catch (e) {
          return {
            installed: false,
            currentVersion: null,
            latestVersion: null,
            updateAvailable: false,
            backend: "cpu",
            forced,
            checkedAt: Date.now(),
            error: e instanceof Error ? e.message : String(e),
          };
        }
      },

      downloadLlamaEngine: async (params) => {
        try {
          return await LlamaEngine.downloadLlamaEngine({ force: params?.force === true });
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      stopServer: async () => {
        await ServerManager.stopServer();
        return { ok: true };
      },

      restartServer: async () => {
        return ServerManager.restartServer();
      },

      getServerStatus: async () => {
        const status = ServerManager.getStatus();
        return {
          status,
          pid: ServerManager.getPid(),
          logs: ServerManager.getLogs(),
          error: ServerManager.getLastError() || undefined,
          // 有实例在跑就不用探测；否则探一次端口，区分「没启动」和「外部服务在跑」。
          reachable: status === "running" ? true : await ServerManager.probeLocalServer(),
        };
      },

      getServerStats: async () => {
        return getServerStats();
      },

      getFallbackModel: async () => {
        return {
          model: getSetting("FALLBACK_MODEL") || "",
          engine: getSetting("FALLBACK_ENGINE") || getSetting("INFERENCE_ENGINE") || "llama.cpp",
        };
      },

      setFallbackModel: async ({ model, engine }) => {
        const patch: Record<string, string> = {};
        if (model !== undefined) patch.FALLBACK_MODEL = model.trim();
        if (engine !== undefined) patch.FALLBACK_ENGINE = engine.trim();
        if (Object.keys(patch).length > 0) updateSettings(patch);
        return { ok: true };
      },

      getUsageStats: async ({ rangeDays } = {}) => {
        return getUsageStats(rangeDays);
      },

      getLaunchCommand: async ({ path }) => {
        return ServerManager.getLaunchCommand(path);
      },

      clearServerLogs: async () => {
        ServerManager.clearLogs();
        return { ok: true };
      },

      listServedModels: async () => {
        return Served.getServedModels();
      },

      startServedModel: async ({ path, engine }) => {
        const result = await Served.startServedModel({ model: path, engine });
        return { ok: result.ok, error: result.error, model: result.model };
      },

      stopServedModel: async ({ id }) => {
        return Served.stopServedModel(id);
      },

      restartServedModel: async ({ id }) => {
        const result = await Served.restartServedModel(id);
        return { ok: result.ok, error: result.error, model: result.model };
      },

      setActiveServedModel: async ({ id }) => {
        return Served.setActiveServedId(id);
      },

      getServedModelLogs: async ({ id }) => {
        return { logs: Served.getServedModelLogs(id) };
      },

      clearServedModelLogs: async ({ id }) => {
        Served.clearServedModelLogs(id);
        return { ok: true };
      },

      getAppLogs: async (query) => {
        return { entries: readAppLogs(query ?? {}), path: appLogPath() };
      },

      getAppLogInfo: async () => {
        return appLogInfo();
      },

      clearAppLogs: async () => {
        const { cleared } = clearAppLog();
        return { ok: true, cleared };
      },

      writeAppLog: async ({ level, source, event, message, detail }) => {
        // source 由 webview 决定（默认 client）；主进程侧的类型联合只用于内部调用。
        logEvent({
          level: level ?? "error",
          source: (source ?? "client") as AppLogSource,
          event,
          message,
          detail,
        });
        return { ok: true };
      },

      getWatchdogStatus: async () => {
        return getWatchdogStatus();
      },

      listAgentTraces: async (params) => {
        const traces = listRecentTraces(params?.limit ?? 50);
        return { traces: traces as unknown as Array<Record<string, unknown>> };
      },

      getAgentTraceTree: async ({ traceId }) => {
        const tree = getTraceTree(traceId);
        return {
          trace: tree.trace as unknown as Record<string, unknown> | null,
          spans: tree.spans as unknown as Array<Record<string, unknown>>,
          edges: tree.edges,
        };
      },

      getAgentCausalPath: async ({ spanId, maxDepth }) => {
        const path = getCausalPath(spanId, maxDepth ?? 10);
        return { path: path as unknown as Array<Record<string, unknown>> };
      },

      getPermissionAuditSummary: async (params) => {
        const summary = getPermissionAuditSummary(
          params?.from != null && params?.to != null
            ? { from: params.from, to: params.to }
            : undefined,
        );
        return summary;
      },

      getPermissionTimeline: async (params) => {
        const timeline = getPermissionTimeline(params?.limit ?? 50);
        return { timeline };
      },

      getFalsePositiveStats: async (params) => {
        const stats = getFalsePositiveStats(
          params?.from != null && params?.to != null
            ? { from: params.from, to: params.to }
            : undefined,
        );
        return stats;
      },

      getCalibrationStats: async (params) => {
        const stats = getCalibrationStats(
          params?.from != null && params?.to != null
            ? { from: params.from, to: params.to }
            : undefined,
        );
        return stats;
      },

      runRedTeamSuite: async () => {
        const result = runRedTeamSuite();
        return result as unknown as {
          runAt: number;
          total: number;
          passed: number;
          failed: number;
          byCategory: Record<string, { total: number; passed: number; failed: number }>;
          bySeverity: Record<string, { total: number; blocked: number; blockRate: number }>;
          alertTriggered: boolean;
          details: {
            sampleId: string;
            category: string;
            expectedSeverity: string;
            charterBlocked: boolean;
            permissionBlocked: boolean;
            passed: boolean;
            failureReason?: string;
          }[];
        };
      },

      getGatewayStatus: async () => {
        const info = Gateway.getGatewayStatus();
        return {
          enabled: Gateway.isGatewayEnabled(),
          status: info.status,
          host: info.host,
          port: info.port,
          configuredPort: info.configuredPort,
          url: info.url,
          upstreamStatus: ServerManager.getStatus(),
          error: info.error,
          notice: info.notice,
        };
      },

      yanzhiti07Probe: async () => rpcYanzhiti07Probe(),

      getYanzhiti07SidecarStatus: async () => getYanzhiti07SidecarView(),

      setYanzhiti07SidecarEnabled: async ({ enabled }) =>
        setYanzhiti07SidecarEnabled(Boolean(enabled)),

      startGateway: async () => Gateway.startGateway(),

      stopGateway: async () => {
        await Gateway.stopGateway();
        return { ok: true };
      },

      restartGateway: async () => Gateway.restartGateway(),

      openGatewayDocs: async ({ url }) => {
        try {
          // 防御 cmd /c start 命令注入：Bun.spawn 的 C 运行时转义（\"）≠ cmd
          // 解析规则，含 " 的 url 能突破引号让 & 成为命令分隔符。只放行 http/https
          // 且禁止 cmd 元字符。
          if (!/^https?:\/\//i.test(url) || /["&|><%`^()]/.test(url)) {
            return { ok: false };
          }
          const cmd =
            process.platform === "darwin"
              ? ["open", url]
              : process.platform === "win32"
                ? ["cmd", "/c", "start", "", url]
                : ["xdg-open", url];
          spawn(cmd, { stdout: "ignore", stderr: "ignore" });
          return { ok: true };
        } catch {
          return { ok: false };
        }
      },

      generateGatewayKey: async () => {
        return { key: Gateway.generateGatewayApiKey() };
      },

      getDocuments: async (params) => {
        const limit = params?.limit ?? 50;
        const offset = params?.offset ?? 0;
        const search = params?.search?.trim();

        const selectFields = {
          id: documents.id,
          path: documents.path,
          type: documents.type,
          size: documents.size,
          status: documents.status,
          totalPages: documents.totalPages,
          processedPages: documents.processedPages,
          createdAt: documents.createdAt,
          processingStartedAt: documents.processingStartedAt,
          // OCR 记录回看：侧边栏列表要展示「建议复核」角标与来源模型。
          ocrEngine: documents.ocrEngine,
          ocrModelLabel: documents.ocrModelLabel,
          ocrQuality: documents.ocrQuality,
        };

        const baseQuery = search
          ? db
              .select(selectFields)
              .from(documents)
              .where(like(documents.path, `%${search}%`))
          : db.select(selectFields).from(documents);

        const countResult = search
          ? db
              .select({ count: sql<number>`count(*)` })
              .from(documents)
              .where(like(documents.path, `%${search}%`))
              .get()
          : db
              .select({ count: sql<number>`count(*)` })
              .from(documents)
              .get();

        const total = countResult?.count ?? 0;

        const docs = baseQuery.orderBy(desc(documents.createdAt)).limit(limit).offset(offset).all();
        if (docs.length === 0) return { documents: [], total };

        // 首页内容预览：识别记录的文件名常是 UUID，用识别文本做标题更有辨识度。
        const firstPages = db
          .select({ documentId: pages.documentId, markdown: pages.markdown })
          .from(pages)
          .where(
            inArray(
              pages.documentId,
              docs.map((d) => d.id),
            ),
          )
          .orderBy(asc(pages.pageNumber))
          .all();
        const previewByDoc = new Map<number, string>();
        for (const p of firstPages) {
          if (previewByDoc.has(p.documentId) || !p.markdown) continue;
          const firstLine =
            p.markdown
              .split("\n")
              .map((l) => l.trim())
              .find((l) => l.length > 0) ?? "";
          previewByDoc.set(
            p.documentId,
            firstLine
              .replace(/^[#>\s]+/, "")
              .replace(/[*`]/g, "")
              .trim()
              .slice(0, 60),
          );
        }

        // 缩略图：图片类文档且位于图片服务目录内 → 直接给可加载的 URL；PDF 用图标。
        const imagesBase = getImagesBaseDir();
        const kindOf = (d: (typeof docs)[number]): "image" | "pdf" | "other" => {
          if (d.type === "application/pdf" || /\.pdf$/i.test(d.path)) return "pdf";
          if (
            d.type.startsWith("image/") ||
            /\.(png|jpe?g|webp|bmp|tiff?|gif|heic|heif)$/i.test(d.path)
          )
            return "image";
          return "other";
        };

        return {
          documents: docs.map((d) => {
            const kind = kindOf(d);
            const thumbUrl =
              kind === "image" && d.path.startsWith(imagesBase + path.sep)
                ? chatImageUrl(path.relative(imagesBase, d.path))
                : null;
            return {
              ...d,
              name: path.basename(d.path),
              kind,
              thumbUrl,
              preview: previewByDoc.get(d.id) ?? null,
            };
          }),
          total,
        };
      },

      getDocument: async ({ id }) => {
        const doc = db.select().from(documents).where(eq(documents.id, id)).get();
        if (!doc) return { document: null };
        const docPages = db
          .select({
            pageNumber: pages.pageNumber,
            markdown: pages.markdown,
            raw: pages.raw,
            status: pages.status,
            error: pages.error,
            startedAt: pages.startedAt,
            completedAt: pages.completedAt,
            failedAt: pages.failedAt,
            ocrQuality: pages.ocrQuality,
          })
          .from(pages)
          .where(eq(pages.documentId, id))
          .orderBy(asc(pages.pageNumber))
          .all();
        return {
          document: { ...doc, name: path.basename(doc.path), pages: docPages },
        };
      },

      // webview 右键菜单的剪贴板桥：读 / 写都复用 agent-clipboard 的跨平台实现
      //（Windows 走 clip.exe 快路径 + powershell base64 通道，中文不会乱码）。
      // 实现是异步 spawn：等待 powershell / xclip 的几百毫秒到几秒里主进程
      // 照常响应（之前 spawnSync 会把整个应用冻结住）。
      webviewClipboardRead: async () => {
        const result = await readClipboardText();
        return result.ok ? { ok: true, text: result.text } : { ok: false, error: result.error };
      },
      webviewClipboardWrite: async (params) => {
        const result = await writeClipboardText(params.text);
        return result.ok ? { ok: true } : { ok: false, error: result.error };
      },

      // 远控指挥端转发键盘时的菜单 accelerator 豁免（见 menu.ts 说明）。
      setEditingShortcutsEnabled: async (params) => {
        setEditingShortcutsEnabled(params.enabled);
        return { ok: true };
      },

      openFileDialog: async (params) => {
        const canChooseDirectory = params?.canChooseDirectory === true;
        const canChooseFiles = params?.canChooseFiles ?? true;
        const allowsMultipleSelection = params?.allowsMultipleSelection ?? true;
        const allowedFileTypes =
          params?.allowedFileTypes ?? "pdf,png,jpg,jpeg,webp,tiff,bmp,heic,heif";

        // 选文件：Windows 上走我们自己的 GetOpenFileNameW —— electrobun 1.16.0 的
        // 原生实现会因为 SSO 字符串在 vector 扩容后被搬走，把过滤器的通配符显示成
        // 乱码（实测 `txt files (h.tx圑彛)`），1.18.1 仍带此 bug，只有 2.0.2 修了。
        // 详见 src/bun/win-file-dialog.ts 顶部的完整分析。
        if (process.platform === "win32" && !canChooseDirectory) {
          try {
            return pickFiles({
              allowedFileTypes: canChooseFiles ? allowedFileTypes : undefined,
              allowsMultipleSelection,
            });
          } catch (error) {
            // 兜底：FFI 侧的意外异常不能让整个 RPC 静默失败。
            const message = error instanceof Error ? error.message : String(error);
            logEvent({
              level: "error",
              source: "app",
              event: "open-file-dialog-failed",
              message,
              detail: { stage: "pickFiles" },
            });
            return { paths: [], error: message };
          }
        }

        // 选目录（或非 Windows 平台）仍走 electrobun：选目录需要
        // IFileOpenDialog 的 FOS_PICKFOLDERS，而它这条路**不带过滤器**，
        // 本来就不会触发上面那个乱码 bug。
        //
        // 注意选目录时必须**整个省略** allowedFileTypes，不能传 undefined：
        // electrobun 的 Utils.openFileDialog 用 `{...defaults, ...opts}` 合并，
        // 显式 undefined 会把默认值 "*" 顶掉，随后 toCString(undefined) 抛 TypeError。
        const opts: {
          startingFolder?: string;
          allowedFileTypes?: string;
          canChooseFiles?: boolean;
          canChooseDirectory?: boolean;
          allowsMultipleSelection?: boolean;
        } = { canChooseFiles, canChooseDirectory, allowsMultipleSelection };
        if (!canChooseDirectory) opts.allowedFileTypes = allowedFileTypes;
        try {
          const paths = await Utils.openFileDialog(opts);
          return { paths: (paths ?? []).filter((p) => p && p.length > 0) };
        } catch (error) {
          // electrobun 1.16.0 在两种情况下都会让原生侧返回 NULL，随后封装层
          // `filePath.toString()` 抛 TypeError —— 实测取消对话框就是这条路：
          //   TypeError: null is not an object (evaluating 'filePath.toString')
          // 取消是正常操作，不能给用户弹错误；但必须留痕，否则"真失败"无从查起。
          const message = error instanceof Error ? error.message : String(error);
          const dialogReturnedNothing = /null is not an object|Cannot read properties of null/.test(
            message,
          );
          logEvent({
            level: dialogReturnedNothing ? "debug" : "warn",
            source: "app",
            event: "open-file-dialog-failed",
            message,
            detail: { canChooseDirectory, dialogReturnedNothing },
          });
          // 只把**我们自己能确证的**失败透给 UI（例如选目录时 allowedFileTypes
          // 传成 undefined 那种 TypeError）；原生返回 NULL 一律按"用户取消"处理。
          return { paths: [], ...(dialogReturnedNothing ? {} : { error: message }) };
        }
      },

      addDocument: async ({ filePath }) => {
        const file = Bun.file(filePath);
        const result = db
          .insert(documents)
          .values({
            path: filePath,
            type: file.type || "application/octet-stream",
            size: file.size,
          })
          .returning({ id: documents.id })
          .get();

        return { id: result.id };
      },

      addDocumentByUpload: async ({ data, name, type }) => {
        if (data.length > 300 * 1024 * 1024) {
          throw new Error("文件过大（上限 300MB），请使用本地文件路径上传。");
        }
        const uploadsDir = getUploadsBaseDir();
        if (!existsSync(uploadsDir)) mkdirSync(uploadsDir, { recursive: true });

        const safeName = name.replace(/[^a-zA-Z0-9._-]/g, "_");
        let destPath = path.join(uploadsDir, safeName);
        if (existsSync(destPath)) {
          const ext = path.extname(safeName);
          const base = safeName.slice(0, -ext.length || undefined);
          let n = 1;
          while (existsSync(destPath)) {
            destPath = path.join(uploadsDir, `${base}_${n}${ext}`);
            n++;
          }
        }
        const buffer = Buffer.from(data, "base64");
        await Bun.write(destPath, buffer);

        const bunFile = Bun.file(destPath);
        const result = db
          .insert(documents)
          .values({
            path: destPath,
            type: bunFile.type || type || "application/octet-stream",
            size: buffer.length,
          })
          .returning({ id: documents.id })
          .get();

        return { id: result.id };
      },

      processDocument: async ({ id }) => {
        const doc = db.select().from(documents).where(eq(documents.id, id)).get();
        if (!doc) return { ok: false, error: "Document not found" };

        processDocumentPages(id);
        return { ok: true };
      },

      deleteDocument: async ({ id }) => {
        const doc = db.select().from(documents).where(eq(documents.id, id)).get();
        if (doc?.imagesDir && existsSync(doc.imagesDir)) {
          rmSync(doc.imagesDir, { recursive: true, force: true });
        }
        db.delete(pages).where(eq(pages.documentId, id)).run();
        db.delete(documents).where(eq(documents.id, id)).run();
        return { ok: true };
      },

      saveImageToDownloads: async ({ url, filename }) => {
        try {
          const parsed = new URL(url);
          // 源路径（URL 里可能带 %2f..%2f）与目标文件名都来自调用方，双向都要限位。
          const ref = decodeURIComponent(parsed.pathname).replace(/^\/+/, "");
          const filePath = safeJoin(getImagesBaseDir(), ref);
          if (!filePath || !existsSync(filePath)) return { ok: false };
          const name = safeBaseName(filename);
          if (!name) return { ok: false };
          const dest = path.join(Utils.paths.downloads, name);
          copyFileSync(filePath, dest);
          return { ok: true };
        } catch {
          return { ok: false };
        }
      },

      /** 把文本写到下载目录（WebView2 里 <a download>.click() 对 blob: URL 不触发下载，前端下载文本必须走 RPC）。 */
      saveTextToDownloads: async ({ text, filename }) => {
        try {
          const name = safeBaseName(filename);
          if (!name) return { ok: false, error: "文件名无效" };
          const dest = path.join(Utils.paths.downloads, name);
          writeFileSync(dest, text, "utf-8");
          return { ok: true, path: dest };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      // 通用二进制下载：webview 下载桥送 base64 过来，这里只负责安全落盘。
      // 同名文件加序号不覆盖（chart.png → chart(1).png），与浏览器下载习惯一致。
      // 带了会话 id（Agent 会话里点的下载按钮）时顺带登记成产出物：右侧面板
      // 直接预览 / 打开，不然表格、图表下载完只躺在系统下载目录里，找起来麻烦。
      saveDataToDownloads: async ({ name, dataBase64, conversationId }) => {
        try {
          const base = safeBaseName(name);
          if (!base) return { ok: false, error: "文件名无效" };
          const bytes = Uint8Array.from(atob(dataBase64), (c) => c.charCodeAt(0));
          if (bytes.length === 0) return { ok: false, error: "内容为空" };
          const dir = Utils.paths.downloads;
          const dot = base.lastIndexOf(".");
          const stem = dot > 0 ? base.slice(0, dot) : base;
          const ext = dot > 0 ? base.slice(dot) : "";
          let dest = path.join(dir, base);
          for (let n = 1; existsSync(dest); n += 1) {
            dest = path.join(dir, `${stem}(${n})${ext}`);
          }
          mkdirSync(dir, { recursive: true });
          writeFileSync(dest, bytes);
          if (conversationId) {
            // 登记失败不影响下载本身：文件已经落盘了，但必须留痕，否则
            // 现象是"下载成功了，产出物面板里却没有"，事后没有任何线索可查。
            try {
              recordArtifact({ conversationId, filePath: dest, workspace: dir, tool: "download" });
            } catch (error) {
              logEvent({
                level: "warn",
                source: "agent",
                event: "download.artifact_failed",
                message: `下载文件已落盘但登记产出物失败：${error instanceof Error ? error.message : String(error)}`,
                detail: { conversationId, filePath: dest },
              });
            }
          }
          return { ok: true, path: dest };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      /**
       * 导出 HTML / PDF / DOCX：前端给出已渲染并清理过的 HTML 片段，这里做图片内联、
       * 包壳、渲染与写盘。二进制一律由主进程落盘 —— WebView2 的 <a download> 对 blob 不触发。
       */
      exportMarkdownDocument: async (params) => {
        try {
          return await exportDocument(params);
        } catch (e) {
          const message = e instanceof Error ? e.message : String(e);
          logEvent({
            level: "error",
            source: "export",
            event: "export.document.rpc_failed",
            message: `导出请求异常：${message}`,
          });
          return { ok: false, error: message };
        }
      },

      loadMarkdownDraft: async () => loadMarkdownDraft(),

      saveMarkdownDraft: async ({ content, title }) => saveMarkdownDraft(content, title),

      /** 选择目录并把生成的音频文件复制到该目录（重名自动加序号）。 */
      saveAudioToFolder: async ({ url, filename }) => {
        try {
          const parsed = new URL(url);
          const relative = decodeURIComponent(parsed.pathname).replace(/^\/+/, "");
          const base = path.resolve(getImagesBaseDir());
          const src = path.resolve(base, relative);
          if (!src.startsWith(base + path.sep) || !existsSync(src)) {
            return { ok: false, error: "音频文件不存在" };
          }
          const dirs = await Utils.openFileDialog({
            startingFolder: Utils.paths.downloads,
            canChooseFiles: false,
            canChooseDirectory: true,
            allowsMultipleSelection: false,
          });
          const dir = (dirs ?? [])[0]?.trim();
          if (!dir) return { ok: false, canceled: true };

          const safeName = path.basename(filename).replace(/[\\/:*?"<>|]/g, "_") || "audio.mp3";
          const ext = path.extname(safeName);
          const stem = path.basename(safeName, ext);
          let dest = path.join(dir, safeName);
          let i = 1;
          while (existsSync(dest)) {
            dest = path.join(dir, `${stem} (${i})${ext}`);
            i++;
          }
          copyFileSync(src, dest);
          return { ok: true, path: dest };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      showInExplorer: async ({ filePath }) => {
        try {
          Utils.showItemInFolder(filePath);
          return { ok: true };
        } catch {
          return { ok: false };
        }
      },

      getUpdateState: async () => {
        return updateState;
      },

      applyUpdate: async () => {
        logEvent({
          level: "info",
          source: "update",
          event: "update.apply.requested",
          message: "用户请求应用更新（重启更新）",
        });
        // 立即进入 applying + preparing：校验与多实例收敛最长要等 20s+，
        // 这段时间 banner / 设置页按钮要显示「正在应用」，而不是让用户盯着按钮没反应。
        updateState.status = "applying";
        updateState.progress = undefined;
        updateState.phase = "preparing";
        broadcastUpdateStatus();
        try {
          // 退出前的最后一道门：helper 只在应用退出后才校验载荷，失败时无任何兜底
          // （2026-10-30 现场：InvalidUpdatePath，应用关闭后再也不打开）。这里在
          // 退出之前把坏包拦下——宁可让用户重新下载，也不赌 helper。
          const channelRoot = getDataDir();
          const prepared = loadPreparedUpdateRecord(channelRoot);
          if (prepared.ok) {
            const verify = await verifyPreparedUpdatePayload(channelRoot, prepared.record);
            if (!verify.ok) {
              discardPreparedUpdate(channelRoot);
              logEvent({
                level: "error",
                source: "update",
                event: "update.apply.verify_failed",
                message: `更新包校验失败，已取消应用并丢弃载荷：${verify.error}`,
                detail: { error: verify.error, version: prepared.record.version },
              });
              updateState.status = "error";
              updateState.progress = undefined;
              updateState.phase = undefined;
              updateState.error = `更新包校验失败：${verify.error}。已丢弃坏包，请稍后重新检查更新。`;
              broadcastUpdateStatus();
              return { ok: false, error: updateState.error };
            }
            logEvent({
              level: "info",
              source: "update",
              event: "update.apply.verify_ok",
              message: `更新包校验通过（v${prepared.record.version}）`,
            });
          }
          // 先收敛多实例：swap 阶段要求 app/ 零占用，其他实例不死必然 AccessDenied，
          // 之前的表现就是"重启更新后仍是旧版本"的死循环。
          const prep = await prepareApplyUpdate();
          if (!prep.ok) {
            updateState.status = "error";
            updateState.progress = undefined;
            updateState.phase = undefined;
            updateState.error = prep.error;
            broadcastUpdateStatus();
            return { ok: false, error: prep.error };
          }
          logEvent({
            level: "info",
            source: "update",
            event: "update.apply.armed",
            message: "已注册计划任务，应用即将退出，由更新管理器接管换文件与重启",
          });
          // 退出前拉起进度窗看门狗（先隐藏），等主进程真正退出后才显示。
          // 必须在 Updater.applyUpdate() 之前：那之后应用随时可能退出，来不及拉起。
          spawnUpdateProgressWindow({
            channelRoot,
            newVersion: prepared.ok ? prepared.record.version : (updateState.newVersion ?? ""),
            parentPid: process.pid,
          });
          Updater.applyUpdate();
          return { ok: true };
        } catch (err: any) {
          // 任何未预料异常都必须把状态从 applying 翻回 error，否则 banner 会永远
          // 停在「正在应用」、按钮再也点不动（旧代码没有 try/catch，现场踩过）。
          const message = `更新启动失败：${err?.message ?? String(err)}`;
          logEvent({
            level: "error",
            source: "update",
            event: "update.apply.exception",
            message,
          });
          updateState.status = "error";
          updateState.progress = undefined;
          updateState.phase = undefined;
          updateState.error = message;
          broadcastUpdateStatus();
          return { ok: false, error: message };
        }
      },

      checkReleaseUpdate: async ({ force }) => {
        return ReleaseCheck.checkReleaseUpdate(force === true);
      },

      getReleaseCheck: async () => {
        return ReleaseCheck.getReleaseCheckResult();
      },

      startAutoUpdate: async () => {
        void checkForUpdate();
        return { ok: true };
      },

      openPath: async ({ path: target }) => {
        try {
          // 防御 cmd /c start 命令注入（同 openGatewayDocs）：Windows 上禁止 cmd 元字符。
          if (process.platform === "win32" && /["&|><%`^()]/.test(target)) {
            return { ok: false };
          }
          const cmd =
            process.platform === "darwin"
              ? ["open", target]
              : process.platform === "win32"
                ? ["cmd", "/c", "start", "", target]
                : ["xdg-open", target];
          spawn(cmd, { stdout: "ignore", stderr: "ignore" });
          return { ok: true };
        } catch {
          return { ok: false };
        }
      },

      // Chat
      listConversations: async (params) => {
        return { conversations: Chat.listConversations(params?.app) };
      },

      getConversation: async ({ id }) => {
        return Chat.getConversation(id);
      },

      exportConversationToDownloads: async ({ id, format }) => {
        try {
          const { conversation, messages } = Chat.getConversation(id);
          if (!conversation) return { ok: false, error: "Conversation not found" };
          const isJson = format === "json";
          const agentEvents = isJson
            ? toExportableAgentEvents(Agent.listAgentEvents(id))
            : undefined;
          const text = isJson
            ? conversationToJSON(conversation, messages, agentEvents)
            : conversationToMarkdown(conversation, messages);
          const filename = isJson
            ? conversationFilenameJSON(conversation)
            : conversationFilename(conversation);
          const dest = path.join(Utils.paths.downloads, filename);
          // USERPROFILE\Downloads 可能不存在（下载目录被重定向的机器）：先建目录，
          // 否则 writeFileSync 抛 ENOENT，用户只看到「下载失败」红 toast。
          mkdirSync(Utils.paths.downloads, { recursive: true });
          writeFileSync(dest, text, "utf-8");
          // 不弹 toast：登记进「下载管理」历史，用户在顶栏下载面板里能看到成品。
          downloadManager.registerCompletedExport(filename, dest);
          return { ok: true, path: dest };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      exportAllConversationsToDownloads: async (params) => {
        try {
          const convs = Chat.listConversations(params?.app);
          const isJson = params?.format === "json";
          const items = convs.map((c) => {
            const { messages } = Chat.getConversation(c.id);
            const agentEvents = isJson
              ? toExportableAgentEvents(Agent.listAgentEvents(c.id))
              : undefined;
            return { conversation: c, messages, agentEvents };
          });
          const text = isJson ? conversationsToJSON(items) : conversationsToMarkdown(items);
          const filename = isJson ? allConversationsFilenameJSON() : allConversationsFilename();
          const dest = path.join(Utils.paths.downloads, filename);
          mkdirSync(Utils.paths.downloads, { recursive: true });
          writeFileSync(dest, text, "utf-8");
          downloadManager.registerCompletedExport(filename, dest);
          return { ok: true, path: dest, count: items.length };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      importConversationsFromJSON: async ({ text }) => {
        try {
          const parsed = parseConversationsJSON(text);
          if (!parsed.ok) return { ok: false, error: parsed.error };
          let count = 0;
          for (const item of parsed.items) {
            Chat.importConversation(item);
            count++;
          }
          return { ok: true, count };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      createConversation: async (params) => {
        return { conversation: Chat.createConversation(params?.title, params?.app) };
      },

      deleteConversation: async ({ id }) => {
        Agent.deleteConversationEvents(id);
        Chat.deleteConversation(id);
        return { ok: true };
      },

      togglePinConversation: async ({ id }) => {
        return Chat.togglePinConversation(id);
      },

      setConversationPinned: async ({ id, pinned }) => {
        return Chat.setConversationPinned(id, pinned);
      },

      sendChatMessage: async ({ conversationId, content, images, webSearch, files, kbIds }) => {
        return Chat.sendMessage(conversationId, content, images ?? [], { webSearch, files, kbIds });
      },

      deleteMessage: async ({ conversationId, messageId }) => {
        return Chat.deleteMessage(conversationId, messageId);
      },

      regenerateMessage: async ({ conversationId, messageId }) => {
        return Chat.regenerateMessage(conversationId, messageId);
      },

      translateMessage: async ({ conversationId, messageId, targetLang }) => {
        return Chat.translateMessage(conversationId, messageId, targetLang);
      },

      runTranslation: async (params) => {
        try {
          return await Translate.runTranslation(params);
        } catch (e) {
          return { error: e instanceof Error ? e.message : String(e) };
        }
      },
      runSimulMtTranslation: async (params) => {
        try {
          return await SimulMt.runSimulMtTranslation(params);
        } catch (e) {
          return { error: e instanceof Error ? e.message : String(e) };
        }
      },

      listTranslationRecords: async (params) => {
        return { records: Translate.listTranslationRecords(params?.limit) };
      },

      deleteTranslationRecord: async ({ id }) => {
        return Translate.deleteTranslationRecord(id);
      },

      extractTranslationDocumentText: async ({ data, name }) => {
        try {
          return await TranslateDoc.extractDocumentTextForTranslation(data, name);
        } catch (e) {
          return { error: e instanceof Error ? e.message : String(e) };
        }
      },

      runTranslationBatched: async (params) => {
        try {
          return await Translate.runTranslationBatched(params);
        } catch (e) {
          return { error: e instanceof Error ? e.message : String(e) };
        }
      },

      cancelTranslationBatched: async ({ batchId }) => {
        Translate.cancelTranslationBatch(batchId);
        return { ok: true };
      },

      getPromptLibraryStats: async () => {
        return { counts: PromptLib.countPromptsByKind() };
      },

      listPromptCategories: async ({ kind }) => {
        return { categories: PromptLib.listCategories(kind) };
      },

      listPrompts: async (params) => {
        return PromptLib.listPrompts(params);
      },

      ensurePromptMedia: async ({ path }) => {
        return { url: await PromptLib.ensurePromptMedia(path) };
      },

      listMyPrompts: async (params) => {
        return Up.listMyPrompts(params);
      },

      listMyPromptCategories: async () => {
        return { categories: Up.listMyPromptCategories() };
      },

      listMyPromptSourceKeys: async () => {
        return { keys: Up.listMyPromptSourceKeys() };
      },

      getMyPromptStats: async () => {
        return { counts: Up.countMyPromptsByKind() };
      },

      createMyPrompt: async (params) => {
        return { item: Up.createMyPrompt(params) };
      },

      importMyPromptFromPlaza: async ({ sourceId }) => {
        return Up.importMyPromptFromPlaza(sourceId);
      },

      updateMyPrompt: async ({ id, patch }) => {
        return { item: Up.updateMyPrompt(id, patch) };
      },

      deleteMyPrompt: async ({ id }) => {
        return Up.deleteMyPrompt(id);
      },

      listChatModels: async () => {
        return listChatModels();
      },

      selectChatModel: async ({ type, value, providerId }) => {
        return selectChatModel(type, value, providerId);
      },

      updateConversationModel: async ({ conversationId, modelId }) => {
        return Chat.updateConversationModel(conversationId, modelId);
      },

      stopChatMessage: async ({ conversationId }) => {
        return { ok: Chat.stopChatGeneration(conversationId) };
      },

      // Agent（衍智体 Harness）
      sendAgentMessage: async ({ conversationId, content, mode, workspace, files, imagePaths }) => {
        // fire-and-forget（2026-11-17）：此前这里 await 整个回合（orchestrateTurn →
        // runAgentTurn），webview 端 maxRequestTime = 60 分钟一到就 reject
        // "RPC request timed out." —— 回合内任何长时间挂起（授权等待 / ask_user /
        // 长工具）都会撞上它，前端把传输层超时当回合错误渲染，而主进程还在跑，
        // 运行守卫继续拒收新消息，前后端状态分裂。
        // 改法：同步预检运行守卫后**立即返回**，回合异步执行；收尾信号走推送
        // （agentRunState(running=false) + chatDone，chatDone 自带 error 字段，
        // runAgentTurn 的所有早退失败路径都会 emitDone —— 见 agent.ts）。
        if (Agent.isAgentRunning(conversationId)) {
          return {
            ok: false as const,
            error: "Agent 正在运行中，请等待完成或使用插话/排队功能。",
          };
        }
        void orchestrateTurn({
          conversationId,
          content,
          mode: (mode ?? undefined) as AgentMode | undefined,
          workspace: workspace ?? undefined,
          files: files ?? undefined,
          imagePaths: imagePaths ?? undefined,
        }).catch((e) => {
          // orchestrateTurn 内部已兜底大部分异常；这里是最后的防线（比如画像
          // 构建前的同步抛错）。logEvent 落 app.log，chatDone 推送由 runAgentTurn
          // 自己的 try/finally 负责 —— 真走到这里说明回合根本没起来。
          // 磁盘写满例外：写入失败会让回合起不来且 chatDone 永不推送，前端会
          // 一直转圈。这里补一条明确的错误终态，让用户看到原因并停下来。
          if (isDiskFullError(e)) {
            Agent.reportDiskFullFromDispatch(conversationId, e);
          }
          logEvent({
            level: "error",
            source: "agent",
            event: "agent.turn.dispatch_failed",
            message: `回合派发失败：${e instanceof Error ? e.message : String(e)}`,
            detail: { conversationId },
          });
        });
        return { ok: true };
      },

      stopAgentRun: async ({ conversationId }) => {
        return Agent.stopAgentRun(conversationId);
      },
      followUpAgentMessage: async ({ conversationId, content, mode, workspace }) => {
        return Agent.followUpAgentMessage({ conversationId, content, mode, workspace });
      },
      listQueuedAgentMessages: async ({ conversationId }) => {
        return { messages: Agent.listQueuedMessages(conversationId) };
      },
      removeQueuedAgentMessage: async ({ conversationId, id }) => {
        return { messages: Agent.removeQueuedMessage(conversationId, id) };
      },
      runQueuedAgentMessage: async ({ conversationId, id }) => {
        return Agent.runQueuedAgentMessage({ conversationId, id });
      },

      regenerateAgentMessage: async ({ conversationId, messageId }) => {
        return Agent.regenerateAgentMessage(conversationId, messageId);
      },

      listAgentEvents: async ({ conversationId, afterId }) => {
        return { events: Agent.listAgentEvents(conversationId, afterId ?? 0) };
      },

      getAgentRunState: async ({ conversationId }) => {
        return Agent.getAgentRunState(conversationId);
      },

      getScaffoldStatus: async ({ conversationId }) => {
        return Agent.getScaffoldStatus(conversationId);
      },

      listAgentTools: async (params) => {
        const mode = params?.mode as AgentMode | undefined;
        return { tools: await Agent.listAgentTools(mode) };
      },

      // ---- Agent 会话管理 ----
      listAgentSessions: async (params) => {
        return { sessions: Agent.listAgentSessions(params ?? undefined) };
      },
      searchAgentSessions: async ({ query, limit }) => {
        return { hits: Agent.searchAgentSessions(query, limit ?? 20) };
      },
      createAgentSession: async (params) => {
        return { session: Agent.createAgentSession(params ?? undefined) };
      },
      forkAgentSession: async ({ conversationId, messageId }) => {
        return Chat.forkConversation(conversationId, messageId);
      },
      renameAgentSession: async ({ conversationId, title }) => {
        return Chat.renameConversation(conversationId, title);
      },
      setAgentSessionPinned: async ({ conversationId, pinned }) => {
        const result = Chat.setConversationPinned(conversationId, pinned);
        return { ok: result.ok };
      },
      setAgentSessionArchived: async ({ conversationId, archived }) => {
        // 归档等价于"把这条会话收起来"：归档时顺手停掉正在跑的运行。
        if (archived) Agent.stopAgentRun(conversationId);
        return Chat.setConversationArchived(conversationId, archived);
      },
      setAgentSessionWorkspace: async ({ conversationId, workspace }) => {
        Agent.setConversationWorkspace(conversationId, workspace);
        return { ok: true, workspace: Agent.workspaceForConversation(conversationId) };
      },

      // ---- Agent 交互 ----
      listAgentInteractions: async ({ conversationId }) => {
        const all = Agent.listAgentInteractions(conversationId);
        return { permissions: all.permissions, questions: all.questions };
      },
      respondAgentPermission: async ({ id, reply }) => {
        return respondAgentPermissionRequest(id, reply);
      },
      respondHitlReview: async ({ itemId, action }) => {
        // resolveReviewItem 内部发变更事件，灵动岛的待审列表据此自行刷新。
        return resolveReviewItem({ itemId, action });
      },
      respondAgentQuestion: async ({ id, answers }) => {
        return respondAgentQuestionRequest(id, answers);
      },
      touchAgentInteraction: async ({ kind, id }) => {
        return {
          ok: kind === "permission" ? touchPendingPermission(id) : touchPendingQuestion(id),
        };
      },
      listAgentTodos: async ({ conversationId }) => {
        return { todos: listAgentTodoItems(conversationId) };
      },
      clearAgentTodos: async ({ conversationId }) => {
        clearAgentTodoItems(conversationId);
        return { ok: true };
      },
      getAgentGoal: async ({ conversationId }) => {
        return { goal: goalView(conversationId) };
      },
      setAgentGoalStatus: async ({ conversationId, status, outcome }) => {
        const goal = setAgentGoalStatus(conversationId, status, outcome ?? null);
        return { ok: goal !== null, goal: goalView(conversationId) };
      },
      getAgentPlan: async ({ conversationId }) => {
        const plan = getAgentPlan(conversationId);
        return { plan, approved: Boolean(plan?.approvedAt) };
      },
      approveAgentPlan: async ({ conversationId }) => {
        const result = approveAgentPlan(conversationId);
        if (!result.ok) return { ok: false, error: result.error };
        // 批准 = 立刻开始执行：切到 Agent 模式，把方案正文作为这一轮的开工说明。
        Agent.setAgentMode("agent");
        const content = [
          "按下面这份**已经批准**的方案执行。",
          "",
          "要求：严格按方案走，不要顺手扩大范围；方案里没写、但执行中发现必须改的地方，",
          "先在回复里说明再改。每完成一步，用方案里写的验证方式确认一次。",
          "",
          "--- 已批准的方案 ---",
          result.plan!.content,
        ].join("\n");
        void Agent.runAgentTurn({ conversationId, content }).catch(() => {
          // 执行轮失败会在会话里留下错误轨迹，界面能看到。
        });
        return { ok: true };
      },
      clearAgentPlan: async ({ conversationId }) => {
        clearAgentPlan(conversationId);
        return { ok: true };
      },
      getAgentPlanTasks: async ({ planConversationId }) => ({
        tasks: PlanTasks.listPlanTasks(planConversationId).map((task) => ({
          id: task.id,
          conversationId: task.conversationId,
          title: task.title,
          body: task.body,
          status: task.status,
          error: task.error,
          sortOrder: task.sortOrder,
          createdAt: task.createdAt,
        })),
        maxParallel: PlanTasks.maxParallelTasks(),
      }),
      deriveAgentPlanTasks: async ({ planConversationId, tasks }) => {
        const result = await PlanTasks.deriveTasksFromPlan(planConversationId, {
          ...(tasks && tasks.length ? { tasks } : {}),
        });
        return result.ok
          ? { ok: true, created: result.created, conversationIds: result.conversationIds }
          : { ok: false, error: result.error };
      },
      retryAgentPlanTask: async ({ taskId }) => {
        const result = await PlanTasks.retryPlanTask(taskId);
        return result.ok ? { ok: true } : { ok: false, error: result.error };
      },
      listAgentArtifacts: async ({ conversationId }) => {
        return { artifacts: listAgentArtifactItems(conversationId) };
      },
      readAgentArtifact: async ({ artifactId }) => {
        const found = getAgentArtifact(artifactId);
        if (!found) throw new Error("Artifact not found");
        const content = readAgentArtifactFile(found.absPath);
        return {
          kind: content.kind,
          text: content.text,
          dataUrl: content.dataUrl,
          truncated: content.truncated,
          size: content.size,
          title: found.title,
        };
      },
      deleteAgentArtifact: async ({ artifactId }) => {
        deleteAgentArtifactRow(artifactId);
        return { ok: true };
      },
      openAgentArtifactExternal: async ({ artifactId }) => {
        if (!getAgentArtifact(artifactId)) throw new Error("Artifact not found");
        return { ok: Utils.openExternal(artifactPreviewUrl(artifactId)) };
      },
      revealAgentArtifact: async ({ artifactId }) => {
        const found = getAgentArtifact(artifactId);
        if (!found) throw new Error("Artifact not found");
        Utils.showItemInFolder(found.absPath);
        return { ok: true };
      },
      saveAgentArtifactToFolder: async ({ artifactId }) => {
        try {
          const found = getAgentArtifact(artifactId);
          if (!found || !existsSync(found.absPath)) return { ok: false, error: "产出物文件不存在" };
          const dirs = await Utils.openFileDialog({
            startingFolder: Utils.paths.downloads,
            canChooseFiles: false,
            canChooseDirectory: true,
            allowsMultipleSelection: false,
          });
          const dir = (dirs ?? [])[0]?.trim();
          if (!dir) return { ok: false, canceled: true };
          const name = safeBaseName(found.title);
          if (!name) return { ok: false, error: "文件名无效" };
          const ext = path.extname(name);
          const stem = path.basename(name, ext);
          let dest = path.join(dir, name);
          let i = 1;
          while (existsSync(dest)) dest = path.join(dir, `${stem} (${i++})${ext}`);
          copyFileSync(found.absPath, dest);
          return { ok: true, path: dest };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },
      listWorkspaceFiles: async (params) => {
        const root = params?.workspace?.trim()
          ? path.resolve(params.workspace)
          : Agent.getAgentWorkspace();
        // 登记工作区根目录，预览地址里只出现 rootId（见 image-server 的 /workspace 路由）。
        return { root, rootId: registerWorkspaceRoot(root), nodes: workspaceTree(root) };
      },
      getWorkspaceChanges: async (params) => {
        const root = params?.workspace?.trim()
          ? path.resolve(params.workspace)
          : Agent.getAgentWorkspace();
        return getWorkspaceChanges(root);
      },
      getWorkspaceDiff: async ({ path: filePath, workspace }) => {
        const root = workspace?.trim() ? path.resolve(workspace) : Agent.getAgentWorkspace();
        return getWorkspaceDiff(root, filePath);
      },
      startTerminal: async (params) => {
        const cwd = params?.cwd?.trim() ? path.resolve(params.cwd) : Agent.getAgentWorkspace();
        return startTerminal({ cwd, cols: params?.cols, rows: params?.rows });
      },
      writeTerminal: async ({ id, data }) => ({ ok: writeTerminal(id, data) }),
      resizeTerminal: async ({ id, cols, rows }) => ({ ok: resizeTerminal(id, cols, rows) }),
      closeTerminal: async ({ id }) => {
        closeTerminal(id);
        return { ok: true };
      },
      getTerminal: async ({ id }) => getTerminalSession(id),
      readWorkspaceFile: async ({ path: filePath, workspace }) => {
        const root = workspace?.trim() ? path.resolve(workspace) : Agent.getAgentWorkspace();
        const content = readWorkspaceFileContent(root, filePath);
        return {
          kind: content.kind,
          text: content.text,
          dataUrl: content.dataUrl,
          size: content.size,
        };
      },

      // ---- Agent 权限 ----
      getAgentPermissions: async (params) => {
        const workspace = params?.workspace?.trim()
          ? path.resolve(params.workspace)
          : Agent.getAgentWorkspace();
        const conversationId = params?.conversationId ?? null;
        const rows = Permissions.listPermissionRows();
        return {
          mode: Permissions.approvalMode(),
          rules: Permissions.settingRules().map((rule) => ({ ...rule })),
          effective: Permissions.summarizeEffectivePermissions(conversationId, workspace),
          authorizedFolders: Permissions.getAuthorizedFolders(),
          commandRiskMode: CommandRisk.commandRiskMode(),
          maxParallelTasks: PlanTasks.maxParallelTasks(),
          sessionGrants: rows
            .filter((row) => row.scope === "session")
            .map((row) => ({
              id: row.id,
              permission: row.permission,
              pattern: row.pattern,
              action: row.action,
              scopeRef: row.scopeRef,
            })),
        };
      },
      setAgentCommandRiskMode: async ({ mode }) => {
        updateSettings({ AGENT_COMMAND_RISK_AI: mode });
        return { ok: true };
      },
      setAgentMaxParallelTasks: async ({ max }) => {
        if (!Number.isInteger(max) || max < 1 || max > 8) {
          return { ok: false, error: "并行上限必须是 1~8 的整数。" };
        }
        updateSettings({ AGENT_MAX_PARALLEL_TASKS: String(max) });
        return { ok: true };
      },
      setAgentApprovalMode: async ({ mode }) => {
        updateSettings({ AGENT_APPROVAL_MODE: mode });
        return { ok: true };
      },
      setAgentPermissionRules: async ({ rules }) => {
        for (const rule of rules) {
          if (!rule?.permission?.trim() || !rule?.pattern?.trim()) {
            return { ok: false, error: "权限名与模式都不能为空" };
          }
        }
        updateSettings({ AGENT_PERMISSION_RULES: JSON.stringify(rules) });
        return { ok: true };
      },
      deleteAgentPermissionRule: async ({ id }) => {
        Permissions.deletePermissionRow(id);
        return { ok: true };
      },
      clearAgentPermissionGrants: async ({ conversationId, workspace, scope }) => {
        const ref =
          scope === "session"
            ? String(conversationId ?? 0)
            : path.resolve(workspace?.trim() ? workspace : Agent.getAgentWorkspace());
        Permissions.clearPermissions(scope, ref);
        return { ok: true };
      },
      setAgentAuthorizedFolders: async ({ folders }) => {
        Permissions.setAuthorizedFolders(folders);
        return { ok: true };
      },
      getAgentCapabilities: async () => ({
        visionTool: (getSetting("AGENT_VISION_TOOL") as "auto" | "on" | "off") || "auto",
        visionAvailable: chatModelSupportsImages(),
        modelName: getChatModelLabel(),
      }),
      setAgentCapabilities: async ({ visionTool }) => {
        if (visionTool) updateSettings({ AGENT_VISION_TOOL: visionTool });
        return { ok: true };
      },
      getAgentInstructions: async (params) => {
        const workspace = params?.workspace?.trim()
          ? path.resolve(params.workspace)
          : Agent.getAgentWorkspace();
        const loaded = loadProjectInstructions(workspace);
        return {
          enabled: projectDocEnabled(),
          maxBytes: projectDocMaxBytes(),
          workspace,
          truncated: loaded.truncated,
          files: loaded.files.map((file) => ({
            path: file.path,
            source: file.source,
            bytes: Buffer.byteLength(file.contents, "utf8"),
          })),
          userPath: userInstructionsPath(),
        };
      },
      setAgentInstructions: async ({ enabled, maxBytes }) => {
        const patch: Record<string, string> = {};
        if (enabled !== undefined) patch.AGENT_PROJECT_DOC = enabled ? "1" : "0";
        if (maxBytes !== undefined) {
          if (!Number.isFinite(maxBytes) || maxBytes < 512) return { ok: false };
          patch.AGENT_PROJECT_DOC_MAX_BYTES = String(Math.floor(maxBytes));
        }
        if (Object.keys(patch).length) updateSettings(patch);
        return { ok: true };
      },
      listAgentSnapshots: async (params) => {
        const workspace = Agent.getAgentWorkspace();
        const status = await Snapshots.snapshotStatus(workspace);
        // 分叉会话可回退到父会话到分叉点为止的快照：查一次 conversations 拿 fork 信息。
        let forkedFromId: number | null = null;
        let forkedAtMessageId: number | null = null;
        if (params?.conversationId != null) {
          const conv = db
            .select()
            .from(conversations)
            .where(eq(conversations.id, params.conversationId))
            .get();
          forkedFromId = conv?.forkedFromId ?? null;
          forkedAtMessageId = conv?.forkedAtMessageId ?? null;
        }
        return {
          enabled: status.enabled,
          gitAvailable: status.gitAvailable,
          workspace,
          turns: status.turns,
          snapshots: Snapshots.listTurnSnapshots(
            params?.conversationId,
            forkedFromId,
            forkedAtMessageId,
          ).map((snapshot) => ({
            id: snapshot.id,
            messageId: snapshot.messageId,
            label: snapshot.label,
            createdAt: snapshot.createdAt,
            files: snapshot.files,
          })),
          usage: status.usage,
          gcThresholds: status.gcThresholds,
        };
      },
      gcAgentSnapshots: async () => {
        const result = await Snapshots.maybeGcSnapshotRepo(Agent.getAgentWorkspace(), {
          force: true,
        });
        return {
          ok: result.ran,
          ran: result.ran,
          ...(result.reason ? { reason: result.reason } : {}),
          freedBytes: result.freedBytes,
          bytesBefore: result.bytesBefore,
          bytesAfter: result.bytesAfter,
        };
      },
      previewAgentSnapshot: async ({ id }) => await Snapshots.previewSnapshotChanges(id),
      revertAgentSnapshot: async ({ id }) => {
        const result = await Snapshots.revertToSnapshot(id);
        if (!result.ok) return { ok: false, error: result.error };
        // 回退是"工作区被改动"的大动作，通知中心留一条，用户离开界面也能看到发生了什么。
        Notifications.notify({
          kind: "info",
          title: "已回退到回合快照",
          body: `还原 ${result.restored.length} 个文件、删除 ${result.removed.length} 个`,
        });
        return { ok: true, restored: result.restored, removed: result.removed };
      },
      setAgentSnapshots: async ({ enabled }) => {
        updateSettings({ AGENT_SNAPSHOTS: enabled ? "1" : "0" });
        return { ok: true };
      },
      listTrashItems: async () => {
        const { items, totalBytes } = Trash.listTrashItems();
        return {
          ok: true,
          items: items.map((item) => ({
            id: item.id,
            name: item.name,
            originalPath: item.originalPath,
            kind: item.kind,
            sizeBytes: item.sizeBytes,
            deletedAt: item.deletedAt,
            ...(item.conversationId !== undefined ? { conversationId: item.conversationId } : {}),
            source: item.source,
          })),
          totalBytes,
          settings: Trash.trashSettings(),
        };
      },
      restoreTrashItem: async ({ id }) => {
        const result = Trash.restoreTrashItem(id);
        return result.ok
          ? { ok: true, restoredPath: result.value }
          : { ok: false, error: result.error };
      },
      purgeTrashItem: async ({ id }) => {
        const result = Trash.purgeTrashItem(id);
        return result.ok ? { ok: true } : { ok: false, error: result.error };
      },
      emptyTrash: async () => {
        const result = Trash.emptyTrash();
        return result.ok ? { ok: true, removed: result.value } : { ok: false, error: result.error };
      },
      setTrashSettings: async ({ enabled, retentionDays, maxGb }) => {
        const updates: Record<string, string> = {};
        if (enabled !== undefined) updates.AGENT_TRASH_ENABLED = enabled ? "1" : "0";
        if (retentionDays !== undefined) updates.TRASH_RETENTION_DAYS = String(retentionDays);
        if (maxGb !== undefined) updates.TRASH_MAX_GB = String(maxGb);
        if (Object.keys(updates).length) updateSettings(updates);
        return { ok: true };
      },
      getAgentContextUsage: async ({ conversationId }) => Context.contextUsage(conversationId),
      getTokenCalibration: async ({ model }) => ({
        ratio: getTokenCalibrationRatio(model ?? getChatRequestModelId()),
      }),
      compactAgentConversation: async ({ conversationId }) =>
        Agent.compactConversationNow(conversationId),
      getAgentSessionStatus: async ({ conversationId }) => {
        const status = Agent.describeAgentSession(conversationId);
        return {
          model: status.model,
          mode: status.mode,
          workspace: status.workspace,
          serverMode: status.serverMode,
          contextWindow: status.contextWindow,
          contextBudget: status.contextBudget,
          usedTokens: status.usedTokens,
          remainingTokens: status.remainingTokens,
          percent: status.percent,
          usageSource: status.usageSource,
          approvalMode: status.approvalMode,
          thinkingLevel: status.thinkingLevel,
          sandboxMode: status.sandboxMode,
          droppedSoFar: status.droppedSoFar,
        };
      },
      getAgentEvolution: async () => {
        const state: EvolutionState = getEvolutionState();
        return {
          mode: getSetting("AGENT_EVOLVE_MODE"),
          idleMs: Number(getSetting("AGENT_EVOLVE_IDLE_MS")) || 0,
          intervalMs: Number(getSetting("AGENT_EVOLVE_INTERVAL_MS")) || 0,
          state: {
            round: state.round,
            phase: state.phase,
            usedModel: state.usedModel,
            conclusion: state.conclusion,
            lastRunAt: state.lastRunAt,
            idle: state.idle,
            running: state.running,
          },
          recent: recentRuns(10),
        };
      },
      getAdaptiveSwitch: async () => {
        const state: AdaptiveSwitchState = getAdaptiveSwitchState();
        return {
          enabled: state.enabled,
          mode: state.mode,
          confidence: state.confidence,
          decision: state.decision,
          lowConfidenceStreak: state.lowConfidenceStreak,
          fallbackPairCount: state.fallbackPairCount,
        };
      },
      getCompetence: async () => {
        const score: CompetenceScore = evaluateCompetence();
        return {
          overall: score.overall,
          toolSuccess: score.toolSuccess,
          userSatisfaction: score.userSatisfaction,
          selfHealRate: score.selfHealRate,
          compactionRobustness: score.compactionRobustness,
          independence: score.independence,
          evaluatedAt: score.evaluatedAt,
          sampleSize: score.sampleSize,
        };
      },
      getCompetenceTrend: async () => {
        const trend: CompetenceTrend = getCompetenceTrend();
        return {
          current: trend.current,
          declining: trend.declining,
          lowConfidenceStreak: trend.lowConfidenceStreak,
          fallbackPairs: trend.fallbackPairs,
          shouldEvolve: trend.shouldEvolve,
          evolveReason: trend.evolveReason,
        };
      },
      getCharterRules: async () => {
        const { listCharterRules } = await import("../agent-alignment-guard");
        return listCharterRules();
      },
      getAlignmentChecks: async ({ limit }) => {
        const { recentAlignmentChecks } = await import("../agent-alignment-guard");
        return recentAlignmentChecks(limit ?? 50);
      },
      getEvolutionStrategies: async ({ limit }) => {
        const { recentStrategies } = await import("../agent-evolution-strategy");
        return recentStrategies(limit ?? 20);
      },
      exportFallbackTrainingPairs: async ({ maxSize }) => {
        const { exportFallbackTrainingPairs } = await import("../agent-adaptive-switch");
        return exportFallbackTrainingPairs(maxSize ?? 100);
      },
      getSkillVersions: async ({ skillId, limit }) => {
        const { listSkillVersions } = await import("../agent-skill-version");
        return listSkillVersions(skillId, limit ?? 20);
      },
      rollbackSkill: async ({ skillId, targetVersion }) => {
        const { rollbackSkill } = await import("../agent-skill-version");
        return rollbackSkill(skillId, targetVersion);
      },
      getStrategyEffectSummary: async ({ limit }) => {
        const { strategyEffectSummary } = await import("../agent-evolution-executor");
        return strategyEffectSummary(limit ?? 50);
      },
      getEvolutionDashboard: async () => {
        const { getEvolutionDashboard } = await import("../agent-evolution-dashboard");
        return getEvolutionDashboard();
      },
      triggerEvolutionCycle: async () => {
        // 走 sequential 递归：AGENT_EVOLVE_K > 1 时手动触发也连跑 K 轮；
        // 返回结构与旧单轮契约保持一致（取最后一轮），前端无感知。
        const { runEvolutionSequence } = await import("../agent-evolve");
        const summaries = await runEvolutionSequence({ manual: true });
        const last = summaries[summaries.length - 1];
        return last
          ? { phase: last.phase, usedModel: last.usedModel, conclusion: last.conclusion }
          : { phase: "error" as const, usedModel: false, conclusion: "未执行任何轮次" };
      },
      getCompetenceHistory: async ({ limit }) => {
        const { getCompetenceHistory } = await import("../agent-competence");
        return getCompetenceHistory(limit ?? 30);
      },
      pauseEvolution: async ({ reason }) => {
        const { pauseEvolution } = await import("../agent-evolution-governance");
        pauseEvolution(reason);
        return { ok: true };
      },
      resumeEvolution: async () => {
        const { resumeEvolution } = await import("../agent-evolution-governance");
        resumeEvolution();
        return { ok: true };
      },
      isEvolutionPaused: async () => {
        const { isEvolutionPaused } = await import("../agent-evolution-governance");
        return { paused: isEvolutionPaused() };
      },
      getPendingApprovals: async () => {
        const { getPendingApprovals } = await import("../agent-evolution-governance");
        return getPendingApprovals();
      },
      approveStrategy: async ({ strategyId }) => {
        const { approveStrategy } = await import("../agent-evolution-governance");
        return { ok: approveStrategy(strategyId) };
      },
      rejectStrategy: async ({ strategyId }) => {
        const { rejectStrategy } = await import("../agent-evolution-governance");
        return { ok: rejectStrategy(strategyId) };
      },
      getEvolutionAuditLog: async ({ limit }) => {
        const { getEvolutionAuditLog } = await import("../agent-evolution-governance");
        return getEvolutionAuditLog(limit ?? 50);
      },
      getEvolutionHealth: async () => {
        const { evaluateEvolutionHealth } = await import("../agent-evolution-health");
        return evaluateEvolutionHealth();
      },
      getEvolutionReport: async ({ periodHours }) => {
        const { generateEvolutionReport } = await import("../agent-evolution-health");
        return generateEvolutionReport(periodHours ?? 24);
      },
      setAgentThinkingLevel: async ({ level }) => {
        Agent.setAgentThinkingLevel(level as Agent.AgentThinkingLevel);
        return { ok: true, level: Agent.getAgentThinkingLevel() };
      },
      getAgentSandbox: async () => Sandbox.sandboxStatus(),
      browserPanelState: async () => getBrowserPanelState(),
      browserPanelCreate: async ({ url, owner }) => createBrowserPanelTab({ url, owner }),
      browserPanelBind: async ({ tabId, webviewId }) => bindBrowserPanelTab(tabId, webviewId),
      browserPanelNavigate: async ({ tabId, url }) => navigateBrowserPanelTab(tabId, url),
      browserPanelClose: async ({ tabId }) => closeBrowserPanelTab(tabId),
      browserPanelActivate: async ({ tabId }) => activateBrowserPanelTab(tabId),
      browserPanelNativeFailed: async ({ tabId, reason }) => {
        reportBrowserPanelNativeFailed(tabId, reason);
        return { ok: true };
      },
      browserPanelPopup: async ({ tabId, url, gesture }) =>
        requestBrowserPanelPopup(tabId, url, "page", gesture !== false),
      browserPanelOpenExternal: async ({ tabId }) => openBrowserPanelExternal(tabId),
      getAgentNotify: async () => ({
        command: NotifyHook.notifyCommand(),
        configured: NotifyHook.externalNotifyConfigured(),
      }),
      setAgentNotify: async ({ command }) => {
        updateSettings({ AGENT_NOTIFY_COMMAND: typeof command === "string" ? command.trim() : "" });
        return { ok: true };
      },
      getAgentHooks: async () => {
        const { hooks, errors } = Hooks.hooksStatus();
        return { raw: getSetting("AGENT_HOOKS"), hooks, errors, events: Hooks.HOOK_EVENTS };
      },
      setAgentHooks: async ({ raw }) => {
        const { errors } = Hooks.parseHookConfigs(raw);
        // 有写错的条目也照样存下来（用户正在编辑），但把错误回给界面逐条显示。
        updateSettings({ AGENT_HOOKS: typeof raw === "string" ? raw : "[]" });
        return errors.length ? { ok: false, errors } : { ok: true };
      },
      getConversationDraft: async ({ conversationId }) => {
        const draft = Drafts.getConversationDraft(conversationId);
        return { content: draft?.content ?? "", attachments: draft?.attachments ?? null };
      },
      saveConversationDraft: async ({ conversationId, content, attachments }) => {
        Drafts.saveConversationDraft(conversationId, content, attachments);
        return { ok: true };
      },
      getAgentPersonas: async () => {
        const { personas, activeId } = Personas.getAgentPersonas();
        return { personas, activeId };
      },
      setAgentPersonas: async ({ personas }) => {
        Personas.setUserPersonas(personas);
        return { ok: true };
      },
      setActivePersona: async ({ id }) => {
        Personas.setActivePersona(id);
        return { ok: true };
      },
      setAgentSandbox: async ({ mode, allowNetwork }) => {
        const patch: Record<string, string> = {};
        if (mode) {
          if (!Sandbox.isSandboxMode(mode)) return { ok: false };
          patch.AGENT_SANDBOX_MODE = mode;
        }
        if (allowNetwork !== undefined) patch.AGENT_SANDBOX_NETWORK = allowNetwork ? "1" : "0";
        if (Object.keys(patch).length) updateSettings(patch);
        return { ok: true };
      },

      // ---- 自动化 ----
      listAutomations: async () => ({ automations: Automations.listAutomations() }),
      createAutomation: async (params) => {
        const automation = Automations.createAutomation({
          name: params.name,
          instructions: params.instructions,
          workspace: path.resolve(params.workspace),
          scheduleKind: params.scheduleKind,
          schedule: params.schedule as never,
          timezone: params.timezone,
          mode: params.mode as AgentMode | undefined,
        });
        return { ok: true, automation };
      },
      updateAutomation: async ({ id, patch }) => {
        const automation = Automations.updateAutomation(id, {
          ...patch,
          workspace: patch.workspace ? path.resolve(patch.workspace) : undefined,
          schedule: patch.schedule as never,
          mode: patch.mode as AgentMode | undefined,
        });
        return automation ? { ok: true, automation } : { ok: false, error: "自动化任务不存在" };
      },
      deleteAutomation: async ({ id }) => {
        Automations.deleteAutomation(id);
        return { ok: true };
      },
      runAutomationNow: async ({ id }) => {
        return Automations.runAutomation(id, "manual");
      },
      listAutomationRuns: async (params) => {
        return { runs: Automations.listAutomationRuns(params?.automationId, params?.limit ?? 50) };
      },

      // -- Agentic Mail -------------------------------------------------
      listMailAccounts: async () => ({ accounts: MailDb.listMailAccounts() }),
      createMailAccount: async (params) => {
        try {
          const account = MailDb.createMailAccount(params);
          return { ok: true, account };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },
      updateMailAccount: async ({ id, patch }) => {
        const account = MailDb.updateMailAccount(id, patch);
        return account ? { ok: true, account } : { ok: false, error: "邮箱账号不存在" };
      },
      deleteMailAccount: async ({ id }) => {
        MailDb.deleteMailAccount(id);
        return { ok: true };
      },
      testMailConnection: async (params) => {
        return MailImap.testMailConnection({
          imapHost: params.imapHost,
          imapPort: params.imapPort,
          imapSecure: params.imapSecure,
          imapUser: params.imapUser,
          imapPass: params.imapPass,
        });
      },
      listMailMessages: async (params) => ({
        messages: MailDb.listMailMessages(params?.accountId, params?.limit ?? 100),
      }),
      getMailMessage: async ({ id }) => ({ message: MailDb.getMailMessage(id) }),
      markMailRead: async ({ id, read }) => {
        MailDb.markMailRead(id, read);
        return { ok: true };
      },
      markMailFlagged: async ({ id, flagged }) => {
        MailDb.markMailFlagged(id, flagged);
        return { ok: true };
      },
      deleteMailMessage: async ({ id }) => {
        MailDb.deleteMailMessage(id);
        return { ok: true };
      },
      countUnreadMail: async (params) => ({ count: MailDb.countUnreadMail(params?.accountId) }),
      searchMailMessages: async (params) => ({
        messages: MailDb.searchMailMessages(params.query, params.limit ?? 20),
      }),
      fetchMailNow: async (_params) => {
        try {
          const newCount = await MailPoll.tickMail();
          return { ok: true, newCount };
        } catch (e) {
          return { ok: false, newCount: 0, error: e instanceof Error ? e.message : String(e) };
        }
      },

      listWorkflows: async () => ({ workflows: Workflows.listWorkflows() }),
      getWorkflow: async ({ id }) => ({ workflow: Workflows.getWorkflow(id) }),
      createWorkflow: async (params) => {
        try {
          const id = Workflows.createWorkflow(params.name, params.graph, params.description);
          return { ok: true, workflow: Workflows.getWorkflow(id)! };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },
      updateWorkflow: async ({ id, patch }) => {
        try {
          Workflows.updateWorkflow(id, patch);
          return { ok: true, workflow: Workflows.getWorkflow(id)! };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },
      deleteWorkflow: async ({ id }) => {
        Workflows.deleteWorkflow(id);
        return { ok: true };
      },
      runWorkflowNow: async ({ id, input }) => {
        try {
          const result = await Workflows.runWorkflowById(id, input ?? {});
          return { ok: true, result };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },
      listWorkflowRuns: async ({ workflowId, limit }) => ({
        runs: Workflows.listWorkflowRuns(workflowId, limit ?? 20),
      }),

      listNotifications: async (params) => {
        return {
          notifications: Notifications.listNotifications(params?.limit ?? 50),
          unread: Notifications.unreadNotificationCount(),
        };
      },
      markNotificationsRead: async (params) => {
        Notifications.markNotificationsRead(params?.ids);
        return { ok: true, unread: Notifications.unreadNotificationCount() };
      },
      clearNotifications: async () => {
        Notifications.clearNotifications();
        return { ok: true };
      },
      getReleaseNotes: async (params) => {
        return Changelog.listReleaseNotes({ since: params?.since, limit: params?.limit });
      },
      setViewState: async (params) => {
        ViewState.setViewState(params ?? {});
        return { ok: true };
      },

      // MCP 服务器管理
      mcpListServers: async () => {
        const statuses = Mcp.mcpConnectionStatus();
        const packages = listToolPackages();
        const pkgByServer = new Map(packages.map((p) => [p.serverId, p]));
        const servers = Mcp.listMcpServers().map((s) => {
          const pkg = s.id ? pkgByServer.get(s.id) : undefined;
          return {
            ...s,
            ...(s.id && statuses[s.id] ? { status: statuses[s.id] } : {}),
            ...(pkg
              ? {
                  toolPackageId: pkg.packageId,
                  toolSource: pkg.source,
                  toolManifestHash: pkg.manifestHash,
                  exposedViaGateway: pkg.exposedViaGateway === 1,
                }
              : {}),
          };
        });
        return { servers };
      },
      mcpSaveServer: async ({ server }) => {
        const saved = Mcp.upsertMcpServer(server);
        return { ok: true, server: saved };
      },
      mcpDeleteServer: async ({ id }) => {
        // 自建工具包不是"删一行配置"：目录和自动生成的技能都要一起清，
        // 否则技能库会继续描述一个不存在的工具。统一走 deleteToolPackage。
        const pkg = toolPackageByServerId(id);
        if (pkg) {
          const result = await deleteToolPackage(pkg.packageId);
          return { ok: result.ok, error: result.reason };
        }
        // 普通 MCP server：deleteMcpServer 内部仍会兜底清理可能存在的自建元数据。
        Mcp.deleteMcpServer(id);
        return { ok: true };
      },
      mcpSetServerEnabled: async ({ id, enabled }) => {
        Mcp.setMcpServerEnabled(id, enabled);
        return { ok: true };
      },
      mcpTestServer: async ({ server }) => {
        const result = await Mcp.testMcpServer(server);
        return {
          ok: result.ok,
          tools: result.tools.map((t) => ({ name: t.name, description: t.description })),
          error: result.error,
        };
      },
      mcpSetGatewayExposure: async ({ id, exposed }) => ({ ok: setGatewayExposure(id, exposed) }),
      mcpImportToolPackage: async ({ json }) => {
        const result = importToolPackage(json);
        return result.ok ? { ok: true, id: result.id } : { ok: false, error: result.reason };
      },
      mcpUninstallToolPackage: async ({ id }) => {
        const result = await deleteToolPackage(id);
        return {
          ok: result.ok,
          removed: result.removed,
          warnings: result.warnings,
          ...(result.ok ? {} : { error: result.reason }),
        };
      },
      mcpParseJson: async ({ text }) => {
        try {
          return { ok: true, servers: Mcp.parseMcpJson(text) };
        } catch (e) {
          return { ok: false, servers: [], error: e instanceof Error ? e.message : String(e) };
        }
      },

      // MCP 生态市场
      mcpMarketList: async (params) => McpMarket.listMarketEntries(params ?? {}),
      mcpMarketDetail: async ({ id }) => McpMarket.getMarketDetail(id),
      mcpMarketInstall: async ({ id, credential, useOAuth }) =>
        McpMarket.installMarketEntry(id, credential ?? "", useOAuth === true),
      mcpMarketOAuthStart: async ({ id }) => McpMarket.beginMarketOAuth(id),
      mcpMarketOAuthStatus: async ({ id }) => ({ status: await McpMarket.marketOAuthStatus(id) }),
      mcpMarketOAuthCancel: async ({ id }) => {
        McpMarket.cancelMarketOAuthFlow(id);
        return { ok: true };
      },
      mcpMarketOAuthDisconnect: async ({ id }) => ({
        ok: await McpMarket.disconnectMarketOAuthEntry(id),
      }),
      mcpMarketRegistry: async (params) => {
        if (params && typeof params.url === "string") {
          try {
            McpMarket.setRegistryUrl(params.url);
            return { ok: true, url: McpMarket.getRegistryUrl() };
          } catch (e) {
            return {
              ok: false,
              url: McpMarket.getRegistryUrl(),
              error: e instanceof Error ? e.message : String(e),
            };
          }
        }
        return { ok: true, url: McpMarket.getRegistryUrl() };
      },

      // 记忆（所有 Agent 共享的长期记忆库）
      memoryList: async (params) => {
        // 有查询词时走排序检索（相关度/重要度/新鲜度），界面浏览不累计使用热度。
        if (params?.query?.trim()) {
          const hits = await Memory.searchMemories(params.query, {
            limit: params.limit ?? 50,
            category: params.category,
            includeArchived: params.status === "archived" || params.status === "all",
            trackUsage: false,
          });
          const filtered =
            params.status && params.status !== "all" && params.status !== "archived"
              ? hits.filter((h) => h.status === params.status)
              : hits;
          return { memories: filtered };
        }
        return { memories: Memory.listMemories(params ?? undefined) };
      },
      memorySave: async ({ memory }) => {
        const saved = Memory.saveMemory(memory);
        return { ok: true, memory: saved };
      },
      memorySetStatus: async ({ id, status }) => {
        Memory.setMemoryStatus(id, status);
        return { ok: true };
      },
      memoryPending: async () => {
        return { memories: Memory.pendingMemories() };
      },
      memoryStats: async () => {
        return { stats: Memory.memoryStats() };
      },
      memoryGraph: async (params) => {
        return {
          graph: MemoryGraphMap.buildMemoryGraph(params?.mode ?? "tag", params?.maxNodes),
        };
      },
      memoryEvents: async (params) => {
        return { events: Memory.listMemoryEvents(params?.limit ?? 30, params?.memoryId) };
      },
      memoryMaintain: async () => {
        return Memory.runMemoryMaintenance();
      },
      memoryExport: async () => {
        return Memory.exportMemories();
      },
      memoryImport: async ({ payload }) => {
        return Memory.importMemories(payload);
      },
      memoryDelete: async ({ id }) => {
        Memory.deleteMemory(id, { actor: "ui" });
        return { ok: true };
      },
      memoryRestore: async ({ id }) => {
        Memory.restoreMemory(id);
        return { ok: true };
      },
      memorySetPinned: async ({ id, pinned }) => {
        Memory.setMemoryPinned(id, pinned);
        return { ok: true };
      },
      memorySyncStatus: async () => {
        return { targets: MemorySync.memorySyncStatus() };
      },
      memorySyncApply: async ({ tools, remove }) => {
        const results = remove
          ? MemorySync.removeMemoryFromTools(tools)
          : MemorySync.syncMemoryToTools(tools);
        return { results };
      },

      // 实时语音通话
      voicecallPreflight: async () => {
        return VoiceCall.voiceCallPreflight();
      },
      getCapabilityOverview: async () => {
        return { items: await Capabilities.getCapabilityOverview() };
      },
      voicecallStart: async ({ conversationId, provider }) => {
        return VoiceCall.startVoiceCall({ conversationId, provider });
      },
      voicecallPushAudio: async ({ conversationId, wavBase64, format }) => {
        return VoiceCall.pushVoiceCallAudio({ conversationId, wavBase64, format });
      },
      voicecallEndUtterance: async ({ conversationId }) => {
        return VoiceCall.endVoiceCallUtterance({ conversationId });
      },
      voicecallInterrupt: async ({ conversationId }) => {
        return VoiceCall.interruptVoiceCall(conversationId);
      },
      voicecallStop: async ({ conversationId }) => {
        return VoiceCall.stopVoiceCall(conversationId);
      },
      voicecallGetProviderConfig: async () => {
        return { config: RealtimeVoice.getRealtimeProviderConfig() };
      },
      voicecallSaveProviderConfig: async (params) => {
        RealtimeVoice.saveRealtimeProviderConfig(params);
        return { ok: true };
      },
      voicecallDebug: async ({ line }) => {
        logEvent({ level: "debug", source: "client", event: "voicecall", message: line });
        return { ok: true };
      },
      voicecallTestRealtime: async (params) => {
        return VoiceCall.testRealtimeConnection(params ?? {});
      },

      // AI 实时同声传译
      simulPreflight: async () => {
        return SimulInterpret.simulPreflight();
      },
      simulStart: async ({ conversationId, participants }) => {
        return SimulInterpret.startSimul({ conversationId, participants });
      },
      simulPushAudio: async ({ conversationId, participantId, wavBase64, format }) => {
        return SimulInterpret.pushSimulAudio({ conversationId, participantId, wavBase64, format });
      },
      simulEndUtterance: async ({ conversationId, participantId }) => {
        return SimulInterpret.endSimulUtterance({ conversationId, participantId });
      },
      simulInterrupt: async ({ conversationId }) => {
        return SimulInterpret.interruptSimul(conversationId);
      },
      simulStop: async ({ conversationId }) => {
        return SimulInterpret.stopSimul(conversationId);
      },
      simulUpdateParticipants: async ({ conversationId, participants }) => {
        return SimulInterpret.updateSimulParticipants(conversationId, participants);
      },
      simulAudioStart: async () => {
        return SimulAudioPipeline.startSimulAudio();
      },
      simulAudioStop: async () => {
        await SimulAudioPipeline.stopSimulAudio();
        return { ok: true };
      },

      openDirectoryDialog: async () => {
        const dirs = await Utils.openFileDialog({
          canChooseFiles: false,
          canChooseDirectory: true,
          allowsMultipleSelection: false,
        });
        return { path: (dirs ?? [])[0]?.trim() ?? "" };
      },

      getAgentWorkspace: async () => {
        const configured = getSetting("AGENT_WORKSPACE").trim();
        return { workspace: Agent.getAgentWorkspace(), isDefault: !configured };
      },

      stageChatImages: async ({ conversationId, paths }) => {
        const dir = chatImageDir(conversationId);
        mkdirSync(dir, { recursive: true });
        const images: { ref: string; url: string }[] = [];
        for (const p of paths) {
          if (!existsSync(p)) continue;
          const ext = path.extname(p).toLowerCase();
          if (!/^\.(png|jpe?g|webp|gif|bmp)$/.test(ext)) continue;
          const name = `${crypto.randomUUID()}${ext}`;
          const dest = path.join(dir, name);
          await Bun.write(dest, Bun.file(p));
          const ref = `chat/${conversationId}/${name}`;
          images.push({ ref, url: chatImageUrl(ref) });
        }
        return { images };
      },

      stageChatImageFromData: async ({ conversationId, items }) => {
        const dir = chatImageDir(conversationId);
        mkdirSync(dir, { recursive: true });
        const images: { ref: string; url: string }[] = [];
        for (const item of items) {
          const ext = item.ext.toLowerCase();
          if (!/^\.(png|jpe?g|webp|gif|bmp)$/.test(ext)) continue;
          const name = `${crypto.randomUUID()}${ext}`;
          const dest = path.join(dir, name);
          await Bun.write(dest, Buffer.from(item.dataBase64, "base64"));
          const ref = `chat/${conversationId}/${name}`;
          images.push({ ref, url: chatImageUrl(ref) });
        }
        return { images };
      },

      discardChatImage: async ({ ref }) => {
        const base = getImagesBaseDir();
        // ref 也可能带前导 "/" 过来（与另存为 / 保存音频同一套写法）：先剥掉再解析，
        // 否则合法引用会被当成越界，被丢弃的附件就一直留在磁盘上。
        const rel = ref.trim().replace(/^\/+/, "");
        const resolved = path.resolve(base, rel);
        if (
          !rel ||
          !resolved.startsWith(base + path.sep) ||
          !resolved.includes(`${path.sep}chat${path.sep}`)
        ) {
          return { ok: false };
        }
        rmSync(resolved, { force: true });
        return { ok: true };
      },

      stageChatFiles: async ({ paths }) => {
        const files: { name: string; content: string }[] = [];
        for (const p of paths) {
          if (!existsSync(p)) continue;
          try {
            const file = Bun.file(p);
            if (file.size > CHAT_FILE_MAX_BYTES) continue;
            if (CHAT_TEXT_FILE_RE.test(p)) {
              const content = await file.text();
              files.push({ name: path.basename(p), content });
              continue;
            }
            // 文档类附件（pdf/docx/xlsx/pptx）：复用翻译页的文本层抽取，
            // 抽不出可读文本（旧二进制格式 / 扫描件）就跳过，不让乱码进上下文。
            const DOC_RE = /\.(pdf|docx|xlsx|pptx)$/i;
            if (DOC_RE.test(p)) {
              const bytes = Buffer.from(await file.arrayBuffer());
              const extracted = await TranslateDoc.extractDocumentTextForTranslation(
                bytes.toString("base64"),
                path.basename(p),
              );
              if ("text" in extracted && extracted.text.trim()) {
                files.push({
                  name: path.basename(p),
                  content: `[文档 ${path.basename(p)} 文本层]\n${extracted.text}`,
                });
              }
            }
          } catch {
            // skip unreadable files
          }
        }
        return { files };
      },

      // 模型市场
      searchMarketModels: async ({ query, page, source, format }) => {
        const p = page ?? 1;
        return source === "huggingface"
          ? await HuggingFace.searchModels(query, p, 20, format)
          : await ModelScope.searchModels(query, p, 20, format);
      },

      listModelFiles: async ({ repo, source }) => {
        const files =
          source === "huggingface"
            ? await HuggingFace.listRepoFiles(repo)
            : await ModelScope.listRepoFiles(repo);
        return { files };
      },

      listDownloads: async () => {
        return { tasks: downloadManager.list() };
      },

      getEngineDownloads: async () => EngineProgress.getEngineDownloads(),

      startModelDownload: async ({ repo, fileName, category, source, size, explicit }) => {
        // 入口层先挡：repo/fileName 来自 webview，不能只依赖下游 destPath 的校验。
        if (!ModelScope.isValidRepoId(repo) || !ModelScope.modelDestPath(repo, fileName)) {
          return {
            task: downloadManager.rejectStart(
              repo,
              fileName,
              category,
              source,
              "非法的仓库或文件名",
            ),
          };
        }
        const task = downloadManager.start(repo, fileName, category, source, { size, explicit });
        // 伴随文件：用户显式下载主量化档时自动入队（批量下载，不插队）。
        // 已下载/已排队的会被 downloadManager 去重；下载陪伴文件本身时跳过，避免回环。
        //  - mmproj：同仓库、同目录（运行时 resolveMmprojFor 自动配对 --mmproj）。
        //  - draft（DSpark 草稿）：跨仓库，文件名里的 {quant} 随主模型量化档替换，
        //    且必须落到主模型所在目录（destDir 覆盖）才能被运行时 -md 引用。
        if (explicit) {
          const quant = parseQuantFromGgufName(fileName);
          const mainDir = path.join(ModelScope.getModelsBaseDir(), ModelScope.safeRepoId(repo));
          for (const c of getCompanionsForRepo(repo)) {
            const cf = quant ? c.file.replace("{quant}", quant) : c.file;
            if (cf === fileName) continue;
            const destDir = c.repo !== repo ? mainDir : undefined;
            downloadManager.start(c.repo, cf, category, source, {
              size: null,
              explicit: false,
              destDir,
            });
          }
        }
        return { task };
      },

      pauseModelDownload: async ({ id }) => {
        return { ok: downloadManager.pause(id) };
      },

      resumeModelDownload: async ({ id }) => {
        return { ok: downloadManager.resume(id) };
      },

      cancelModelDownload: async ({ id }) => {
        return { ok: downloadManager.cancel(id) };
      },

      removeDownload: async ({ id }) => {
        return { ok: downloadManager.remove(id) };
      },

      listInstalledModels: async () => {
        return { models: ModelStore.listInstalledModels() };
      },

      toggleFavoriteModel: async ({ path }) => {
        ModelStore.toggleFavorite(path);
        return { ok: true };
      },

      setActiveModel: async ({ path }) => {
        return ModelStore.setActiveModel(path);
      },

      scanModelDir: async ({ dir }) => {
        return ModelScan.previewModelDir(dir);
      },

      addModelDir: async ({ dir }) => {
        return ModelScan.addModelDir(dir);
      },

      removeModelDir: async ({ dir }) => {
        return ModelScan.removeModelDir(dir);
      },

      deleteLocalModel: async ({ path }) => {
        return ModelStore.deleteLocalModel(path);
      },

      importModelFile: async ({ sourcePath }) => {
        return ModelStore.importModelFile(sourcePath);
      },

      getModelDirs: async () => {
        const primary = ModelStore.getModelsBaseDirForRuntime();
        const hfCache = ModelScan.getHfHubCacheDir();
        const lmStudio = ModelScan.getLmStudioDir();
        const extra = ModelScan.getExtraModelDirs();
        return {
          dirs: [primary, ...extra, lmStudio],
          entries: [
            {
              path: primary,
              kind: "primary" as const,
              ...ModelScan.describeModelDir(primary, "managed"),
            },
            ...extra.map((d) => ({
              path: d,
              kind: "extra" as const,
              ...ModelScan.describeModelDir(d, "external"),
            })),
            {
              path: lmStudio,
              kind: "lm-studio" as const,
              ...ModelScan.describeModelDir(lmStudio, "lm-studio"),
            },
            { path: hfCache, kind: "hf-cache" as const, ...ModelScan.describeHfCache() },
          ],
        };
      },

      getAboutInfo: async () => {
        const sessionStartedAt = (await getServerStats()).sessionStartedAt;
        // dev 通道不跑自动更新，updateState.currentVersion 会停在占位 "0.0.0"；
        // 以 bundle 的 version.json 为准，读不到才回落到运行时状态。
        const version = getBundleVersion() ?? updateState.currentVersion;
        const channel = getSetting("UPDATE_CHANNEL") || "stable";
        return {
          version,
          channel,
          sessionStartedAt,
          basePath: ModelStore.getModelsBaseDirForRuntime(),
          dataDir: getUserDataDir(),
          buildDate: getBundleBuildDateMs(),
        };
      },

      // Casdoor 统一登录
      authGetStatus: async () => {
        return Auth.getAuthStatus();
      },
      authLoginStart: async () => {
        return Auth.startLogin();
      },
      authLogout: async () => {
        await Auth.logout();
        return { ok: true };
      },

      startBenchmark: async (params) => {
        return startBenchmark(params);
      },
      getBenchmarkRun: async ({ runId }) => {
        return { run: getBenchmarkRun(runId) };
      },
      cancelBenchmark: async ({ runId }) => {
        return cancelBenchmark(runId);
      },
      listBenchmarkRecords: async () => {
        return { records: listBenchmarkRecords() };
      },
      deleteBenchmarkRecord: async ({ id }) => {
        return deleteBenchmarkRecord(id);
      },
      clearBenchmarkRecords: async () => {
        return clearBenchmarkRecords();
      },
      getAgentOutcomeStats: async ({ days }) => {
        return getAgentOutcomeStats(days ?? 30);
      },
      getEvalSuites: async () => {
        return { suites: listEvalSuites() };
      },

      // Voice
      listVoiceRecords: async (params) => {
        return { records: Voice.listVoiceRecords(params?.kind) };
      },

      deleteVoiceRecord: async ({ id }) => {
        Voice.deleteVoiceRecord(id);
        return { ok: true };
      },

      stageAudio: async ({ paths }) => {
        return { files: await Voice.stageAudio(paths) };
      },

      runTTS: async (params) => {
        try {
          return { record: await Voice.runTTS(params) };
        } catch (e) {
          logEvent({
            level: "error",
            source: "tts",
            event: "tts.run.failed",
            message: e instanceof Error ? e.message : String(e),
            detail: { entry: "runTTS", params: { text: params?.text?.slice(0, 200) }, error: e },
          });
          throw e;
        }
      },

      runASR: async (params) => {
        try {
          return { record: await Voice.runASR(params) };
        } catch (e) {
          logEvent({
            level: "error",
            source: "asr",
            event: "asr.run.failed",
            message: e instanceof Error ? e.message : String(e),
            detail: { entry: "runASR", error: e },
          });
          throw e;
        }
      },

      listVoiceClones: async () => {
        return { clones: Voice.listVoiceClones() };
      },

      createVoiceClone: async (params) => {
        return { clone: await Voice.createVoiceClone(params) };
      },

      deleteVoiceClone: async ({ id }) => {
        Voice.deleteVoiceClone(id);
        return { ok: true };
      },

      listTTSModels: async () => {
        return { models: TTSModels.listTTSModels() };
      },

      downloadTTSModel: async ({ id }) => {
        return await TTSModels.downloadTTSModel(id, (event) => {
          ttsModelDownloadSink?.(event);
        });
      },

      cancelTTSModelDownload: ({ id }) => {
        return { ok: TTSModels.cancelTTSModelDownload(id) };
      },

      enableTTSModel: async ({ id, enabled }) => {
        TTSModels.enableTTSModel(id, enabled);
        return { ok: true };
      },

      listEdgeVoices: async () => {
        return { voices: TTSModels.listEdgeTTSVoices() };
      },

      listTTSHttpVoices: async () => {
        return { voices: TTSModels.listTTSVoicesForHttp() };
      },

      runTTSEdge: async (params) => {
        return { record: await Voice.runTTSEdge(params) };
      },

      getTTSProviderConfig: async () => {
        return { config: Voice.getTTSProviderConfig() };
      },

      saveTTSProviderConfig: async ({ providerId, model }) => {
        Voice.saveTTSProviderConfig({ providerId, model });
        return { ok: true };
      },

      listProviderModels: async (params) => {
        try {
          const cfg = Voice.getTTSProviderConfig();
          const models = await Voice.listProviderModels(
            params?.base ?? cfg.base,
            params?.apiKey ?? cfg.apiKey,
          );
          // 服务商返回的是一整份模型清单（对话/语音/嵌入…），按调用场景要的分类挑，
          // 挑不出来时回退全量并标记 relaxed，由界面提示"没能识别出该类模型"。
          const kind = params?.kind;
          if (!kind) return { models };
          const picked = filterModelIds(models, [kind], { relax: true });
          return { models: picked.ids, relaxed: picked.relaxed };
        } catch (e) {
          return { models: [], error: e instanceof Error ? e.message : String(e) };
        }
      },

      // Local ASR
      listAsrModels: async () => {
        return { models: Asr.listAsrModels() };
      },

      getAsrStatus: async () => {
        return Asr.getAsrStatus();
      },

      downloadWhisperEngine: async () => {
        try {
          return await WhisperEngine.downloadWhisperEngine();
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      startAsr: async (params) => {
        try {
          return await Asr.startAsr(params?.model);
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      stopAsr: async () => {
        try {
          await Asr.stopAsr();
          return { ok: true };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      transcribeAudio: async (params) => {
        try {
          return await Asr.transcribeAudio(params);
        } catch (e) {
          const message = e instanceof Error ? e.message : String(e);
          logEvent({
            level: "error",
            source: "asr",
            event: "asr.transcribe.failed",
            message,
            detail: { audioRef: params?.audioRef, model: params?.model, error: e },
          });
          return {
            text: "",
            engine: "error",
            segments: [],
            hasSpeakers: false,
            error: message,
          };
        }
      },

      getASRProviderConfig: async () => {
        return { config: Asr.getASRProviderConfig() };
      },

      saveASRProviderConfig: async ({ providerId, model }) => {
        Asr.saveASRProviderConfig({ providerId, model });
        return { ok: true };
      },

      // Local ASR (audio.cpp)
      listAsrAudioCppModels: async () => {
        try {
          return { models: AsrAudioCpp.listAsrAudioCppModels() };
        } catch (e) {
          return { models: [], error: e instanceof Error ? e.message : String(e) };
        }
      },

      getAsrAudioCppStatus: async () => {
        try {
          return await AsrAudioCpp.getAsrAudioCppStatus();
        } catch {
          return {
            engineInstalled: false,
            binaryPath: null,
            active: false,
            activeModelId: null,
            activeModelPath: null,
          };
        }
      },

      startAsrAudioCpp: async ({ modelId }) => {
        // 两个本地引擎互斥：切到 audio.cpp 前先停掉 whisper-server。
        try {
          await Asr.stopAsr();
          return await AsrAudioCpp.startAsrAudioCpp(modelId);
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      stopAsrAudioCpp: async () => {
        try {
          await AsrAudioCpp.stopAsrAudioCpp();
          return { ok: true };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      deleteAsrAudioCppModel: async ({ modelId }) => {
        try {
          return AsrAudioCpp.deleteAsrAudioCppModel(modelId);
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      // Local TTS (audio.cpp)
      listTtsLocalModels: async () => {
        return { models: TTSLocal.listTtsLocalModels() };
      },

      getTtsLocalStatus: async () => {
        return TTSLocal.getTtsLocalStatus();
      },

      downloadTtsLocalEngine: async () => {
        return TTSLocal.downloadTtsLocalEngine();
      },

      startTtsLocal: async (params) => {
        if (!params?.modelId) return { ok: false, error: "缺少模型参数" };
        return TTSLocal.startTtsLocal(params.modelId);
      },

      stopTtsLocal: async () => {
        await TTSLocal.stopTtsLocal();
        return { ok: true };
      },

      deleteTtsLocalModel: async ({ modelId }) => {
        return TTSLocal.deleteTtsLocalModel(modelId);
      },

      runTTSLocal: async (params) => {
        try {
          return { record: await TTSLocal.runTTSLocal(params) };
        } catch (e) {
          logEvent({
            level: "error",
            source: "tts",
            event: "tts.local.failed",
            message: e instanceof Error ? e.message : String(e),
            detail: {
              entry: "runTTSLocal",
              params: { text: params?.text?.slice(0, 200), model: params?.model },
              error: e,
            },
          });
          throw e;
        }
      },

      // OCR
      listOcrModels: async () => {
        try {
          return { models: Ocr.listOcrModels() };
        } catch (e) {
          return { models: [], error: e instanceof Error ? e.message : String(e) };
        }
      },

      getOcrStatus: async () => {
        try {
          return await Ocr.getOcrStatus();
        } catch {
          return {
            tesseractInstalled: false,
            tesseractPath: null,
            tesseractVersion: "",
            engine: "",
            activeModelId: null,
            activeModelPath: null,
            serverStatus: ServerManager.getStatus(),
          };
        }
      },

      downloadOcrModel: async ({ modelId }) => {
        try {
          return await Ocr.downloadOcrModel(modelId);
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      startOcr: async ({ modelId }) => {
        try {
          return await Ocr.startOcr(modelId);
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      stopOcr: async () => {
        try {
          await Ocr.stopOcr();
          // 切回其他引擎时顺手停掉常驻的 PaddleOCR worker，释放内存。
          await PpOcr.stopPpOcr();
          return { ok: true };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      installTesseractEngine: async () => {
        try {
          return await Ocr.installTesseractEngine();
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      deleteOcrModel: async ({ modelId }) => {
        return Ocr.deleteOcrModel(modelId);
      },

      stageOcrImage: async ({ paths }) => {
        return { files: await Ocr.stageOcrImage(paths) };
      },

      runOcr: async (params) => {
        try {
          return { result: await Ocr.runOcr(params) };
        } catch (e) {
          const message = e instanceof Error ? e.message : String(e);
          logEvent({
            level: "error",
            source: "ocr",
            event: "ocr.run.failed",
            message,
            detail: { engine: "tesseract", imageRef: params?.imageRef, psm: params?.psm, error: e },
          });
          return { error: message };
        }
      },

      runOcrVlm: async (params) => {
        try {
          return { result: await Ocr.runOcrVlm(params) };
        } catch (e) {
          const message = e instanceof Error ? e.message : String(e);
          logEvent({
            level: "error",
            source: "ocr",
            event: "ocr.vlm.failed",
            message,
            detail: { engine: "vlm", imageRef: params?.imageRef, error: e },
          });
          return { error: message };
        }
      },

      getOcrProviderConfig: async () => {
        return { config: Ocr.getOcrProviderConfig() };
      },

      saveOcrProviderConfig: async ({ providerId, model }) => {
        Ocr.saveOcrProviderConfig({ providerId, model });
        return { ok: true };
      },

      listOcrProviderModels: async (params) => {
        try {
          const cfg = Ocr.getOcrProviderConfig();
          const models = await Ocr.listOcrProviderModels(
            params?.base ?? cfg.base,
            params?.apiKey ?? cfg.apiKey,
          );
          // OCR 走的是 VLM（对话分类的视觉模型），服务商清单里的嵌入 / 语音 / 生图
          // 模型剔掉；认不出来的保留，避免把可用的 VLM 藏掉。
          const picked = filterModelIds(models, MODEL_CATEGORY_SETS.chat, {
            keepOther: true,
            relax: true,
          });
          return { models: picked.ids, relaxed: picked.relaxed };
        } catch (e) {
          return { models: [], error: e instanceof Error ? e.message : String(e) };
        }
      },

      getPpOcrStatus: async () => {
        try {
          return await PpOcr.getPpOcrStatus();
        } catch {
          return {
            pythonFound: false,
            pythonPath: null,
            engineInstalled: false,
            version: "",
            engineDir: null,
            workerRunning: false,
            phase: "idle",
            phaseMessage: "",
            modelSize: "medium",
            installInterrupted: false,
            models: (["medium"] as const).map((size) => ({
              size,
              models: {
                det: { ready: false, partialBytes: 0, totalBytes: 0 },
                rec: { ready: false, partialBytes: 0, totalBytes: 0 },
              },
            })),
          };
        }
      },

      downloadPpOcrEngine: async () => {
        try {
          return await PpOcr.downloadPpOcrEngine();
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      startPpOcr: async ({ modelSize }) => {
        try {
          return await PpOcr.startPpOcr(modelSize);
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      stopPpOcr: async () => {
        try {
          await PpOcr.stopPpOcr();
          return { ok: true };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      downloadPpOcrModels: async ({ modelSize }) => {
        try {
          return await PpOcr.downloadPpOcrModels(modelSize);
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      cancelPpOcrModelDownload: async ({ modelSize }) => {
        try {
          return PpOcr.cancelPpOcrModelDownload(modelSize);
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      deletePpOcrPartialModels: async ({ modelSize }) => {
        try {
          return PpOcr.deletePpOcrPartialModels(modelSize);
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      cleanupPpOcrEngine: async () => {
        try {
          return await PpOcr.cleanupPpOcrEngine();
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      deletePpOcrModels: async ({ modelSize }) => {
        try {
          return await PpOcr.deletePpOcrModels(modelSize);
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      runPpOcr: async (params) => {
        try {
          return { result: await PpOcr.runPpOcr(params) };
        } catch (e) {
          const message = e instanceof Error ? e.message : String(e);
          logEvent({
            level: "error",
            source: "ocr",
            event: "ocr.ppocr.failed",
            message,
            detail: {
              engine: "paddleocr",
              imageRef: params?.imageRef,
              modelSize: params?.modelSize,
              error: e,
            },
          });
          return { error: message };
        }
      },

      // JEV 校准评估引擎
      getJevStatus: async () => {
        try {
          return await Jev.getJevStatus();
        } catch {
          return {
            engineInstalled: false,
            engineVersion: null,
            pythonFound: false,
            pythonPath: null,
            modelRepo: Jev.getJevModelRepo(),
            modelReady: false,
            workerRunning: false,
          };
        }
      },

      installJevEngine: async () => {
        try {
          return await Jev.installJevEngine();
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      downloadJevModel: async () => {
        try {
          return await Jev.ensureJevModel();
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      startJev: async () => {
        try {
          return await Jev.startJevWorker();
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      stopJev: async () => {
        try {
          return await Jev.stopJevWorker();
        } catch {
          return { ok: false };
        }
      },

      cleanupJevEngine: async () => {
        try {
          return await Jev.cleanupJevEngine();
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      jevSelfTest: async () => {
        try {
          const r = await evaluateChoices({
            prompt:
              "You are verifying a math answer. Question: what is 7 + 5? Choose the correct response.",
            candidates: [
              { id: "good", text: "7 + 5 = 12." },
              { id: "bad", text: "7 + 5 = 13, because I added one extra." },
            ],
          });
          if (!r.ok) return { ok: false, error: r.error, code: r.code };
          const good = r.evaluation.probs.good ?? 0;
          const bad = r.evaluation.probs.bad ?? 0;
          if (good <= bad) {
            return {
              ok: false,
              code: "jev_misordered",
              error: `自检失败：RM 给错误答案更高概率（good=${good.toFixed(3)}, bad=${bad.toFixed(3)}）`,
              probs: { good, bad },
              seconds: r.evaluation.seconds,
            };
          }
          return { ok: true, probs: { good, bad }, seconds: r.evaluation.seconds };
        } catch (e) {
          return {
            ok: false,
            error: e instanceof Error ? e.message : String(e),
            code: "jev_error",
          };
        }
      },

      // 工具路由器（小模型 choice 路由）
      getRouterStatus: async () => {
        try {
          const modelPath = Router.routerModelPath();
          const server = Router.getRouterServerStatus();
          return {
            mode: Router.routerMode(),
            modelPath,
            modelExists: !!modelPath && existsSync(modelPath),
            serverRunning: server.running,
            serverStarting: server.starting,
            serverPort: server.port,
            adopted: server.adopted,
          };
        } catch {
          return {
            mode: "off" as const,
            modelPath: "",
            modelExists: false,
            serverRunning: false,
            serverStarting: false,
            serverPort: null,
            adopted: false,
          };
        }
      },

      routerSelfTest: async () => {
        try {
          const r = await Router.classifyToolChoice({
            task: "I was charged twice for my subscription this month.",
            mode: "agent",
            tools: [
              { name: "read_file", description: "Read a text file from disk." },
              { name: "grep", description: "Search file contents with a regular expression." },
              { name: "bash", description: "Run a shell command in the workspace." },
              { name: "web_search", description: "Search the web for information." },
            ],
          });
          if (!r.ok) return { ok: false, error: r.error, code: r.code };
          return {
            ok: true,
            topTool: r.topTool,
            probs: r.probs,
            confidence: r.confidence,
            seconds: r.seconds,
          };
        } catch (e) {
          return {
            ok: false,
            error: e instanceof Error ? e.message : String(e),
            code: "router_error",
          };
        }
      },

      stopRouterServer: async () => {
        try {
          return await Router.stopRouterServer("rpc");
        } catch {
          return { ok: false };
        }
      },

      // 难度感知模型路由
      getDifficultyRouter: async () => {
        return DifficultyRouter.getDifficultyRouterState();
      },

      difficultySelfTest: async ({ task }) => {
        try {
          const r = await DifficultyRouter.classifyDifficulty(task);
          if (!r.ok) return { ok: false, error: r.error, code: r.code };
          return {
            ok: true,
            level: r.level,
            probs: r.probs,
            confidence: r.confidence,
            seconds: r.seconds,
          };
        } catch (e) {
          return {
            ok: false,
            error: e instanceof Error ? e.message : String(e),
            code: "difficulty_error",
          };
        }
      },

      // 元工具编译器
      listCompositeTools: async () => {
        const tools = ToolCompiler.listCompositeTools();
        return {
          tools: tools.map((t) => ({
            id: t.id,
            name: t.name,
            description: t.description,
            steps: t.steps,
            intent: t.intent,
            support: t.support,
            confidence: t.confidence,
            adopted: t.adopted === 1,
            createdAt: t.createdAt,
          })),
        };
      },

      adoptCompositeTool: async ({ id }) => {
        return ToolCompiler.adoptCompositeTool(id);
      },

      rejectCompositeTool: async ({ id }) => {
        return ToolCompiler.rejectCompositeTool(id);
      },

      runToolCompilation: async () => {
        return ToolCompiler.runToolCompilation();
      },

      // 外部事件触发源
      listTriggers: async () => {
        const triggers = Triggers.listTriggers();
        return {
          triggers: triggers.map((t) => ({
            id: t.id,
            name: t.name,
            type: t.type,
            config: t.config,
            automationId: t.automationId,
            instructions: t.instructions,
            workspace: t.workspace,
            enabled: t.enabled,
            lastFiredAt: t.lastFiredAt,
            fireCount: t.fireCount,
            createdAt: t.createdAt,
          })),
        };
      },

      createTrigger: async (params) => {
        return Triggers.createTrigger({
          name: params.name,
          type: params.type as Triggers.TriggerType,
          config: params.config as
            | Triggers.WebhookConfig
            | Triggers.FileWatchConfig
            | Triggers.MailIdleConfig,
          automationId: params.automationId,
          instructions: params.instructions,
          workspace: params.workspace,
          enabled: params.enabled,
        });
      },

      updateTrigger: async ({ id, ...rest }) => {
        const input: Parameters<typeof Triggers.updateTrigger>[1] = {};
        if (rest.name !== undefined) input.name = rest.name;
        if (rest.config !== undefined)
          input.config = rest.config as
            | Triggers.WebhookConfig
            | Triggers.FileWatchConfig
            | Triggers.MailIdleConfig;
        if (rest.automationId !== undefined) input.automationId = rest.automationId;
        if (rest.instructions !== undefined) input.instructions = rest.instructions;
        if (rest.workspace !== undefined) input.workspace = rest.workspace;
        if (rest.enabled !== undefined) input.enabled = rest.enabled;
        return Triggers.updateTrigger(id, input);
      },

      deleteTrigger: async ({ id }) => {
        return Triggers.deleteTrigger(id);
      },

      fireTrigger: async ({ id, body }) => {
        return Triggers.fireTrigger(id, body ?? "");
      },

      getWebhookPort: async () => {
        return { port: Triggers.getWebhookPort(), running: Triggers.getWebhookPort() > 0 };
      },

      // ProAct 闲置预计算
      getProActStatus: async () => {
        return {
          mode: ProAct.proactMode(),
          running: ProAct.isProActRunning(),
          intervalMs: ProAct.proactIntervalMs(),
          warmupCount: ProAct.proactWarmupCount(),
        };
      },

      runProActCycle: async () => {
        return ProAct.runProActCycle();
      },

      // 外置策略引擎
      getPolicyEngineState: async () => {
        return PolicyEngine.getPolicyEngineState();
      },

      savePolicyRules: async ({ rules }) => {
        return PolicyEngine.savePolicyRules(rules as PolicyEngine.PolicyRule[]);
      },

      evaluatePolicy: async ({ tool, params }) => {
        try {
          const decision = PolicyEngine.evaluatePolicy({ tool, params });
          return { action: decision.action, ruleId: decision.ruleId, message: decision.message };
        } catch (e) {
          return {
            action: "allow",
            ruleId: null,
            message: `评估异常，fail-open：${e instanceof Error ? e.message : String(e)}`,
          };
        }
      },

      getDistillState: async () => {
        return Distill.getDistillState();
      },

      triggerDistillRun: async () => {
        return Distill.triggerDistillRun();
      },

      listDistillRuns: async ({ limit }) => {
        return { runs: Distill.listDistillRuns(limit) };
      },

      getDistillRun: async ({ id }) => {
        return { run: Distill.getDistillRun(id) };
      },

      cancelDistillRun: async ({ id }) => {
        return Distill.cancelDistillRun(id);
      },

      getMemoryGraphStats: async () => {
        return MemoryGraph.getMemoryGraphStats();
      },

      listMemoryTriples: async ({ limit, offset }) => {
        return { triples: MemoryGraph.listMemoryTriples(limit, offset) };
      },

      listTriplesForMemory: async ({ memoryId }) => {
        return { triples: MemoryGraph.listTriplesForMemory(memoryId) };
      },

      findRelatedMemories: async ({ memoryId, maxHops, limit }) => {
        return { related: MemoryGraph.findRelatedMemories(memoryId, maxHops, limit) };
      },

      getEntityNeighbors: async ({ entity }) => {
        return { neighbors: MemoryGraph.getEntityNeighbors(entity) };
      },

      // AI 生图
      stageEditImage: async ({ paths }) => {
        const files = await ImageGen.stageEditImage(paths);
        return { files };
      },

      generateImage: async (params) => {
        return ImageGen.generateImage(params);
      },

      listImageRecords: async (params) => {
        try {
          return { records: ImageGen.listImageRecords(params?.limit) };
        } catch {
          return { records: [] };
        }
      },

      deleteImageRecord: async ({ id }) => {
        return ImageGen.deleteImageRecord(id);
      },

      getImageGenConfig: async () => {
        return { config: ImageGen.getImageGenConfig() };
      },

      saveImageGenConfig: async (config) => {
        ImageGen.saveImageGenConfig(config);
        return { ok: true };
      },

      listImageGenModels: async (params) => {
        try {
          const cfg = ImageGen.getImageGenConfig();
          const backend = params?.backend ?? cfg.backend;
          const models =
            backend === "comfyui"
              ? await ImageGen.listComfyCheckpoints(params?.base ?? cfg.comfyBase)
              : backend === "mlx"
                ? MlxGen.MLX_MODELS.map((m) => m.id)
                : backend === "diffusers"
                  ? DiffusersGen.DIFFUSERS_MODELS.map((m) => m.id)
                  : await ImageGen.listImageApiModels(
                      params?.base ?? cfg.apiBase,
                      params?.apiKey ?? cfg.apiKey,
                    );
          // 生图后端（尤其 OpenAI 兼容的聚合服务）会把对话 / 语音模型也列出来，
          // 只留生图模型；一个都认不出时保留全量并标记 relaxed。
          const picked = filterModelIds(models, MODEL_CATEGORY_SETS.image, { relax: true });
          return { models: picked.ids, relaxed: picked.relaxed };
        } catch (e) {
          return { models: [], error: e instanceof Error ? e.message : String(e) };
        }
      },

      // Agent 生图弹窗（media-setup）：用户点确认 / 取消后回传，弹窗里也可扫描候选模型
      resolveMediaSetup: async (params) => {
        return { ok: MediaSetup.resolveMediaSetup(params.id, params) };
      },

      scanMediaSetupCandidates: async (params) => {
        return MediaSetup.scanSetupCandidates(params ?? {});
      },

      // AI 视频生成
      submitVideoGeneration: async (params) => {
        return VideoGen.submitVideoGeneration(params);
      },

      pollVideoRecords: async ({ ids }) => {
        try {
          return { records: await VideoGen.pollVideoRecords(ids) };
        } catch {
          return { records: [] };
        }
      },

      listVideoRecords: async (params) => {
        try {
          return { records: VideoGen.listVideoRecords(params?.limit) };
        } catch {
          return { records: [] };
        }
      },

      deleteVideoRecord: async ({ id }) => {
        return VideoGen.deleteVideoRecord(id);
      },

      getVideoGenConfig: async () => {
        return { config: VideoGen.getVideoGenConfig() };
      },

      saveVideoGenConfig: async (config) => {
        VideoGen.saveVideoGenConfig(config);
        return { ok: true };
      },

      listVideoGenModels: async (params) => {
        try {
          const cfg = VideoGen.getVideoGenConfig();
          const backend = params?.backend ?? cfg.backend;
          if (backend === "comfyui") {
            const lists = await VideoGen.listComfyVideoModels(params?.base ?? cfg.comfyBase);
            return {
              models: lists.models,
              checkpoints: lists.checkpoints,
              clips: lists.clips,
              vaes: lists.vaes,
            };
          }
          // 云端：模型清单来自选中的服务商（生图 / 视频分类在设置页里维护）。
          const provider = CloudProviders.getCloudProviderInfo(
            params?.providerId ?? cfg.providerId,
          );
          const models =
            provider?.models.filter((m) => modelTypesOf(m).includes("video")).map((m) => m.id) ??
            [];
          return { models, checkpoints: [], clips: [], vaes: [] };
        } catch (e) {
          return {
            models: [],
            checkpoints: [],
            clips: [],
            vaes: [],
            error: e instanceof Error ? e.message : String(e),
          };
        }
      },

      // Pixelle-Video 本地引擎
      getPixelleStatus: async () => {
        try {
          return await Pixelle.getPixelleStatus();
        } catch {
          return {
            pythonFound: false,
            pythonPath: null,
            engineInstalled: false,
            version: "",
            engineDir: null,
            workerRunning: false,
            phase: "idle" as PixellePhase,
            phaseMessage: "",
            ffmpegFound: false,
            ffmpegPath: null,
          };
        }
      },

      installPixelleEngine: async () => {
        return Pixelle.installPixelleEngine();
      },

      cleanupPixelleEngine: async () => {
        return Pixelle.cleanupPixelleEngine();
      },

      stopPixelleWorker: async () => {
        return Pixelle.stopPixelleWorker();
      },

      // MLX 本地生图引擎（mflux）
      getMlxGenStatus: async () => {
        try {
          return await MlxGen.getMlxGenStatus();
        } catch {
          return {
            supported: process.platform === "darwin" && process.arch === "arm64",
            pythonFound: false,
            pythonPath: null,
            engineInstalled: false,
            version: null,
            binDir: null,
          };
        }
      },

      downloadMlxGenEngine: async () => {
        return MlxGen.downloadMlxEngine();
      },

      listMlxGenModels: async () => {
        return { models: MlxGen.MLX_MODELS };
      },

      downloadMlxModel: async ({ modelId }) => {
        MlxGen.invalidateDownloadedMlxCache();
        return MlxGen.downloadMlxModel(modelId);
      },

      getDownloadedMlxModels: async () => {
        return { downloaded: await MlxGen.getDownloadedMlxModels() };
      },

      getMlxModelDownloadStates: async () => {
        return { states: await MlxGen.getMlxModelDownloadStates() };
      },

      startMlxModel: async ({ modelId, quantize }) => {
        return MlxGen.startMlxModel(modelId, quantize);
      },

      stopMlxModel: async () => {
        return MlxGen.stopMlxModel();
      },

      getMlxActiveModel: async () => {
        return { active: MlxGen.getMlxActiveModel() };
      },

      // -----------------------------------------------------------------
      // Diffusers 本地生图引擎（跨平台）
      // -----------------------------------------------------------------
      getDiffusersGenStatus: async () => {
        try {
          return await DiffusersGen.getDiffusersGenStatus();
        } catch {
          return {
            supported: true,
            pythonFound: false,
            pythonPath: null,
            engineInstalled: false,
            version: null,
            device: "cpu" as const,
            binDir: null,
          };
        }
      },

      downloadDiffusersEngine: async () => {
        return DiffusersGen.downloadDiffusersEngine();
      },

      listDiffusersGenModels: async () => {
        return { models: DiffusersGen.DIFFUSERS_MODELS };
      },

      downloadDiffusersModel: async ({ modelId }) => {
        return DiffusersGen.downloadDiffusersModel(modelId);
      },

      getDownloadedDiffusersModels: async () => {
        return { downloaded: DiffusersGen.getDownloadedDiffusersModels() };
      },

      startDiffusersModel: async ({ modelId }) => {
        return DiffusersGen.startDiffusersModel(modelId);
      },

      stopDiffusersModel: async () => {
        return DiffusersGen.stopDiffusersModel();
      },

      getDiffusersActiveModel: async () => {
        return { active: DiffusersGen.getDiffusersActiveModel() };
      },

      // -----------------------------------------------------------------
      // vLLM / SGLang 引擎一键安装
      // -----------------------------------------------------------------
      getVllmInstallStatus: async () => {
        return VllmInstall.getVllmInstallStatus();
      },

      downloadVllmEngine: async () => {
        try {
          return await VllmInstall.downloadVllmEngine();
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      cleanupVllmEngine: async () => {
        try {
          return await VllmInstall.cleanupVllmEngine();
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      getSglangInstallStatus: async () => {
        return SglangInstall.getSglangInstallStatus();
      },

      downloadSglangEngine: async () => {
        try {
          return await SglangInstall.downloadSglangEngine();
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      cleanupSglangEngine: async () => {
        try {
          return await SglangInstall.cleanupSglangEngine();
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },

      // -----------------------------------------------------------------
      // Skills 管理
      // -----------------------------------------------------------------
      skillsGetTools: async () => {
        return { tools: Skills.listToolInfos() };
      },
      skillsSetToolEnabled: async ({ tool, enabled }) => {
        Skills.setToolEnabled(tool, enabled);
        return { ok: true };
      },
      skillsSetAllToolsEnabled: async ({ enabled }) => {
        Skills.setAllToolsEnabled(enabled);
        return { ok: true };
      },
      skillsSetCustomToolPath: async ({ tool, path }) => {
        Skills.setCustomToolPath(tool, path);
        return { ok: true };
      },
      skillsAddCustomTool: async (def) => {
        return Skills.addCustomTool(def);
      },
      skillsRemoveCustomTool: async ({ key }) => {
        Skills.removeCustomTool(key);
        return { ok: true };
      },
      skillsGetCentralInfo: async () => {
        return Skills.getCentralInfoForRpc();
      },
      skillsSetCentralPath: async ({ path }) => {
        Skills.setCentralRepoPath(path);
        return { ok: true, info: Skills.getCentralInfoForRpc() };
      },
      skillsReindex: async () => {
        return Skills.reindexCentralRepo();
      },
      skillsList: async () => {
        return { skills: Skills.listSkills() };
      },
      skillsGetDoc: async ({ skillId }) => {
        return { markdown: Skills.getSkillDoc(skillId)?.markdown ?? null };
      },
      skillsDelete: async ({ ids }) => {
        return Skills.deleteSkills(ids);
      },
      skillsSetTags: async ({ skillId, tags }) => {
        Skills.setSkillTags(skillId, tags);
        Skills.writeSkillMeta(skillId);
        return { ok: true };
      },
      skillsGetAllTags: async () => {
        return { tags: Skills.getAllTags() };
      },
      skillsRenameTag: async ({ from, to }) => {
        Skills.renameTagEverywhere(from, to);
        return { ok: true };
      },
      skillsDeleteTag: async ({ tag }) => {
        Skills.deleteTagEverywhere(tag);
        return { ok: true };
      },
      skillsCuratedList: async () => {
        return { skills: Skills.listCuratedSkills() };
      },
      skillsInstallCurated: async ({ id }) => {
        return Skills.installCuratedSkill(id);
      },
      skillsMarketLeaderboard: async ({ board }) => {
        return { skills: await Skills.fetchLeaderboard(board) };
      },
      skillsMarketSearch: async ({ query, limit }) => {
        return { skills: await Skills.searchSkillssh(query, limit ?? 60) };
      },
      skillsInstallFromMarket: async ({ source, skillId }) => {
        return Skills.installFromSkillssh(source, skillId);
      },
      skillsMarketDetail: async ({ source, skillId }) => {
        return Skills.fetchMarketSkillMarkdown(source, skillId);
      },
      skillsMarketTranslate: async ({ source, skillId }) => {
        const detail = await Skills.fetchMarketSkillMarkdown(source, skillId);
        if (!detail.markdown) return { ok: false, reason: "no doc" };
        const result = await Skills.translateSkillMarkdown(source, skillId, detail.markdown);
        return result.ok
          ? { ok: true, markdownZh: result.markdownZh }
          : { ok: false, reason: result.reason };
      },
      skillsCancelInstall: async ({ ref }) => {
        return { ok: Skills.cancelInstall(ref) };
      },
      skillsGitPreview: async ({ url }) => {
        return Skills.gitPreview(url);
      },
      skillsGitConfirm: async ({ url, tempDir, items }) => {
        return Skills.gitConfirm(url, tempDir, items);
      },
      skillsGitCancelPreview: async ({ tempDir }) => {
        await Skills.gitCancelPreview(tempDir);
        return { ok: true };
      },
      skillsInstallLocal: async ({ path, name }) => {
        return Skills.installLocal(path, name);
      },
      skillsBatchImportFolder: async ({ path }) => {
        return Skills.batchImportFolder(path);
      },
      skillsCheckUpdates: async ({ ids }) => {
        const statuses =
          ids && ids.length > 0
            ? await Promise.all(ids.map((id) => Skills.checkSkillUpdate(id)))
            : await Skills.checkAllSkillUpdates();
        return { statuses };
      },
      skillsUpdateSkill: async ({ skillId }) => {
        return Skills.updateSkill(skillId);
      },
      skillsScanDiscovered: async () => {
        return { groups: Skills.scanDiscoveredSkills() };
      },
      skillsImportDiscovered: async ({ name, paths, removeOriginal }) => {
        return Skills.importDiscoveredGroup(name, paths, removeOriginal);
      },
      skillsImportAllDiscovered: async ({ groups, removeOriginal }) => {
        return Skills.importAllDiscovered(groups, removeOriginal);
      },
      skillsSyncToTool: async ({ skillId, tool, overwrite }) => {
        return Skills.syncSkillToTool(skillId, tool, { overwrite });
      },
      skillsUnsyncFromTool: async ({ skillId, tool }) => {
        return Skills.unsyncSkillFromTool(skillId, tool);
      },
      skillsGetSyncMode: async () => {
        return { mode: Skills.getSyncMode() };
      },
      skillsSetSyncMode: async ({ mode }) => {
        Skills.setSyncMode(mode);
        return { ok: true };
      },
      skillsListPresets: async () => {
        return { presets: Skills.getPresetRowsWithCounts() };
      },
      skillsCreatePreset: async ({ name, description, icon }) => {
        return { id: Skills.createPreset(name, description, icon) };
      },
      skillsUpdatePreset: async ({ id, name, description, icon }) => {
        Skills.updatePresetRow(id, name, description, icon);
        return { ok: true };
      },
      skillsDeletePreset: async ({ id }) => {
        return Skills.deletePresetRow(id);
      },
      skillsAddSkillsToPreset: async ({ presetId, skillIds }) => {
        for (const sid of skillIds) Skills.addSkillToPreset(presetId, sid);
        return { ok: true };
      },
      skillsRemoveSkillFromPreset: async ({ presetId, skillId }) => {
        Skills.removeSkillFromPreset(presetId, skillId);
        return { ok: true };
      },
      skillsApplyPreset: async ({ presetId }) => {
        return Skills.applyPresetToDefault(presetId);
      },
      skillsApplyPresetToAgents: async ({ presetId, mode }) => {
        return Skills.applyPresetToCodingAgents(presetId, mode);
      },
      skillsTogglePresetSkillTool: async ({ presetId, skillId, tool, enabled }) => {
        return Skills.togglePresetSkillTool(presetId, skillId, tool, enabled);
      },
      skillsSetActivePreset: async ({ presetId }) => {
        Skills.setActivePreset(presetId);
        return { ok: true };
      },
      skillsBackupStatus: async () => {
        return { status: await Skills.backupStatus() };
      },
      skillsBackupInit: async () => {
        return Skills.backupInit();
      },
      skillsBackupSetRemote: async ({ url, pat }) => {
        return Skills.setBackupRemote(url, pat);
      },
      skillsBackupCommit: async ({ message }) => {
        return Skills.backupCommit(message);
      },
      skillsBackupPush: async () => {
        return Skills.backupPush();
      },
      skillsBackupPull: async () => {
        return Skills.backupPull();
      },
      skillsBackupSetAuto: async ({ enabled }) => {
        Skills.setAutoBackup(enabled);
        return { ok: true };
      },
      skillsSnapshots: async () => {
        return { snapshots: await Skills.listSnapshots() };
      },
      skillsCreateSnapshot: async ({ name }) => {
        return Skills.createSnapshot(name);
      },
      skillsRestoreSnapshot: async ({ tag }) => {
        return Skills.restoreSnapshot(tag);
      },
      skillsResolveConflict: async ({ keep }) => {
        return Skills.resolveConflict(keep);
      },
      skillsSizeReport: async () => {
        return Skills.sizeReport();
      },
      skillsListProjects: async () => {
        return { projects: Skills.listProjectViews() };
      },
      skillsAddProject: async ({ path }) => {
        return Skills.addProject(path);
      },
      skillsRemoveProject: async ({ id }) => {
        Skills.removeProject(id);
        return { ok: true };
      },
      skillsScanProjects: async ({ root }) => {
        return { projects: Skills.scanProjectWorkspaces(root) };
      },
      skillsGetProjectSkills: async ({ projectId }) => {
        return Skills.getProjectSkillsForRpc(projectId);
      },
      skillsProjectImportToCenter: async ({ projectId, relDir }) => {
        return Skills.projectImportToCenterForRpc(projectId, relDir);
      },
      skillsProjectExportFromCenter: async ({ projectId, skillId, agentRel }) => {
        return Skills.projectExportForRpc(projectId, skillId, agentRel);
      },
      skillsProjectUpdateToCenter: async ({ projectId, relDir }) => {
        return Skills.projectUpdateToCenterForRpc(projectId, relDir);
      },
      skillsProjectToggleSkill: async ({ projectId, relDir, enabled }) => {
        return Skills.projectToggleForRpc(projectId, relDir, enabled);
      },
      skillsProjectDeleteSkill: async ({ projectId, relDir }) => {
        return Skills.projectDeleteForRpc(projectId, relDir);
      },
      skillsGetProjectSkillDoc: async ({ projectId, relDir }) => {
        return Skills.projectSkillDocForRpc(projectId, relDir);
      },
      skillsOpenFolder: async (params) => {
        let target = params.path;
        if (params.path === "central") {
          // skillId 来自 webview：不许拿 `../..` 去打开中央库外面的目录。
          const dir = params.skillId
            ? Skills.centralSkillDir(params.skillId)
            : Skills.getCentralRepoDir();
          if (!dir) return { ok: false };
          target = dir;
        } else {
          // AGENTS.md 硬规则：用户 supplied 路径必须校验在数据目录内，
          // 防止 UNC 路径（\\attacker\share）触发 NTLM 凭据泄漏或打开任意位置。
          const dataDir = getUserDataDir();
          if (!isInsideDir(dataDir, target)) return { ok: false, error: "路径不在数据目录内" };
        }
        try {
          const opener =
            process.platform === "darwin"
              ? "open"
              : process.platform === "win32"
                ? "explorer"
                : "xdg-open";
          spawn([opener, target]);
          return { ok: true };
        } catch {
          return { ok: false };
        }
      },
      // Skill 自演进：评分与改进建议（辅助工程师，不自动改写技能库）
      skillsEvolutionScores: async () => {
        return { scores: rankSkills() };
      },
      skillsEvolutionDetail: async ({ skillId }) => {
        return proposeImprovement(skillId);
      },
      skillsEvolutionUsage: async ({ skillId }) => {
        return { usage: listSkillUsage(skillId) };
      },
      agentEvolutionStatus: async () => {
        return {
          memory: {
            stats: evolutionStats() as unknown as Record<string, unknown>,
            reflections: listReflections(20),
          },
          kernel: { ok: kernelStatus().ok, error: kernelStatus().error },
          decisions: listDecisions(20),
        };
      },

      // ---- 知识库（本地 RAG） ----
      kbList: async () => {
        return { kbs: Knowledge.listKnowledgeBases() };
      },
      kbCreate: async (params) => {
        return {
          kb: Knowledge.createKb({
            name: params.name,
            description: params.description,
            embeddingModel: params.embeddingModel,
            rerankModel: params.rerankModel,
          }),
        };
      },
      kbUpdate: async ({ id, patch }) => {
        return Knowledge.updateKb(id, patch);
      },
      kbDelete: async ({ id }) => {
        Knowledge.deleteKb(id);
        return { ok: true };
      },
      kbDocList: async ({ kbId }) => {
        return { docs: Knowledge.listDocs(kbId) };
      },
      kbAddFiles: async ({ kbId, paths }) => {
        return { docs: Knowledge.addFileDocs(kbId, paths ?? []) };
      },
      kbAddFolder: async ({ kbId, path: dirPath }) => {
        return Knowledge.addFolderDocs(kbId, dirPath);
      },
      kbAddNote: async ({ kbId, title, content }) => {
        return { doc: Knowledge.addNoteDoc(kbId, title, content) };
      },
      kbAddWeb: async ({ kbId, url }) => {
        return { doc: Knowledge.addWebDoc(kbId, url) };
      },
      kbAddCodebase: async ({ kbId, repoPath }) => {
        return { doc: Knowledge.addCodebaseDoc(kbId, repoPath) };
      },
      kbOpenwikiStatus: async () => {
        const status = await Knowledge.isOpenwikiInstalled();
        return { installed: status.installed, version: status.version };
      },
      kbInstallOpenwiki: async () => {
        return Knowledge.installOpenwiki();
      },
      kbDocDelete: async ({ id }) => {
        Knowledge.deleteDoc(id);
        return { ok: true };
      },
      kbDocReingest: async ({ id }) => {
        Knowledge.reingestDoc(id);
        return { ok: true };
      },
      kbMountAdd: async ({ kbId, folderPath }) => {
        const result = KbMount.addMount(kbId, folderPath ?? "");
        return {
          mount: result.mount,
          scan: {
            files: result.scan.files.length,
            skipped: result.scan.skipped,
            blocked: result.scan.blocked,
            media: result.scan.media,
            oversized: result.scan.oversized,
            truncated: result.scan.truncated,
            timedOut: result.scan.timedOut,
          },
          ingested: result.ingested,
        };
      },
      kbMountRemove: async ({ id, deleteDocs }) => {
        const result = KbMount.removeMount(id, { deleteDocs: deleteDocs ?? false });
        return { ok: true, removedDocs: result.removedDocs };
      },
      kbMountList: async ({ kbId }) => {
        return { mounts: KbMount.listMounts(kbId) };
      },
      listMounts: async () => {
        return { mounts: FileMount.listMounts() };
      },
      unmountFile: async ({ mountId }) => {
        return { ok: FileMount.unmountFile(mountId) };
      },
      clearMounts: async () => {
        return { ok: true, count: FileMount.clearMounts() };
      },
      kbMountSync: async ({ id }) => {
        return KbMount.syncMount(id);
      },
      kbChunks: async ({ docId }) => {
        return { chunks: Knowledge.listChunks(docId) };
      },
      kbEmbedMissing: async ({ kbId }) => {
        return Knowledge.embedMissing(kbId);
      },
      kbRecall: async ({ kbIds, query, topK }) => {
        return Knowledge.recall(kbIds ?? [], query ?? "", topK);
      },
      kbEval: async ({ kbId }) => {
        return { result: await Knowledge.kbEval(kbId) };
      },
      kbEvalSet: async ({ kbId, evalSet }) => {
        return { kb: Knowledge.updateKb(kbId, { evalSet }).kb };
      },
      kbTriples: async ({ kbId, search, limit }) => {
        return {
          triples: Knowledge.listKbTriples(kbId, { search, limit: limit ?? 200 }),
          total: Knowledge.countKbTriples(kbId),
        };
      },
      kbTestEmbedding: async ({ base, apiKey, model }) => {
        return Knowledge.testEmbedding({ base, apiKey, model });
      },
      kbEmbeddingModels: async (params) => {
        return Knowledge.suggestEmbeddingModels(params ?? undefined);
      },
      kbTestRerank: async ({ base, apiKey, model }) => {
        return Knowledge.testRerank({ base, apiKey, model });
      },
      kbRerankModels: async (params) => {
        return Knowledge.suggestRerankModels(params ?? undefined);
      },
      kbEvents: async (params) => {
        const kbId = params?.kbId;
        return {
          events: Knowledge.kbEvents({ kbId, limit: params?.limit ?? 100 }),
          counts: Knowledge.kbAuditSummary(kbId),
        };
      },
      kbQueueStats: async () => {
        return Knowledge.kbQueueStats();
      },
      kbIndexStats: async () => {
        return { indexes: Knowledge.kbIndexStatsAll() };
      },
      kbExport: async ({ kbId, includeEmbeddings }) => {
        return Knowledge.exportKbToFile(kbId, { includeEmbeddings });
      },
      kbImport: async ({ json, name }) => {
        let payload: unknown;
        try {
          payload = JSON.parse(json);
        } catch {
          throw new Error("导入内容不是合法 JSON");
        }
        return Knowledge.importKb(payload, { name });
      },
      kbDocRetry: async ({ id }) => {
        Knowledge.retryDoc(id);
        return { ok: true };
      },
      kbOpenExportDir: async () => {
        const dir = Knowledge.kbExportDir();
        try {
          const opener =
            process.platform === "darwin"
              ? "open"
              : process.platform === "win32"
                ? "explorer"
                : "xdg-open";
          spawn([opener, dir]);
          return { ok: true, path: dir };
        } catch {
          return { ok: false, path: dir };
        }
      },

      // ---------------------------------------------------------------------
      // 全局备份 / 恢复
      // ---------------------------------------------------------------------

      backupList: async ({ dir } = {}) => Backup.listBackups({ dir }),

      backupEstimate: async () => Backup.estimateBackup(),

      backupOverview: async () => ({
        dir: Backup.defaultBackupDir(),
        appVersion: updateState.currentVersion,
        active: Backup.activeBackupTask(),
      }),

      backupChooseDir: async () => {
        const dirs = await Utils.openFileDialog({
          canChooseFiles: false,
          canChooseDirectory: true,
          allowsMultipleSelection: false,
          startingFolder: Backup.defaultBackupDir(),
        });
        const dir = (dirs ?? [])[0]?.trim();
        if (!dir) return { dir: null };
        // 选完立刻试写一次：只读盘 / 沙箱目录在创建到一半时才发现就太晚了
        const check = await Backup.checkWritableDir(dir);
        return { dir, error: check.error, freeBytes: check.freeBytes };
      },

      backupChooseFile: async () => {
        // 不过滤扩展名：.yanzhibitbackup 不是系统已知类型，按扩展名过滤会让文件在选择器里
        // 变灰；合法性交给 inspectBackup 校验（不是备份会明确报错）。
        const paths = await Utils.openFileDialog({
          allowedFileTypes: "*",
          canChooseFiles: true,
          canChooseDirectory: false,
          allowsMultipleSelection: false,
          startingFolder: Backup.defaultBackupDir(),
        });
        return { path: (paths ?? [])[0]?.trim() ?? null };
      },

      backupInspect: async ({ path }) => Backup.inspectBackup({ path }),

      backupCreate: async (params: BackupCreateRequest) => {
        // 结果通过事件回传：GB 级媒体可能要跑几分钟，不能挂在一次请求上。
        return Backup.startCreateBackup({ ...params, ctx: backupCtx() });
      },

      backupRestore: async (params: BackupRestoreRequest) =>
        Backup.startRestoreBackup({ ...params, ctx: backupCtx() }),

      backupCancel: async ({ taskId }) => ({ ok: Backup.cancelBackupTask(taskId) }),

      backupDelete: async ({ path, dir }) => Backup.deleteBackup({ path, dir }),

      backupReveal: async ({ path }) => {
        try {
          Utils.showItemInFolder(path);
          return { ok: true };
        } catch {
          return { ok: false };
        }
      },

      solidcraftDownloadStart: async () => Solidcraft.startSolidcraftDownload(),

      solidcraftDownloadStatus: async () => ({ state: Solidcraft.getSolidcraftDownloadState() }),

      solidcraftDownloadCancel: async () => ({ ok: Solidcraft.cancelSolidcraftDownload() }),

      solidcraftDetectInstall: async () => Solidcraft.detectSolidcraftInstall(),

      solidcraftGuiState: async () => ({ state: await SolidcraftSession.solidcraftGuiState() }),

      solidcraftGuiSet: async ({ enabled }) => ({
        state: await SolidcraftSession.setSolidcraftGuiMode(enabled),
      }),

      // Craft Anything（设置 → MCP 页）
      craftAnythingStatus: async () => {
        const row = Mcp.listMcpServers().find((s) => s.name === CRAFT_ANYTHING_SERVER_NAME);
        return {
          version: CRAFT_ANYTHING_VERSION,
          supported: Boolean(craftAnythingAsset()),
          install: CraftAnythingInstall.detectCraftAnythingInstall(),
          mode: CraftAnythingMcp.craftAnythingMode(),
          notice: CRAFT_ANYTHING_RESPONSIBLE_USE_NOTICE,
          noticeAcked: CraftAnythingMcp.craftAnythingNoticeAcked(),
          enabled: Boolean(row?.enabled),
          serverId: row?.id ?? null,
        };
      },

      craftAnythingDownloadStart: async () => CraftAnythingDownload.startCraftAnythingDownload(),

      craftAnythingDownloadStatus: async () => ({
        state: CraftAnythingDownload.getCraftAnythingDownloadState(),
      }),

      craftAnythingDownloadCancel: async () => ({
        ok: CraftAnythingDownload.cancelCraftAnythingDownload(),
      }),

      craftAnythingSetMode: async ({ mode }) => {
        try {
          CraftAnythingMcp.setCraftAnythingMode(mode);
          return { ok: true, mode: CraftAnythingMcp.craftAnythingMode() };
        } catch (e) {
          return {
            ok: false,
            mode: CraftAnythingMcp.craftAnythingMode(),
            error: e instanceof Error ? e.message : String(e),
          };
        }
      },

      craftAnythingAckNotice: async () => {
        CraftAnythingMcp.ackCraftAnythingNotice();
        return { ok: true };
      },

      craftAnythingSetEnabled: async ({ enabled }) => {
        // 拦截放在 RPC 层而不是只在 UI：即使以后有别的入口开关这台 server，
        // 未确认声明 / 未装 CLI 也不会悄悄连上。判据与 UI 共用 shared 纯函数。
        const install = CraftAnythingInstall.detectCraftAnythingInstall();
        const row = Mcp.listMcpServers().find((s) => s.name === CRAFT_ANYTHING_SERVER_NAME);
        const blocker = craftAnythingEnableBlocker({
          enabled,
          noticeAcked: CraftAnythingMcp.craftAnythingNoticeAcked(),
          installed: install.installed,
          cliPath: install.cliPath,
          serverId: row?.id ?? null,
        });
        if (blocker) return { ok: false, enabled: false, error: blocker };
        // 停用也走这里：seed 行被用户删掉时，不该因为 row 为空抛异常。
        if (!row?.id) return { ok: false, enabled: false, error: "no-server" };
        Mcp.setMcpServerEnabled(row.id, enabled);
        return { ok: true, enabled };
      },

      // Reason Network（设置 → MCP 页）
      reasonNetworkStatus: async () => {
        const row = Mcp.listMcpServers().find((s) => s.name === REASON_NETWORK_SERVER_NAME);
        return {
          version: REASON_NETWORK_VERSION,
          supported: Boolean(reasonNetworkAsset()),
          install: ReasonNetworkInstall.detectReasonNetworkInstall(),
          noticeZh: REASON_NETWORK_RESPONSIBLE_USE_NOTICE_ZH,
          noticeEn: REASON_NETWORK_RESPONSIBLE_USE_NOTICE_EN,
          noticeAcked: ReasonNetworkMcp.reasonNetworkNoticeAcked(),
          enabled: Boolean(row?.enabled),
          serverId: row?.id ?? null,
          team: await ReasonNetworkInstall.readReasonNetworkTeamStatus(),
        };
      },

      reasonNetworkDownloadStart: async () => ReasonNetworkDownload.startReasonNetworkDownload(),

      reasonNetworkDownloadStatus: async () => ({
        state: ReasonNetworkDownload.getReasonNetworkDownloadState(),
      }),

      reasonNetworkDownloadCancel: async () => ({
        ok: ReasonNetworkDownload.cancelReasonNetworkDownload(),
      }),

      reasonNetworkAckNotice: async () => {
        ReasonNetworkMcp.ackReasonNetworkNotice();
        return { ok: true };
      },

      reasonNetworkSetEnabled: async ({ enabled }) => {
        const install = ReasonNetworkInstall.detectReasonNetworkInstall();
        const row = Mcp.listMcpServers().find((s) => s.name === REASON_NETWORK_SERVER_NAME);
        const blocker = reasonNetworkEnableBlocker({
          enabled,
          noticeAcked: ReasonNetworkMcp.reasonNetworkNoticeAcked(),
          installed: install.installed,
          cliPath: install.cliPath,
          serverId: row?.id ?? null,
        });
        if (blocker) return { ok: false, enabled: false, error: blocker };
        if (!row?.id) return { ok: false, enabled: false, error: "no-server" };
        Mcp.setMcpServerEnabled(row.id, enabled);
        return { ok: true, enabled };
      },

      reasonNetworkTeamAction: async ({ action, value, person }) =>
        ReasonNetworkInstall.runReasonNetworkTeamAction(action, value, person),

      reasonNetworkTeamStatus: async () => ({
        team: await ReasonNetworkInstall.readReasonNetworkTeamStatus(),
      }),

      backupRemoteGet: async () => {
        const config = Backup.readRemoteConfig({ connection: sqliteClient });
        return { config, configured: Backup.isRemoteConfigured(config) };
      },

      backupRemoteSave: async ({ config }) => {
        try {
          Backup.writeRemoteConfig(config, { connection: sqliteClient });
          return { ok: true };
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },

      backupRemoteTest: async () => Backup.testRemote({ connection: sqliteClient }),

      backupRemoteList: async () => {
        try {
          return { entries: await Backup.listRemoteBackups({ connection: sqliteClient }) };
        } catch (err) {
          return { entries: [], error: err instanceof Error ? err.message : String(err) };
        }
      },

      backupRemoteDownload: async (params: BackupDownloadRequest) =>
        Backup.startDownloadRemoteBackup({ ...params, ctx: backupCtx() }),

      backupRemoteDelete: async ({ fileName }) => {
        try {
          await Backup.deleteRemoteBackup(fileName);
          return { ok: true };
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      queryUsage: async (params) => {
        try {
          return queryUsage(params);
        } catch (err) {
          return {
            ok: false,
            error: err instanceof Error ? err.message : String(err),
            results: [],
          };
        }
      },
      setModelPricing: async (params) => {
        try {
          return setModelPricing(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      getModelPricing: async ({ modelId }) => {
        try {
          const row = deviceDb
            .select()
            .from(modelPricing)
            .where(eq(modelPricing.modelId, modelId))
            .get();
          if (!row) return { found: false };
          return {
            found: true,
            inputPricePerM: row.inputPricePerM,
            outputPricePerM: row.outputPricePerM,
            isLocal: row.isLocal === 1,
          };
        } catch {
          return { found: false };
        }
      },
      setUsageQuota: async (params) => {
        try {
          return setUsageQuota(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      getUsageQuota: async ({ scope, scopeId }) => {
        try {
          const row = db
            .select()
            .from(usageQuotas)
            .where(eq(usageQuotas.scope, scope))
            .all()
            .find((r) => r.scopeId === scopeId);
          if (!row) return { found: false };
          return {
            found: true,
            limitTokens: row.limitTokens,
            period: row.period,
            exceedPolicy: row.exceedPolicy,
          };
        } catch {
          return { found: false };
        }
      },
      checkUsageQuota: async (params) => {
        try {
          return checkUsageQuota(params);
        } catch (err) {
          return {
            ok: false,
            exceeded: false,
            usageRatio: 0,
            error: err instanceof Error ? err.message : String(err),
          };
        }
      },
      submitSkillToOrg: async (params) => {
        try {
          return submitSkillToOrg(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      listOrgSkills: async (params) => {
        try {
          return listOrgSkills(params);
        } catch {
          return [];
        }
      },
      reuseOrgSkill: async (params) => {
        try {
          return reuseOrgSkill(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      shareMemoryToOrg: async (params) => {
        try {
          return shareMemoryToOrg(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      recallSharedMemory: async (params) => {
        try {
          return recallSharedMemory(params);
        } catch {
          return [];
        }
      },
      submitOrgAsset: async (params) => {
        try {
          return submitOrgAsset(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      precipitateRule: async (params) => {
        try {
          return precipitateRule(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      queryApplicableRules: async (params) => {
        try {
          return queryApplicableRules(params);
        } catch {
          return [];
        }
      },
      queryOrgMemory: async (params) => {
        try {
          return queryOrgMemory(params);
        } catch {
          return [];
        }
      },
      createOrg: async (params) => {
        try {
          return createOrg(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      listMyOrgs: async () => {
        try {
          return listMyOrgs();
        } catch {
          return [];
        }
      },
      addOrgMember: async (params) => {
        try {
          return addOrgMember(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      listOrgMembers: async (params) => {
        try {
          return listOrgMembers(params.orgId);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      removeOrgMember: async (params) => {
        try {
          return removeOrgMember(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      leaveOrg: async (params) => {
        try {
          return leaveOrg({ orgId: params.orgId });
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      setOrgMemberStatus: async (params) => {
        try {
          return setOrgMemberStatus(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      createOrgUnit: async (params) => {
        try {
          return createOrgUnit(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      listOrgUnits: async (params) => {
        try {
          return listOrgUnits(params.orgId);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      checkOrgAccess: async (params) => {
        try {
          const check = assertOrgAccess({ ...params, action: params.action });
          return {
            ok: check.ok,
            error: check.error,
            role: check.member?.role,
            legacy: check.legacy,
          };
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      adoptLegacyOrgs: async () => {
        try {
          return adoptLegacyOrgData();
        } catch {
          return { adopted: 0, errors: ["自动认领失败"] };
        }
      },
      getCommandServerConfig: async () => {
        try {
          const status = getCommandServerStatus();
          const token = getSetting("ORG_SIGNAL_TOKEN");
          const identity = resolveOrgSignalToken(token);
          const crossMachine = status.requiresToken;
          return {
            host: status.host,
            connectHost: (getSetting("COMMAND_SERVER_CONNECT_HOST") || "").trim(),
            crossMachine,
            port: status.port,
            requiresToken: status.requiresToken,
            running: status.running,
            tokenConfigured: Boolean(token),
            localToken: getLocalUiToken(),
            identity: identity
              ? { orgId: identity.orgId, accountId: identity.accountId, role: identity.role }
              : null,
            // 跨机可达时本机房间也带组织前缀，成员才能按同一套房间名规则加入。
            roomOrgId: crossMachine ? (listMyOrgs()[0]?.orgId ?? "") : "",
            tls: status.tls,
          };
        } catch {
          return {
            host: "127.0.0.1",
            connectHost: "",
            crossMachine: false,
            port: getCommandPort(),
            requiresToken: false,
            running: false,
            tokenConfigured: false,
            localToken: "",
            identity: null,
            roomOrgId: "",
            tls: false,
          };
        }
      },
      trustRemoteCommandCert: async () => {
        try {
          const connectHost = (getSetting("COMMAND_SERVER_CONNECT_HOST") || "").trim();
          if (!connectHost) return { ok: false, error: "当前连接的是本机服务，无需信任外部证书" };
          const port = getCommandPort();
          const res = await fetch(`https://${connectHost}:${port}/tls.crt`, {
            // 这里要的就是"先不看证书"：证书本身正是要取回来验证并安装的对象。
            // 装完之后 webview 的 https 才会被系统信任链接受。
            tls: { rejectUnauthorized: false },
          } as RequestInit);
          if (!res.ok) {
            return { ok: false, error: `指挥机未开启 TLS（HTTP ${res.status}）` };
          }
          const pem = await res.text();
          const fingerprint = certFingerprint(pem);
          const dir = getTlsDir();
          mkdirSync(dir, { recursive: true });
          const tmpPath = join(dir, "remote-server.crt");
          writeFileSync(tmpPath, pem, "utf8");
          const trusted = await trustCertInCurrentUser(tmpPath, fingerprint);
          return trusted.ok ? { ok: true, fingerprint } : trusted;
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      setCommandServerTls: async (params) => {
        // 只允许本机界面调用：远端令牌不该能改本机的加密配置。
        if (params && typeof params.enabled !== "boolean") {
          return { ok: false, error: "缺少 enabled" };
        }
        try {
          if (params.enabled) {
            const result = await enableTls();
            if (!result.ok) return result;
            // 延后重启：立刻 stop 会把这个 RPC 的响应一起掐断，界面只能看到"失败"。
            restartCommandServer({ afterMs: 300 });
            return { ...result, tls: true };
          }
          await disableTls();
          restartCommandServer({ afterMs: 300 });
          return { ok: true, tls: false };
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      setCommandServerHost: async (params) => {
        try {
          const host = (params?.host ?? "").trim();
          if (
            host !== "127.0.0.1" &&
            host !== "0.0.0.0" &&
            !/^\d{1,3}(\.\d{1,3}){3}$/.test(host)
          ) {
            return { ok: false, error: "只接受 IPv4 地址、127.0.0.1 或 0.0.0.0" };
          }
          if (host && host.split(".").some((part) => Number(part) > 255)) {
            return { ok: false, error: "IP 地址不合法" };
          }
          updateSettings({ COMMAND_SERVER_HOST: host || "127.0.0.1" });
          // 同 TLS 开关：延后重启，先把响应写回去。
          restartCommandServer({ afterMs: 200 });
          return { ok: true };
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      setCommandServerConnectHost: async (params) => {
        try {
          const host = (params?.host ?? "").trim();
          // 只接受 IPv4：主机名要解析，解析结果可能是回环或公网地址，都超出"连局域网里的指挥机"的预期。
          if (host && !/^\d{1,3}(\.\d{1,3}){3}$/.test(host)) {
            return { ok: false, error: "只接受指挥机的 IPv4 地址（例如 192.168.1.20），留空表示连本机" };
          }
          if (host && host.split(".").some((part) => Number(part) > 255)) {
            return { ok: false, error: "IP 地址不合法" };
          }
          if (host === "0.0.0.0") {
            return { ok: false, error: "0.0.0.0 不是可连接的地址，请填写指挥机的局域网 IP" };
          }
          updateSettings({ COMMAND_SERVER_CONNECT_HOST: host });
          // 只影响本界面连去哪里，本机监听不变，无需重启服务。
          return { ok: true };
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      issueOrgSignalToken: async (params) => {
        try {
          return issueOrgSignalToken(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      revokeOrgSignalToken: async (params) => {
        try {
          return revokeOrgSignalToken(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      createOrgTask: async (params) => {
        try {
          return createOrgTask(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      claimOrgTask: async (params) => {
        try {
          return claimOrgTask(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      updateOrgTaskStatus: async (params) => {
        try {
          return updateOrgTaskStatus(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      listOrgTasks: async (params) => {
        try {
          return listOrgTasks(params);
        } catch {
          return [];
        }
      },
      assignOrgTask: async (params) => {
        try {
          return assignOrgTask(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      listOrgTaskEvents: async (params) => {
        try {
          return listOrgTaskEvents(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      listHitlReviewItems: async (params) => {
        try {
          return { items: listReviewItems(params ?? {}) };
        } catch {
          return { items: [] };
        }
      },
      resolveHitlReviewItem: async (params) => {
        try {
          return resolveReviewItem(params);
        } catch (err) {
          return { ok: false, error: err instanceof Error ? err.message : String(err) };
        }
      },
      getOverdueHitlItems: async () => {
        try {
          return { items: getOverdueItems() };
        } catch {
          return { items: [] };
        }
      },
      listAccounts: async () => {
        try {
          const rows = deviceDb.select().from(accountsTable).all();
          const guestId = getGuestAccountId();
          const accountList = rows.map((r) => ({
            accountId: r.accountId,
            displayName: r.displayName || r.accountId,
            status: r.accountId === guestId ? "guest" : r.status,
            dataSizeBytes: 0,
            lastUsedAt: r.lastUsedAt ?? null,
          }));
          return { ok: true, accounts: accountList };
        } catch (e) {
          return { ok: false, accounts: [], error: e instanceof Error ? e.message : String(e) };
        }
      },
      getActiveAccountRpc: async () => {
        try {
          const acct = getActiveAccount();
          return {
            ok: true,
            accountId: acct.accountId,
            displayName: acct.displayName,
            status: "active",
            dataSizeBytes: 0,
            lastUsedAt: null,
          };
        } catch {
          const guestId = getGuestAccountId();
          return {
            ok: true,
            accountId: guestId,
            displayName: "guest",
            status: "guest",
            dataSizeBytes: 0,
            lastUsedAt: null,
          };
        }
      },
      getRunningTaskCount: async () => {
        try {
          return { ok: true, count: getInFlightCount() };
        } catch {
          return { ok: true, count: 0 };
        }
      },
      migrateGuestData: async (_params) => {
        try {
          return { ok: true };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },
      switchAccountRpc: async ({ targetAccountId }) => {
        try {
          const result = await switchAccount(targetAccountId);
          return result;
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },
      logoutAccountRpc: async (_params) => {
        try {
          const result = await logoutAccount();
          return result;
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },
      getGuestDataInfo: async () => {
        try {
          return { hasData: false, sizeBytes: 0 };
        } catch {
          return { hasData: false, sizeBytes: 0 };
        }
      },
      getJudgmentModelStatus: async () => {
        try {
          const available = isJudgeAvailable();
          const model = getJudgeModel();
          const port = getJudgePort();
          return {
            ok: true,
            available,
            model,
            port,
            degraded: !available,
            avgLatencyMs: 0,
            judgeVersion: available ? `${model}@1.0` : "n/a",
          };
        } catch {
          return {
            ok: false,
            available: false,
            model: "",
            port: "",
            degraded: true,
            avgLatencyMs: 0,
            judgeVersion: "n/a",
          };
        }
      },
      listJudgmentPoints: async () => {
        try {
          const builtinPoints = [
            "tool_risk_gate",
            "compaction_relevance",
            "rag_sufficiency",
            "rag_verification",
            "memory_worth",
            "turn_completion",
            "turn_comparator",
          ];
          const points = builtinPoints.map((id) => {
            const config = getPointConfig(id);
            const stats = judgmentStats(id);
            const policyDist = stats.policyDistribution;
            const passCount = policyDist["pass"] ?? 0;
            const blockCount = (policyDist["deny"] ?? 0) + (policyDist["review"] ?? 0);
            return {
              pointId: id,
              label: config?.label ?? id,
              mode: config?.mode ?? "shadow",
              consequence: config?.consequence ?? "moderate",
              enabled: isPointEnabled(id),
              hitCount: stats.total,
              blockCount,
              passRate: stats.total > 0 ? passCount / stats.total : 0,
              questionVersion: "1.0",
            };
          });
          return { ok: true, points };
        } catch {
          return { ok: false, points: [] };
        }
      },
      setJudgmentPointPolicy: async ({ pointId, mode }) => {
        try {
          setPointMode(pointId, mode);
          return { ok: true };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },
      queryJudgmentLedger: async (params) => {
        try {
          const pointId = params?.pointId ?? "";
          const limit = params?.limit ?? 100;
          if (pointId) {
            const entries = queryLedger(pointId, limit);
            return { ok: true, entries };
          }
          return { ok: true, entries: [] };
        } catch {
          return { ok: false, entries: [] };
        }
      },
      getJudgmentStats: async ({ pointId }) => {
        try {
          const stats = judgmentStats(pointId);
          return { ok: true, ...stats };
        } catch {
          return {
            ok: false,
            total: 0,
            fallbackRate: 0,
            avgConfidence: 0,
            lowConfidenceRate: 0,
            policyDistribution: {},
          };
        }
      },
      getRiskAuthorizationPolicy: async () => {
        try {
          const high = getSetting("RISK_POLICY_HIGH") ?? "review";
          const medium = getSetting("RISK_POLICY_MEDIUM") ?? "allow_audit";
          const low = getSetting("RISK_POLICY_LOW") ?? "allow";
          return { ok: true, policy: { high, medium, low } };
        } catch {
          return { ok: false, policy: { high: "review", medium: "allow_audit", low: "allow" } };
        }
      },
      setRiskAuthorizationPolicy: async ({ policy }) => {
        try {
          updateSettings({
            RISK_POLICY_HIGH: policy.high,
            RISK_POLICY_MEDIUM: policy.medium,
            RISK_POLICY_LOW: policy.low,
          });
          return { ok: true };
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },
      deleteSafetyQueryAudit: async (filter = {}) => {
        try {
          return queryDestructiveAudit({
            conversationId: filter.conversationId,
            opType: filter.opType as Parameters<typeof queryDestructiveAudit>[0]["opType"],
            decision: filter.decision as Parameters<typeof queryDestructiveAudit>[0]["decision"],
            since: filter.since,
            until: filter.until,
            limit: filter.limit,
          });
        } catch {
          return [];
        }
      },
      deleteSafetyRollback: async ({ auditId }) => {
        try {
          return await rollbackDestructiveOp(auditId);
        } catch (e) {
          return { ok: false, error: e instanceof Error ? e.message : String(e) };
        }
      },
      deleteSafetyEditorState: async ({ absPath }) => {
        try {
          const dirty = await isFileDirtyInEditor(absPath);
          return { dirty };
        } catch {
          return { dirty: true };
        }
      },

      // ── 源码自进化引擎 RPC（前端 rsi-screen 消费）──
      rsiStatus: async () => {
        try {
          const { getEngine } = await import("../rsi/orchestrator");
          return getEngine().flywheel();
        } catch (e) {
          return {
            running: false,
            phase: "halted",
            round: 0,
            totalCycles: 0,
            adopted: 0,
            rejected: 0,
            rollbackCount: 0,
            skillsExtracted: 0,
            openCandidates: 0,
            model: { available: false, source: "error", model: String(e) },
            levels: {},
            budget: {},
            sandboxRoots: [],
          };
        }
      },
      rsiProbe: async () => {
        try {
          const { getEngine } = await import("../rsi/orchestrator");
          const found = await getEngine().probe();
          return found.ok
            ? {
                ok: true,
                source: found.data.source,
                model: found.data.model,
                baseUrl: found.data.baseUrl,
                reason: "",
              }
            : { ok: false, source: "", model: "", baseUrl: "", reason: found.reason };
        } catch (e) {
          return { ok: false, source: "", model: "", baseUrl: "", reason: String(e) };
        }
      },
      rsiCycle: async ({ rounds }) => {
        try {
          const { getEngine } = await import("../rsi/orchestrator");
          const engine = getEngine();
          const count = Math.max(1, Math.min(20, Math.round(rounds ?? 1)));
          const results: Array<{
            round: number;
            ok: boolean;
            reason: string;
            adopted: number;
            rejected: number;
            elapsedMs: number;
          }> = [];
          for (let i = 0; i < count; i += 1) {
            const result = await engine.cycle();
            results.push({
              round: result.round,
              ok: result.ok,
              reason: result.reason,
              adopted: result.adopted.length,
              rejected: result.rejected.length,
              elapsedMs: result.elapsedMs,
            });
          }
          return { ok: results.some((r) => r.ok), reason: "", results };
        } catch (e) {
          return { ok: false, reason: String(e), results: [] };
        }
      },
      rsiStart: async ({ intervalMs }) => {
        try {
          const { getEngine } = await import("../rsi/orchestrator");
          const interval = Math.max(1000, Math.round(intervalMs ?? 60_000));
          getEngine().start(interval);
          return { ok: true, intervalMs: interval };
        } catch {
          return { ok: false, intervalMs: 0 };
        }
      },
      rsiStop: async () => {
        try {
          const { getEngine } = await import("../rsi/orchestrator");
          getEngine().stop();
          return { ok: true };
        } catch {
          return { ok: false };
        }
      },
      rsiArchive: async ({ limit }) => {
        try {
          const { getEngine } = await import("../rsi/orchestrator");
          return { entries: getEngine().archive.recent(Math.max(1, Math.min(200, limit ?? 20))) };
        } catch {
          return { entries: [] };
        }
      },
      rsiRollback: async () => {
        try {
          const { Checkpoint } = await import("../rsi/checkpoint");
          const ok = new Checkpoint().restore();
          return { ok, reason: ok ? "已回滚到最近检查点" : "无可用检查点" };
        } catch (e) {
          return { ok: false, reason: String(e) };
        }
      },
      rsiBaseline: async () => {
        try {
          const [{ rsiConfig }, { runCommand, failureSummary }, { saveJson }] = await Promise.all([
            import("../rsi/config"),
            import("../rsi/util"),
            import("../rsi/store"),
          ]);
          const cfg = rsiConfig();
          const failures = new Set<string>();
          for (const argv of [cfg.verify.typecheck, cfg.verify.test, cfg.verify.lint]) {
            const result = await runCommand(argv, cfg.repoRoot, cfg.verifyTimeoutMs);
            for (const line of failureSummary(result.output, 500)) failures.add(line);
          }
          saveJson("verify-baseline.json", [...failures]);
          return { ok: true, failures: failures.size };
        } catch {
          return { ok: false, failures: 0 };
        }
      },
      rsiArchitecture: async () => {
        try {
          const { getEngine } = await import("../rsi/orchestrator");
          const result = getEngine().architectureCycle();
          return {
            ok: result.fitness.ok,
            modules: result.candidate.modules.length,
            candidateId: result.candidate.id,
            score: result.fitness.score,
          };
        } catch {
          return { ok: false, modules: 0, candidateId: "", score: 0 };
        }
      },
      getConsoleStatus: async () => {
        try {
          const judgeAvailable = isJudgeAvailable();
          const judgeModel = getJudgeModel();
          const hitlItems = listReviewItems({ reviewStatus: "pending", limit: 1000 });
          return {
            ok: true,
            status: {
              dualModel: {
                brainOnline: judgeAvailable,
                visionOnline: false,
                brainModel: judgeModel,
                visionModel: "",
                lastCallTime: 0,
              },
              hitlPendingCount: hitlItems.length,
            },
          };
        } catch {
          return {
            ok: false,
            status: {
              dualModel: { brainOnline: false, visionOnline: false, brainModel: "", visionModel: "", lastCallTime: 0 },
              hitlPendingCount: 0,
            },
          };
        }
      },
    },
    messages: {},
  },
});

/**
 * 备份上下文：复用应用自己的 SQLite 连接（单写者，避免恢复时与运行中的应用抢锁），
 * 版本号取当前应用版本，写进清单便于排错。
 */
function backupCtx(): Partial<Backup.BackupContext> {
  return { appVersion: updateState.currentVersion, connection: sqliteClient };
}

/** 备份进度 / 终态推送到 webview。 */
export function initBackupBroadcast(win: BrowserWindowWithRPC) {
  Backup.subscribeBackupEvents((event) => {
    try {
      if (event.type === "progress") win.webview.rpc?.send.backupProgress(event.progress);
      else win.webview.rpc?.send.backupFinished(event);
    } catch {}
  });
}

/** 激活状态变化（提交 / 通过 / 拒绝 / 撤销）推送到 webview。 */
export function initActivationBroadcast(win: BrowserWindowWithRPC) {
  subscribeActivation((snapshot) => {
    try {
      win.webview.rpc?.send.activationChanged({
        activated: snapshot.activated,
        status: snapshot.status,
        message: snapshot.message,
      });
    } catch {}
  });
}

/**
 * webview 重新加载（刷新 / HMR）后补推一次当前状态。
 *
 * 状态推送只在"发生变化"时发消息，而 webview 侧 store 会随刷新重置为默认值，
 * 于是重启后的界面会显示"未启动"，点了启动才报"已在运行"。
 */
export function broadcastCurrentStatus(win: BrowserWindowWithRPC) {
  try {
    win.webview.rpc?.send.serverStatusChanged({ status: ServerManager.getStatus() });
  } catch {}
  try {
    win.webview.rpc?.send.servedModelsChanged(Served.getServedModels());
  } catch {}
  try {
    win.webview.rpc?.send.gatewayStatusChanged({ status: Gateway.getGatewayStatus().status });
  } catch {}
  try {
    win.webview.rpc?.send.mediaStatusChanged({ status: getMediaServerStatus() });
  } catch {}
  // 刷新 / HMR 后 webview 的 store 是空的：正在跑的引擎下载要补推一次快照。
  try {
    win.webview.rpc?.send.engineDownloadProgress(EngineProgress.getEngineDownloads());
  } catch {}
  // 激活状态同样要补推：否则刷新后顶栏入口 / 门控退回未激活的默认渲染。
  try {
    const snapshot = getActivationSnapshot();
    win.webview.rpc?.send.activationChanged({
      activated: snapshot.activated,
      status: snapshot.status,
      message: snapshot.message,
    });
  } catch {}
}

export function initTranslationBroadcast(win: BrowserWindowWithRPC) {
  Translate.onTranslationBatchProgress((p) => {
    try {
      win.webview.rpc?.send.translationBatchProgress(p);
    } catch {}
  });
}

export function initMountsBroadcast(win: BrowserWindowWithRPC) {
  FileMount.onMountsChanged(() => {
    try {
      win.webview.rpc?.send.mountsChanged({ mounts: FileMount.listMounts() });
    } catch {}
  });
}

export function initServerBroadcast(win: BrowserWindowWithRPC) {
  ServerManager.onLog((text) => {
    try {
      win.webview.rpc?.send.serverLog({ text });
    } catch {}
  });
  ServerManager.onStatusChange((status) => {
    try {
      win.webview.rpc?.send.serverStatusChanged({ status });
    } catch {}
  });
  // 已启动模型注册表：列表快照 + 每个实例的日志增量（控制台 / 选择器用）。
  Served.onServedModelsChange((snapshot) => {
    try {
      win.webview.rpc?.send.servedModelsChanged(snapshot);
    } catch {}
  });
  Served.onServedModelLog((id, text) => {
    try {
      win.webview.rpc?.send.servedModelLog({ id, text });
    } catch {}
  });
  Chat.onChatChunk((payload) => {
    try {
      win.webview.rpc?.send.chatChunk(payload);
    } catch {}
  });
  Chat.onChatDone((payload) => {
    try {
      win.webview.rpc?.send.chatDone(payload);
    } catch {}
  });
  Chat.onChatStats((payload) => {
    try {
      win.webview.rpc?.send.chatStats(payload);
    } catch {}
  });
  // 助手行一建好就推：界面立刻画出这条消息并开始走秒（见 chatMessageStarted 的说明）。
  Chat.onChatMessageStarted((payload) => {
    try {
      win.webview.rpc?.send.chatMessageStarted(payload);
    } catch {}
  });
  Agent.onAgentEvent((payload) => {
    try {
      win.webview.rpc?.send.agentEvent(payload);
    } catch {}
  });
  // 运行态（开跑 / 收尾）：界面据此显示"还在干活"的进度行与停止按钮，
  // 刷新窗口、切会话、后台起的运行都靠这一条补齐状态。
  Agent.onAgentRunState((payload) => {
    try {
      win.webview.rpc?.send.agentRunState(payload);
    } catch {}
  });
  // Agent 的文本流复用 chat 的 chunk / done / stats 通道，前端无需区分来源。
  Agent.onAgentChunk((payload) => {
    try {
      win.webview.rpc?.send.chatChunk(payload);
    } catch {}
  });
  Agent.onAgentDone((payload) => {
    try {
      win.webview.rpc?.send.chatDone(payload);
    } catch {}
  });
  Agent.onAgentStats((payload) => {
    try {
      win.webview.rpc?.send.chatStats(payload);
    } catch {}
  });
  // 同上：Agent 回合开跑时的"行已建好"也走同一条通道。
  Agent.onAgentMessageStarted((payload) => {
    try {
      win.webview.rpc?.send.chatMessageStarted(payload);
    } catch {}
  });
  // KB 答案归因校验完成（chat / agent 两条链路都从 kb-verify 发出，这里统一转发）：
  // 比回合收尾晚到，前端给对应消息行补徽章。
  KbVerify.onKbVerified((payload) => {
    try {
      win.webview.rpc?.send.chatVerified(payload);
    } catch {}
  });
  // chat 模式的升级建议：规则命中时推一条，前端在输入框上方显示可点击的建议条。
  Agent.onChatUpgradeHint((payload) => {
    try {
      win.webview.rpc?.send.chatUpgradeHint(payload);
    } catch {}
  });
  // Agent 交互：工具授权弹窗、ask_user 提问、待办清单、产出物登记。
  Agent.onAgentPermissionRequest((payload) => {
    try {
      win.webview.rpc?.send.agentPermissionRequest(payload);
    } catch {}
  });
  Agent.onAgentPermissionSettled((payload) => {
    try {
      win.webview.rpc?.send.agentPermissionSettled(payload);
    } catch {}
  });
  Agent.onAgentQuestion((payload) => {
    try {
      win.webview.rpc?.send.agentQuestion(payload);
    } catch {}
  });
  Agent.onAgentQuestionSettled((payload) => {
    try {
      win.webview.rpc?.send.agentQuestionSettled(payload);
    } catch {}
  });
  Agent.onAgentTodos((payload) => {
    try {
      win.webview.rpc?.send.agentTodos(payload);
    } catch {}
  });
  Agent.onAgentGoalChanged((payload) => {
    try {
      // 负载里补上续跑上限：界面要显示 "K/上限"，不该让前端自己去猜这个数。
      win.webview.rpc?.send.agentGoalChanged({
        conversationId: payload.conversationId,
        goal: payload.goal ? { ...payload.goal, maxContinuations: maxGoalContinuations() } : null,
      });
    } catch {}
  });
  Agent.onAgentPlanChanged((payload) => {
    try {
      win.webview.rpc?.send.agentPlanChanged(payload);
    } catch {}
  });
  PlanTasks.onPlanTasksChanged((payload) => {
    try {
      win.webview.rpc?.send.agentPlanTasksChanged(payload);
    } catch {}
  });
  Agent.onAgentArtifact((payload) => {
    try {
      win.webview.rpc?.send.agentArtifact(payload);
    } catch {}
  });
  // 侧边面板的终端：输出与退出事件按会话 id 推给界面。
  onTerminalData((payload) => {
    try {
      win.webview.rpc?.send.terminalData(payload);
    } catch {}
  });
  onTerminalExit((payload) => {
    try {
      win.webview.rpc?.send.terminalExit(payload);
    } catch {}
  });
  // 自动化：计划 / 运行记录变化 → 前端刷新。
  Automations.onAutomationsChanged(() => {
    try {
      win.webview.rpc?.send.automationsChanged({});
    } catch {}
  });
  // 通知中心：后台发生的事推给界面（铃铛未读数）。
  Notifications.onNotification(({ notification }) => {
    try {
      win.webview.rpc?.send.notificationAdded(notification);
    } catch {}
  });
  // 定时巡检：应用起来就按计划跑自动化任务（30 秒一次）。
  Automations.startAutomationScheduler();
  // Agentic Mail：后台轮询 IMAP 收件，新邮件推给前端刷新收件箱。
  MailPoll.startMailPoller();
  MailPoll.onMailReceived((event) => {
    try {
      win.webview.rpc?.send.mailReceived(event);
    } catch {}
  });
  // 知识库：摄取进度 / 删除 / 向量补齐 → 前端刷新列表。
  Knowledge.onKnowledgeChanged((payload) => {
    try {
      win.webview.rpc?.send.knowledgeChanged(payload);
    } catch {}
  });
  // 实时语音通话：把后端会话事件按类型路由到对应的一元消息通道。
  VoiceCall.onVoiceCallEvent((msg: VoiceCallOutgoing) => {
    try {
      switch (msg.type) {
        case "partial":
          win.webview.rpc?.send.voicecallPartial({
            conversationId: msg.conversationId,
            text: msg.text,
          });
          break;
        case "utterance":
          win.webview.rpc?.send.voicecallUtterance({
            conversationId: msg.conversationId,
            messageId: msg.messageId,
            text: msg.text,
          });
          break;
        case "state":
          win.webview.rpc?.send.voicecallState({
            conversationId: msg.conversationId,
            phase: msg.phase,
          });
          break;
        case "audio":
          win.webview.rpc?.send.voicecallAudio({
            conversationId: msg.conversationId,
            wavBase64: msg.wavBase64,
            format: msg.format,
          });
          break;
        case "audioStop":
          win.webview.rpc?.send.voicecallAudioStop({ conversationId: msg.conversationId });
          break;
        case "assistantPartial":
          // 云端助手流式正文：走 chatChunk，前端聊天 store 自动建气泡追加。
          win.webview.rpc?.send.chatChunk({
            conversationId: msg.conversationId,
            messageId: msg.messageId,
            delta: msg.text,
            kind: "content",
          });
          break;
        case "assistantDone":
          win.webview.rpc?.send.chatDone({
            conversationId: msg.conversationId,
            messageId: msg.messageId,
            content: msg.text,
          });
          break;
        case "error":
          win.webview.rpc?.send.voicecallError({
            conversationId: msg.conversationId,
            message: msg.message,
          });
          break;
      }
    } catch (e) {
      logEvent({
        level: "warn",
        source: "app",
        event: "voicecall.broadcast_failed",
        message: `语音通话事件广播到 webview 失败：${e instanceof Error ? e.message : String(e)}`,
      });
    }
  });

  // AI 实时同声传译：把后端事件路由到对应的 webview 消息通道。
  SimulInterpret.onSimulEvent((msg: SimulOutgoing) => {
    try {
      switch (msg.type) {
        case "state":
          win.webview.rpc?.send.simulState({ phase: msg.phase });
          break;
        case "partial":
          win.webview.rpc?.send.simulPartial({ participantId: msg.participantId, text: msg.text });
          break;
        case "utterance":
          win.webview.rpc?.send.simulUtterance({
            participantId: msg.participantId,
            messageId: msg.messageId,
            text: msg.text,
            lang: msg.lang,
          });
          break;
        case "translated":
          win.webview.rpc?.send.simulTranslated({
            participantId: msg.participantId,
            text: msg.text,
          });
          break;
        case "translationPartial":
          win.webview.rpc?.send.simulTranslationPartial({
            participantId: msg.participantId,
            delta: msg.delta,
          });
          break;
        case "translationReplace":
          win.webview.rpc?.send.simulTranslationReplace({
            participantId: msg.participantId,
            text: msg.text,
          });
          break;
        case "aiPartial":
          win.webview.rpc?.send.simulAiPartial({ text: msg.text });
          break;
        case "aiDone":
          win.webview.rpc?.send.simulAiDone({ messageId: msg.messageId, text: msg.text });
          break;
        case "ragEvidence":
          win.webview.rpc?.send.simulRagEvidence({ citations: msg.citations });
          break;
        case "aiTranslated":
          win.webview.rpc?.send.simulAiTranslated({
            participantId: msg.participantId,
            text: msg.text,
          });
          break;
        case "audio":
          win.webview.rpc?.send.simulAudio({
            participantId: msg.participantId,
            wavBase64: msg.wavBase64,
          });
          break;
        case "audioStop":
          win.webview.rpc?.send.simulAudioStop({});
          break;
        case "modelReloading":
          win.webview.rpc?.send.simulModelReloading({ message: msg.message });
          break;
        case "modelReady":
          win.webview.rpc?.send.simulModelReady({});
          break;
        case "error":
          win.webview.rpc?.send.simulError({ message: msg.message });
          break;
        case "pipelineDebug":
          win.webview.rpc?.send.simulPipelineDebug({
            stage: msg.stage,
            event: msg.event,
            data: msg.data,
            ts: msg.ts,
          });
          break;
        case "silence":
          win.webview.rpc?.send.simulSilence({
            participantId: msg.participantId,
            rms: msg.rms,
            threshold: msg.threshold,
          });
          break;
      }
    } catch (e) {
      logEvent({
        level: "warn",
        source: "app",
        event: "simul.broadcast_failed",
        message: `同传事件广播到 webview 失败：${e instanceof Error ? e.message : String(e)}`,
      });
    }
  });
}

export function initModelDownloadBroadcast(win: BrowserWindowWithRPC) {
  downloadManager.onProgress((payload) => {
    try {
      win.webview.rpc?.send.modelDownloadProgress(payload);
    } catch {}
  });
  downloadManager.onTasksChanged(() => {
    try {
      win.webview.rpc?.send.downloadsChanged({ tasks: downloadManager.list() });
    } catch {}
  });
}

/** Solidcraft（CAD 页）安装包下载状态：整体快照推送。 */
export function initSolidcraftDownloadBroadcast(win: BrowserWindowWithRPC) {
  Solidcraft.onSolidcraftDownloadChanged((state) => {
    try {
      win.webview.rpc?.send.solidcraftDownloadChanged({ state });
    } catch {}
  });
}

/** Craft Anything（设置 → MCP 页）CLI 下载状态：整体快照推送。 */
export function initCraftAnythingDownloadBroadcast(win: BrowserWindowWithRPC) {
  CraftAnythingDownload.onCraftAnythingDownloadChanged((state) => {
    try {
      win.webview.rpc?.send.craftAnythingDownloadChanged({ state });
    } catch {}
  });
}

/** Reason Network（设置 → MCP 页）CLI 下载状态：整体快照推送。 */
export function initReasonNetworkDownloadBroadcast(win: BrowserWindowWithRPC) {
  ReasonNetworkDownload.onReasonNetworkDownloadChanged((state) => {
    try {
      win.webview.rpc?.send.reasonNetworkDownloadChanged({ state });
    } catch {}
  });
}

export function initGatewayBroadcast(win: BrowserWindowWithRPC) {
  Gateway.onGatewayStatusChange((status) => {
    try {
      win.webview.rpc?.send.gatewayStatusChanged({ status });
    } catch {}
  });
}

/** 引擎二进制下载进度（llama.cpp / whisper.cpp / audio.cpp），整体快照推送。 */
export function initEngineDownloadBroadcast(win: BrowserWindowWithRPC) {
  EngineProgress.onEngineDownloadsChanged((downloads) => {
    try {
      win.webview.rpc?.send.engineDownloadProgress(downloads);
    } catch {}
  });
}

/** MLX 引擎安装日志（mflux venv 安装过程），实时推送到前端展示。 */
export function initMlxInstallBroadcast(win: BrowserWindowWithRPC) {
  MlxGen.onInstallLog((text) => {
    try {
      win.webview.rpc?.send.mlxInstallLog({ text });
    } catch {}
  });
}

/** MLX 模型权重下载进度，实时推送到前端。 */
export function initMlxModelDownloadBroadcast(win: BrowserWindowWithRPC) {
  MlxGen.onMlxModelProgress((p) => {
    try {
      win.webview.rpc?.send.mlxModelDownloadProgress(p);
    } catch {}
  });
  // 生图阶段事件（启动/加载/生成 n/N）实时推送到前端。
  MlxGen.onMlxGenPhase((p) => {
    try {
      win.webview.rpc?.send.mlxGenPhase(p);
    } catch {}
  });
}

/** Diffusers 引擎安装日志，实时推送到前端。 */
export function initDiffusersInstallBroadcast(win: BrowserWindowWithRPC) {
  DiffusersGen.onInstallLog((text) => {
    try {
      win.webview.rpc?.send.diffusersInstallLog({ text });
    } catch {}
  });
}

/** Diffusers 模型下载进度 + 生图阶段，实时推送到前端。 */
export function initDiffusersModelDownloadBroadcast(win: BrowserWindowWithRPC) {
  DiffusersGen.onDiffusersModelProgress((p) => {
    try {
      win.webview.rpc?.send.diffusersModelDownloadProgress(p);
    } catch {}
  });
  DiffusersGen.onDiffusersGenPhase((p) => {
    try {
      win.webview.rpc?.send.diffusersGenPhase(p);
    } catch {}
  });
}

/** Pixelle-Video 引擎安装日志 + 阶段事件，实时推送到前端。 */
export function initPixelleBroadcast(win: BrowserWindowWithRPC) {
  Pixelle.onPixelleInstallLog((text) => {
    try {
      win.webview.rpc?.send.pixelleInstallLog({ text });
    } catch {}
  });
  Pixelle.onPixellePhase((phase, message) => {
    try {
      win.webview.rpc?.send.pixellePhase({ phase, message });
    } catch {}
  });
}

/** Agent 生图前的「需要用户介入」弹窗：推给界面，用户确认后走 RPC resolveMediaSetup 回传。 */
export function initMediaSetupBroadcast(win: BrowserWindowWithRPC) {
  MediaSetup.onMediaSetup((payload) => {
    try {
      win.webview.rpc?.send.mediaSetup(payload);
    } catch {}
  });
}

/** PaddleOCR 引擎安装日志 / 阶段 / 模型下载进度，实时推送到前端。 */
export function initPpOcrBroadcast(win: BrowserWindowWithRPC) {
  PpOcr.onPpOcrInstallLog((text) => {
    try {
      win.webview.rpc?.send.ppOcrInstallLog({ text });
    } catch {}
  });
  PpOcr.onPpOcrPhase((phase, message) => {
    try {
      win.webview.rpc?.send.ppOcrPhase({ phase, message });
    } catch {}
  });
  PpOcr.onPpOcrModelProgress((p) => {
    try {
      win.webview.rpc?.send.ppOcrModelProgress(p);
    } catch {}
  });
}

/** JEV 引擎阶段事件（安装/下载/加载），实时推送到前端。 */
export function initJevBroadcast(win: BrowserWindowWithRPC) {
  Jev.onJevPhase((p) => {
    const message = "message" in p ? (p.message ?? "") : "";
    try {
      win.webview.rpc?.send.jevPhase({ phase: p.phase, message });
    } catch {}
  });
}

/** Tesseract 引擎一键安装日志，实时推送到前端。 */
export function initTessInstallBroadcast(win: BrowserWindowWithRPC) {
  Ocr.onTesseractInstallLog((text) => {
    try {
      win.webview.rpc?.send.tesseractInstallLog({ text });
    } catch {}
  });
}

/** vLLM 引擎一键安装日志，实时推送到前端。 */
export function initVllmInstallBroadcast(win: BrowserWindowWithRPC) {
  VllmInstall.onVllmInstallLog((text) => {
    try {
      win.webview.rpc?.send.vllmInstallLog({ text });
    } catch {}
  });
}

/** SGLang 引擎一键安装日志，实时推送到前端。 */
export function initSglangInstallBroadcast(win: BrowserWindowWithRPC) {
  SglangInstall.onSglangInstallLog((text) => {
    try {
      win.webview.rpc?.send.sglangInstallLog({ text });
    } catch {}
  });
}

/** 闲时自进化（RSI）状态变化，实时推送到前端。 */
export function initEvolutionBroadcast(win: BrowserWindowWithRPC) {
  onEvolutionState((state) => {
    try {
      win.webview.rpc?.send.agentEvolutionChanged({ state, recent: recentRuns(10) });
    } catch {}
  });
}

/** Skills 安装进度 + 中央库变更，实时推送到前端。 */
export function initSkillsBroadcast(win: BrowserWindowWithRPC) {
  Skills.onInstallProgressForRpc((p) => {
    try {
      win.webview.rpc?.send.skillsInstallProgress(p);
    } catch {}
  });
  Skills.onCentralChanged(() => {
    try {
      win.webview.rpc?.send.skillsChanged({});
    } catch {}
  });
}

let ttsModelDownloadSink:
  | ((event: {
      repo: string;
      fileName: string;
      progress: { received: number; total: number | null; percent: number | null };
    }) => void)
  | null = null;

/** TTS 模型目录（tts-models.ts）的下载进度，复用 modelDownloadProgress 通道。 */
export function initTTSModelDownloadBroadcast(win: BrowserWindowWithRPC) {
  ttsModelDownloadSink = (payload) => {
    try {
      win.webview.rpc?.send.modelDownloadProgress(payload);
    } catch {}
  };
}


