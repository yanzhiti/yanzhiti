import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 全功能 1000 轮模拟用户测试（用户原话：「从前端模拟用户反复测试所有功能1000轮，修复，再继续」）。
 *
 * 做法：把应用里**每一个功能面**（整 App 主布局 / 14 个主页面 / 设置各标签页 /
 * Agent 窗口及右面板全家桶（产物/文件/审查/终端/浏览器/目标/待办/队列/状态/完成面板）/
 * 行内交互卡（权限/提问）/ 回退对话框 / 知识库 5 个 Tab / Skills 6 个 Tab /
 * OCR 3 引擎 / 语音三件套 / 翻译双模 / 引擎安装 / 首次引导双流程 /
 * 文档视图 / 控制台 …，共 65 个）逐个挂载，随机执行真实用户动作
 * （点按钮/切 Tab/输入框打字/回车/Esc 关弹窗），每轮检测四类缺陷：
 *   1. act() 期间抛异常（渲染/effect/事件处理器崩溃）
 *   2. 界面漏出 i18n 裸 key（settings.xxx.title 这类未翻译文本）
 *   3. 界面出现 undefined / NaN / [object Object] 脏值
 *   4. React 列表缺 key 警告
 *
 * 轮次用种子化 PRNG（mulberry32）驱动，同一 seed 完全可复现；
 * ROUNDS 环境变量可缩放轮数（默认 1000），ROUNDS_SEED 可换 seed。
 *
 * RPC 走 Proxy 兜底（未知方法返回安全默认值），与 screens/settings 两份
 * simulated-user 测试同一套思路：真正的信号是崩溃与脏值，不是"某个方法没 mock"。
 */

const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "location",
  "history",
  "localStorage",
  "sessionStorage",
  "HTMLElement",
  "HTMLDivElement",
  "HTMLButtonElement",
  "HTMLInputElement",
  "HTMLTextAreaElement",
  "HTMLSelectElement",
  "Element",
  "Node",
  "Text",
  "DocumentFragment",
  "SVGElement",
  "DOMRect",
  "CustomElementRegistry",
  "Event",
  "CustomEvent",
  "MouseEvent",
  "PointerEvent",
  "KeyboardEvent",
  "FocusEvent",
  "InputEvent",
  "MutationObserver",
  "ResizeObserver",
  "NodeFilter",
  "requestAnimationFrame",
  "cancelAnimationFrame",
  "getComputedStyle",
  "matchMedia",
] as const;
const savedGlobals = new Map<string, unknown>();
for (const key of DOM_GLOBALS) {
  const value = (dom as unknown as Record<string, unknown>)[key];
  if (value === undefined) continue;
  savedGlobals.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = value;
}
(globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

// happy-dom 缺 Radix 组件要用的几个指针/滚动 API，补上空实现（测试环境适配，非产品逻辑）。
{
  const ElProto = (globalThis as unknown as { Element?: { prototype: Record<string, unknown> } })
    .Element?.prototype;
  if (ElProto) {
    if (typeof ElProto.hasPointerCapture !== "function") {
      ElProto.hasPointerCapture = () => false;
      ElProto.setPointerCapture = () => {};
      ElProto.releasePointerCapture = () => {};
    }
    if (typeof ElProto.scrollIntoView !== "function") ElProto.scrollIntoView = () => {};
  }
}

/** 递归"安全值"：既能当空数组用（length/map/迭代），也能继续取属性，避免 undefined.map() 崩。 */
function magic(): unknown {
  const fn = function () {} as unknown as Record<string, unknown>;
  return new Proxy(fn, {
    get(_t, prop) {
      if (prop === Symbol.iterator) return function* () {};
      if (prop === "then") return undefined; // 不被当成 promise
      if (prop === "length") return 0;
      if (prop === "map" || prop === "filter" || prop === "slice") return () => [];
      if (prop === "find" || prop === "some" || prop === "every") return () => undefined;
      if (prop === "toString") return () => "";
      if (prop === Symbol.toPrimitive) return () => 0;
      if (prop === "valueOf") return () => 0;
      if (typeof prop === "symbol") return undefined;
      return magic();
    },
    apply() {
      return magic();
    },
  });
}

/** 未知 RPC 方法的兜底响应：常见集合给空数组，其余继续安全取值。 */
const RESPONSE_DEFAULTS: Record<string, unknown> = {
  ok: true,
  settings: {},
  models: [],
  items: [],
  list: [],
  data: [],
  documents: [],
  skills: [],
  sessions: [],
  messages: [],
  providers: [],
  servers: [],
  backups: [],
  rows: [],
  entries: [],
  results: [],
  total: 0,
  hasMore: false,
  status: "stopped",
  system: { loadAvg: [0, 0, 0], totalMem: 16e9, freeMem: 8e9, disk: { total: 1e12, free: 5e11 } },
};
const fallbackResponse = new Proxy(RESPONSE_DEFAULTS, {
  get(t, prop) {
    if (prop in t) return t[prop as string];
    return magic();
  },
});

mock.module("@lib/rpc", () => {
  const explicit: Record<string, unknown> = {
    getSettings: async () => ({ settings: {} }),
    getServerStats: async () => ({
      sessionStartedAt: Date.now(),
      serverStartedAt: 0,
      prefillTokens: 0,
      generationTokens: 0,
      requests: 0,
      prefillTokensPerSec: 0,
      generationTokensPerSec: 0,
      activeModels: [],
      system: {
        loadAvg: [0, 0, 0],
        totalMem: 16e9,
        freeMem: 8e9,
        disk: { total: 1e12, free: 5e11 },
      },
      modelsSize: 0,
      gpus: [],
    }),
    getServerStatus: async () => ({ status: "stopped" as const }),
    listServedModels: async () => ({ models: [] }),
    updateSettings: async () => ({ settings: {} }),
    getProxyStatus: async () => ({
      mode: "system" as const,
      url: "",
      source: "none" as const,
      allowLocalNetwork: true,
      systemUrl: "",
      pacUrl: null,
      exceptions: [],
    }),
    testProxy: async () => ({ ok: true, url: "", source: "none" }),
  };
  return {
    rpcClient: new Proxy(explicit, {
      get(t, prop) {
        if (typeof prop !== "string") return undefined;
        if (prop in t) return t[prop];
        return async () => fallbackResponse;
      },
    }),
  };
});

mock.module("@lib/command-client", () => ({
  commandRpc: async () => ({ ok: true }),
  // 组织管理界面会拉一次配置（跨机连接地址 / 身份）；假模块里给空值即可。
  refreshCommandServerConfig: async () => null,
  getCommandServerConfig: () => null,
  // TLS 开关/信任证书走主进程 RPC；假模块里一律"没做成"，界面只弹提示。
  mainCommandRpc: async () => null,
  // 测试里重置配置缓存的钩子（真实模块有，替身不能缺 —— mock.module 是整体替换）。
  __setCommandServerConfigForTest: () => {},
  // 成员模式下订阅任务变更广播；假模块给一条永不触发的订阅。
  signaling: {
    connect() {},
    reconnect() {},
    onMessage() {
      return () => {};
    },
    join() {
      return "";
    },
    send() {},
    leaveRoom() {},
    close() {},
    isOpen() {
      return false;
    },
  },
  SignalingClient: class {
    connected = false;
    myPeerId = "";
    onMessage() {
      return () => {};
    }
    connect() {}
    join() {}
    leaveRoom() {}
    send() {}
    close() {}
  },
  SCREEN_STREAM_PEER: "screen-stream",
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { useRouter } = await import("@stores/router");
const { useAppStore } = await import("@stores/app");
const { useKbStore } = await import("@stores/kb");
const { useSkillsStore } = await import("@stores/skills");
const { useOcrStore } = await import("@stores/ocr");
const { useAgentStore } = await import("@stores/agent");
const { useUILang } = await import("@stores/ui-lang");

afterAll(() => {
  console.error = origConsoleError;
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
  // 每轮随机切换 UI 语言（zh/en）只为本测试的覆盖服务 —— mock.module / zustand
  // store 是进程级共享的，不恢复会把 en 泄漏给之后按 zh 断言的测试文件
  //（message / timeline 等一整族失败就是这么来的）。
  useUILang.setState({ lang: "zh" });
});

// ---------------------------------------------------------------------------
// 控制台捕获：React 的 key 警告/渲染错误都走 console.error
// ---------------------------------------------------------------------------
let currentSurface = "(init)";
const origConsoleError = console.error;
console.error = (...args: unknown[]) => {
  const line = args.map((a) => (typeof a === "string" ? a : String(a))).join(" ");
  if (/unique "key" prop/.test(line)) {
    keyWarnings.push(`[${currentSurface}] React key 警告: ${line.slice(0, 160)}`);
  }
  origConsoleError(...args);
};
const keyWarnings: string[] = [];

// ---------------------------------------------------------------------------
// 检测正则（与 screens/settings simulated-user 保持一致）
// ---------------------------------------------------------------------------
const I18N_KEY_RE =
  /\b(?:settings|kb|agent|skills|memory|models|gateway|market|usage|backup|proxy|common|ui|chat|voice|video|image|translate|prompt|automations|dashboard|terminal|menu|dialog|error)\.[a-zA-Z][a-zA-Z0-9]*(?:\.[a-zA-Z][a-zA-Z0-9]*)+\b/;
const DIRTY_RE = /\b(?:undefined|NaN|\[object Object\])\b/;

// ---------------------------------------------------------------------------
// PRNG（可复现）
// ---------------------------------------------------------------------------
function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const SEED = Number(process.env.ROUNDS_SEED ?? 20261013);
const ROUNDS = Math.max(1, Number(process.env.ROUNDS ?? 1000));
const rnd = mulberry32(SEED);

// ---------------------------------------------------------------------------
// 功能面清单：每个名字 → 动态导入 + 组件 + 需要的 props
// ---------------------------------------------------------------------------
const FAKE_KB = {
  id: 1,
  name: "模拟知识库",
  description: "1000轮模拟用户测试用的假库",
  embeddingModel: "text-embedding-3-small",
  embeddingBase: "https://api.example.com/v1",
  embeddingApiKey: "sk-fake",
  embeddingDim: 1536,
  rerankModel: "BAAI/bge-reranker-v2-m3",
  rerankBase: "https://api.example.com/v1",
  rerankApiKey: "sk-fake",
  chunkSize: 512,
  chunkOverlap: 64,
  topK: 8,
  minScore: 0.2,
  expandNeighbors: true,
  mcpExposed: false,
  docCount: 3,
  chunkCount: 120,
  embeddedCount: 100,
  createdAt: 1728000000000,
  updatedAt: 1728000000000,
};

type Surface = {
  name: string;
  load: () => Promise<unknown>;
  props?: Record<string, unknown>;
  /** 挂载前的额外 store 预处理（右面板这类依赖全局状态的界面用）。 */
  before?: () => void;
};

/** AgentEventRow 与 src/bun/agent.ts 保持一致（仅类型引用，运行时零依赖）。 */
type AgentEventRow = import("../../bun/agent").AgentEventRow;

/** 构造一条假事件行，供行内交互卡（权限卡/提问卡）挂载用。 */
function fakeEvent(args: unknown): AgentEventRow {
  return {
    id: Math.floor(rnd() * 1_000_000) + 1,
    conversationId: 1,
    messageId: 1,
    kind: "status",
    toolName: "bash",
    args: JSON.stringify(args),
    output: null,
    isError: 0,
    subagentId: null,
    toolCallId: null,
    createdAt: Date.now(),
  };
}

/** 权限确认卡的 ask 事件（字段见 bun/permissions.ts 的 PermissionRequest）。 */
const PERMISSION_ASK_EVENT = fakeEvent({
  id: "perm-sim-1",
  permission: "bash",
  pattern: "ls -la",
  title: "运行 shell 命令",
  detail: { command: "ls -la", cwd: "/tmp" },
  always: ["bash"],
  tool: "bash",
});

/** 提问卡的 ask 事件（字段见 bun/agent-interactions.ts 的 QuestionPrompt）。 */
const QUESTION_ASK_EVENT = fakeEvent({
  id: "question-sim-1",
  questions: [
    {
      question: "要继续执行吗？",
      header: "确认",
      options: [{ label: "继续" }, { label: "取消" }],
    },
  ],
});

/** 停靠版授权卡的数据（主进程推来的 PendingPermission）。 */
const PERMISSION_PENDING = {
  id: "perm-sim-1",
  permission: "bash",
  pattern: "ls -la",
  title: "运行 shell 命令",
  detail: { command: "ls -la", cwd: "/tmp" },
  always: ["bash"],
  toolName: "bash",
  argsPreview: "ls -la",
  conversationId: 1,
  messageId: null,
  createdAt: 0,
  expiresAt: Number.MAX_SAFE_INTEGER,
};

/** 停靠版提问卡的数据（主进程推来的 PendingQuestion）。 */
const QUESTION_PENDING = {
  id: "question-sim-1",
  conversationId: 1,
  messageId: null,
  questions: [
    {
      question: "要继续执行吗？",
      header: "确认",
      options: [{ label: "继续" }, { label: "取消" }],
    },
  ],
  createdAt: 0,
};

const SURFACES: Surface[] = [
  { name: "MainLayout(整App)", load: async () => (await import("./main-layout")).MainLayout },
  { name: "AgentWindow", load: async () => (await import("./agent-screen")).AgentWindow },
  {
    name: "SettingsScreen(设置)",
    load: async () => (await import("./main-layout/settings")).SettingsScreen,
  },
  { name: "KbScreen(知识库)", load: async () => (await import("./kb")).KbScreen },
  { name: "KbSidebar(库列表)", load: async () => (await import("./kb/sidebar")).KbSidebar },
  {
    name: "KbDocsTab(文档)",
    load: async () => (await import("./kb/docs-tab")).KbDocsTab,
    props: { kb: FAKE_KB },
  },
  {
    name: "KbRecallTab(召回)",
    load: async () => (await import("./kb/recall-tab")).KbRecallTab,
    props: { kb: FAKE_KB },
  },
  {
    name: "KbAccessTab(访问)",
    load: async () => (await import("./kb/access-tab")).KbAccessTab,
    props: { kb: FAKE_KB },
  },
  {
    name: "KbGovernanceTab(治理)",
    load: async () => (await import("./kb/governance-tab")).KbGovernanceTab,
    props: { kb: FAKE_KB },
  },
  {
    name: "KbSettingsTab(库设置)",
    load: async () => (await import("./kb/settings-tab")).KbSettingsTab,
    props: { kb: FAKE_KB },
  },
  { name: "SkillsScreen(技能)", load: async () => (await import("./skills")).SkillsScreen },
  {
    name: "SkillsMarketTab(市场)",
    load: async () => (await import("./skills/market-tab")).MarketTab,
  },
  {
    name: "SkillsMyTab(我的)",
    load: async () => (await import("./skills/my-skills-tab")).MySkillsTab,
  },
  {
    name: "SkillsPresetsTab(预设)",
    load: async () => (await import("./skills/presets-tab")).PresetsTab,
  },
  {
    name: "SkillsProjectsTab(项目)",
    load: async () => (await import("./skills/projects-tab")).ProjectsTab,
  },
  { name: "SkillsToolsTab(工具)", load: async () => (await import("./skills/tools-tab")).ToolsTab },
  {
    name: "SkillsBackupTab(备份)",
    load: async () => (await import("./skills/backup-tab")).BackupTab,
  },
  { name: "OcrScreen(OCR)", load: async () => (await import("./ocr")).OcrScreen },
  {
    name: "TesseractTab",
    load: async () => (await import("./ocr/tesseract-tab")).TesseractTab,
    props: { image: null, onImageChange: () => {} },
  },
  {
    name: "PaddleOcrTab",
    load: async () => (await import("./ocr/paddleocr-tab")).PaddleOcrTab,
    props: { image: null, onImageChange: () => {} },
  },
  {
    name: "VlmOcrTab",
    load: async () => (await import("./ocr/vlm-tab")).VlmTab,
    props: { image: null, onImageChange: () => {} },
  },
  {
    name: "VoiceCallWindow(实时对话)",
    load: async () => (await import("./voice-call-screen")).VoiceCallWindow,
  },
  { name: "VoiceScreen(语音)", load: async () => (await import("./voice-screen")).VoiceScreen },
  {
    name: "LiveTranslateTab(同传)",
    load: async () => (await import("./live-translate")).LiveTranslateTab,
  },
  {
    name: "TranslateScreen(翻译)",
    load: async () => (await import("./translate-screen")).TranslateScreen,
  },
  { name: "ImageScreen(图片)", load: async () => (await import("./image-screen")).ImageScreen },
  { name: "VideoScreen(视频)", load: async () => (await import("./video-screen")).VideoScreen },
  { name: "MemoryScreen(记忆)", load: async () => (await import("./memory-screen")).MemoryScreen },
  {
    name: "GatewayScreen(网关)",
    load: async () => (await import("./gateway-screen")).GatewayScreen,
  },
  {
    name: "ModelsScreen(模型)",
    load: async () => (await import("./models-screen")).ModelsScreen,
    props: { onOpenDetail: () => {} },
  },
  {
    name: "LocalModelsScreen(本地模型)",
    load: async () => (await import("./local-models-screen")).LocalModelsScreen,
  },
  {
    name: "MarketScreen(模型市集)",
    load: async () => (await import("./market-screen")).MarketScreen,
  },
  {
    name: "ModelDetailScreen(模型详情)",
    load: async () => (await import("./model-detail")).ModelDetailScreen,
  },
  {
    name: "DashboardScreen(仪表盘)",
    load: async () => (await import("./dashboard-screen")).DashboardScreen,
  },
  {
    name: "BenchmarkScreen(基准)",
    load: async () => (await import("./benchmark-screen")).BenchmarkScreen,
  },
  { name: "UsageScreen(用量)", load: async () => (await import("./usage-screen")).UsageScreen },
  {
    name: "PromptScreen(提示词)",
    load: async () => (await import("./prompt-screen")).PromptScreen,
  },
  {
    name: "AutomationsScreen(自动化)",
    load: async () => (await import("./automations-screen")).AutomationsScreen,
  },
  {
    name: "DocumentView(文档视图)",
    load: async () => (await import("./main-layout/document-view")).DocumentView,
    props: { id: 1 },
  },
  {
    name: "ConsoleScreen(控制台)",
    load: async () => (await import("./main-layout/console-screen")).ConsoleScreen,
  },
  {
    name: "SetupScreen(首次引导)",
    load: async () => (await import("./setup-screen")).SetupScreen,
    props: { onComplete: () => {} },
  },
  {
    name: "SettingsGeneralTab",
    load: async () => (await import("./main-layout/general-tab")).GeneralTab,
    props: { form: {}, updateField: () => {} },
  },
  {
    name: "SettingsWebSearchTab",
    load: async () => (await import("./main-layout/web-search-tab")).WebSearchTab,
    props: { form: {}, updateField: () => {} },
  },
  {
    name: "SettingsAgentCapsTab",
    load: async () => (await import("./main-layout/agent-caps-tab")).AgentCapsTab,
  },
  { name: "SettingsMcpTab", load: async () => (await import("./main-layout/mcp-tab")).McpTab },
  {
    name: "SettingsPermissionsTab",
    load: async () => (await import("./main-layout/permissions-tab")).PermissionsTab,
  },
  { name: "SettingsCliTab", load: async () => (await import("./main-layout/cli-tab")).CliTab },
  {
    name: "SettingsBackupTab",
    load: async () => (await import("./main-layout/backup-tab")).BackupTab,
  },
  // ---- 覆盖率补缺（第二轮）：Agent 右面板全家桶 / 行内交互卡 / 引擎安装 / 引导双流程 ----
  {
    name: "AgentRightPanel(右面板)",
    load: async () => (await import("./agent/right-panel")).AgentRightPanel,
    props: { conversationId: 1 },
    before: () => {
      // 预置全部 8 种页签，随机点击页签胶囊即可逐个渲染各页内容。
      // 两个预览页签刻意用「查无此物」的 id 与空 rootId：走 noPreview 空态分支，
      // 避免 mock 数据（magic 代理）经 formatSize/text 渲染出 NaN 脏值造成假阳性。
      useAgentStore.setState({
        panelOpen: true,
        panelTabs: [
          { kind: "artifacts" },
          { kind: "stats" },
          { kind: "review" },
          { kind: "files" },
          { kind: "terminal" },
          { kind: "browser" },
          { kind: "artifact", artifactId: 999 },
          { kind: "workspace-file", path: "README.md", name: "README.md", rootId: "" },
        ],
        activeTabIndex: 0,
        addMenuOpen: false,
      });
    },
  },
  {
    name: "AgentArtifactsTab(产物)",
    load: async () => (await import("./agent/artifacts-tab")).ArtifactsTab,
  },
  {
    name: "AgentFilesTab(工作区文件)",
    load: async () => (await import("./agent/artifacts-tab")).FilesTab,
  },
  {
    name: "AgentBrowserTab(浏览器)",
    load: async () => (await import("./agent/browser-tab")).BrowserTab,
    props: { url: "http://localhost:5173/", onChange: () => {} },
  },
  {
    name: "AgentReviewTab(审查)",
    load: async () => (await import("./agent/review-tab")).ReviewTab,
  },
  {
    name: "AgentTerminalTab(终端)",
    load: async () => (await import("./agent/terminal-tab")).TerminalTab,
  },
  {
    name: "AgentGoalPanel(目标)",
    load: async () => (await import("./agent/goal-panel")).AgentGoalPanel,
    props: { conversationId: 1 },
  },
  {
    name: "AgentTodoPanel(待办)",
    load: async () => (await import("./agent/todo-panel")).AgentTodoPanel,
  },
  {
    name: "AgentQueuePanel(队列)",
    load: async () => (await import("./agent/queue-panel")).AgentQueuePanel,
    props: { conversationId: 1 },
  },
  {
    name: "AgentStatusPanel(会话状态)",
    load: async () => (await import("./agent/session-status-panel")).SessionStatusPanel,
    props: { conversationId: 1 },
  },
  {
    name: "AgentCompletionPanel(完成面板)",
    load: async () => (await import("./agent/completion-panel")).AgentCompletionPanel,
  },
  {
    name: "RevertTurnDialog(回退对话框)",
    load: async () => (await import("./agent/revert-dialog")).RevertTurnDialog,
    props: { open: true, onOpenChange: () => {}, snapshotId: "snap-sim-1", label: "第 1 轮" },
  },
  {
    name: "InlinePermissionCard(权限卡)",
    load: async () => (await import("./agent/inline-interactions")).InlinePermissionCard,
    props: { askEvent: PERMISSION_ASK_EVENT },
  },
  {
    name: "InlineQuestionCard(提问卡)",
    load: async () => (await import("./agent/inline-interactions")).InlineQuestionCard,
    props: { askEvent: QUESTION_ASK_EVENT },
  },
  {
    // 待审批卡现在停靠在输入框上方（AgentApprovalDock）：随机轮次同样压它。
    name: "PermissionPendingCard(授权卡-底部停靠)",
    load: async () => (await import("./agent/inline-interactions")).PermissionPendingCard,
    props: { ask: PERMISSION_PENDING },
  },
  {
    name: "QuestionPendingCard(提问卡-底部停靠)",
    load: async () => (await import("./agent/inline-interactions")).QuestionPendingCard,
    props: { pending: QUESTION_PENDING },
  },
  {
    name: "LlamaEngineInstall(引擎安装)",
    load: async () => (await import("./local-engines/engine-install")).LlamaEngineInstall,
  },
  {
    name: "SetupLocalFlow(引导-本地)",
    load: async () => (await import("./setup-screen/local-flow")).LocalFlow,
    props: { onComplete: () => {}, onSwitchToRemote: () => {} },
  },
  {
    name: "SetupRemoteFlow(引导-远程)",
    load: async () => (await import("./setup-screen/remote-flow")).RemoteFlow,
    props: { onComplete: () => {}, onSwitchToLocal: () => {} },
  },
];

// 打乱顺序（MainLayout 固定第一个，最早暴露整 App 级问题），之后按轮次轮转，保证覆盖均匀。
const shuffled = SURFACES.slice(1);
for (let i = shuffled.length - 1; i > 0; i--) {
  const j = Math.floor(rnd() * (i + 1));
  const a = shuffled[i] as Surface;
  const b = shuffled[j] as Surface;
  shuffled[i] = b;
  shuffled[j] = a;
}
const schedule = [SURFACES[0], ...shuffled];

// ---------------------------------------------------------------------------
// 交互原语
// ---------------------------------------------------------------------------
const TYPE_TEXTS = [
  "",
  " ",
  "模拟用户输入",
  "test-input-123",
  "你好，世界！",
  "🚀🎉🌍",
  "a".repeat(300),
  "<script>alert(1)</script>",
  "0",
  "-1",
  "999999999999",
  "SELECT 1;--",
  "  padded  ",
  "line1\nline2",
];

function pick<T>(arr: T[], rand: () => number): T | undefined {
  if (arr.length === 0) return undefined;
  return arr[Math.floor(rand() * arr.length)];
}

/** 当前可点的控件（按钮/Tab/开关/下拉/单选/复选框）。 */
function clickableElements(): HTMLElement[] {
  const sel =
    'button, [role="tab"], [role="switch"], [role="combobox"], [role="option"], [role="radio"], [role="checkbox"], [data-slot="switch"]';
  return ([...document.querySelectorAll(sel)] as HTMLElement[]).filter((el) => {
    const e = el as HTMLElement & { disabled?: boolean };
    if (e.disabled) return false;
    if (el.getAttribute("aria-hidden") === "true") return false;
    if (el.closest('[aria-hidden="true"]')) return false;
    return true;
  });
}

/** 可输入的控件（排除文件/勾选/按钮型/滑杆/取色器）。 */
function typeableElements(): Array<HTMLInputElement & HTMLTextAreaElement> {
  const sel =
    'input:not([type="file"]):not([type="checkbox"]):not([type="radio"]):not([type="submit"]):not([type="button"]):not([type="range"]):not([type="color"]):not([type="hidden"]), textarea';
  return [...document.querySelectorAll(sel)] as Array<HTMLInputElement & HTMLTextAreaElement>;
}

/** React 受控输入必须走原型上的原生 setter 才会进 state。 */
function setNativeValue(el: HTMLInputElement & HTMLTextAreaElement, value: string): void {
  const proto =
    el.tagName === "TEXTAREA"
      ? (globalThis as unknown as { HTMLTextAreaElement: { prototype: unknown } })
          .HTMLTextAreaElement.prototype
      : (globalThis as unknown as { HTMLInputElement: { prototype: unknown } }).HTMLInputElement
          .prototype;
  const desc = Object.getOwnPropertyDescriptor(proto as object, "value");
  if (desc?.set) (desc.set as (v: string) => void).call(el, value);
  else el.value = value;
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

async function flush(times = 3): Promise<void> {
  for (let i = 0; i < times; i++) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

/** 每轮前把路由/应用/Tab/语言状态复位，保证轮与轮之间独立。
 *  语言每轮随机中/英：真实会话里用户会切语言，且设置里选了就存下来，
 *  逐轮随机相当于覆盖「不同用户的语言偏好」，中英词典 completeness 都测到。 */
function resetStores(): void {
  useRouter.setState({ route: { path: "chat" } });
  useAppStore.setState({ activeApp: "agent" });
  useKbStore.setState({ tab: "docs", selectedKbId: null });
  useSkillsStore.setState({ section: "market" });
  useOcrStore.setState({ tab: "extract" });
  useAgentStore.setState({ subView: "chat" });
  useUILang.setState({ lang: rnd() < 0.5 ? "zh" : "en" });
}

// ---------------------------------------------------------------------------
// 轮次执行
// ---------------------------------------------------------------------------
type RoundCtx = { problems: string[]; seen: Map<string, number> };

function addProblem(ctx: RoundCtx, msg: string): void {
  const key = msg.slice(0, 120);
  const n = (ctx.seen.get(key) ?? 0) + 1;
  ctx.seen.set(key, n);
  if (n <= 3) ctx.problems.push(n > 1 ? `${msg} (第${n}次)` : msg);
}

/** 错误信息带堆栈前几帧，方便直接定位到崩的组件/文件。 */
function errText(err: unknown): string {
  if (err instanceof Error) {
    const stack = (err.stack ?? "").split("\n").slice(0, 4).join(" | ");
    return `${err.message}${stack ? ` @ ${stack}` : ""}`.slice(0, 400);
  }
  return String(err).slice(0, 400);
}

function checkText(ctx: RoundCtx, phase: string): void {
  // 逐文本节点检测，不能用 body.textContent：相邻元素的文本会被拼在一起
  // （实测英文界面 "…changing server settings." + "llama.cpp (CPU/GPU…)"
  //  被拼成 "settings.llama.cpp" 造成假阳性），而真正的裸 key 一定完整落在
  // 单个文本节点里。
  const texts: string[] = [];
  eachTextNode(document.body, (s) => texts.push(s));
  for (const text of texts) {
    const keyHit = text.match(I18N_KEY_RE);
    if (keyHit) {
      const at = text.indexOf(keyHit[0]);
      const around = text
        .slice(Math.max(0, at - 30), at + keyHit[0].length + 30)
        .replace(/\s+/g, " ");
      addProblem(
        ctx,
        `[${currentSurface}] ${phase} 漏出 i18n 裸 key: ${keyHit[0]} | 上下文: …${around}…`,
      );
    }
    const dirtyHit = text.match(DIRTY_RE);
    if (dirtyHit) {
      const at = text.indexOf(dirtyHit[0]);
      const around = text
        .slice(Math.max(0, at - 30), at + dirtyHit[0].length + 30)
        .replace(/\s+/g, " ");
      addProblem(
        ctx,
        `[${currentSurface}] ${phase} 渲染脏值: ${dirtyHit[0]} | 上下文: …${around}…`,
      );
    }
  }
}

/** 深度优先遍历所有文本节点（nodeType 3）。 */
function eachTextNode(node: Node, cb: (s: string) => void): void {
  if (node.nodeType === 3) {
    const s = node.textContent ?? "";
    if (s.trim()) cb(s);
    return;
  }
  for (const child of Array.from(node.childNodes)) eachTextNode(child, cb);
}

async function runRound(surface: Surface, ctx: RoundCtx): Promise<void> {
  currentSurface = surface.name;
  resetStores();
  surface.before?.();
  // 记录本轮动作序列，出问题时一起打印，保证可复现
  const actions: string[] = [];
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);

  let Comp: unknown;
  try {
    Comp = await surface.load();
  } catch (err) {
    addProblem(ctx, `[${surface.name}] 组件导入失败: ${String(err).slice(0, 300)}`);
    container.remove();
    return;
  }

  try {
    await act(async () => {
      root.render(
        createElement(
          QueryClientProvider,
          { client },
          createElement(Comp as never, (surface.props ?? {}) as never),
        ),
      );
    });
    await flush();
  } catch (err) {
    addProblem(ctx, `[${surface.name}] 挂载即抛异常: ${errText(err)}`);
  }
  checkText(ctx, "挂载后");

  // 2~7 个随机用户动作
  const actionCount = 2 + Math.floor(rnd() * 6);
  for (let i = 0; i < actionCount; i++) {
    const roll = rnd();
    try {
      if (roll < 0.55) {
        const el = pick(clickableElements(), rnd);
        if (el) {
          const label = (el.textContent ?? "").trim().slice(0, 16);
          const aria = el.getAttribute("aria-label");
          actions.push(
            `click ${el.tagName}${label ? `("${label}")` : ""}${aria ? `[aria=${aria}]` : ""}`,
          );
          await act(async () => {
            el.click();
          });
        }
      } else if (roll < 0.82) {
        const el = pick(typeableElements(), rnd);
        if (el) {
          const value = pick(TYPE_TEXTS, rnd) ?? "";
          actions.push(`type ${el.tagName} <- "${value.slice(0, 12)}"`);
          await act(async () => {
            setNativeValue(el, value);
          });
        }
      } else if (roll < 0.91) {
        actions.push("escape");
        await act(async () => {
          const target = (document.activeElement as HTMLElement | null) ?? document.body;
          target.dispatchEvent(
            new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }),
          );
          document.dispatchEvent(
            new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }),
          );
        });
      } else {
        const el = pick(typeableElements(), rnd);
        if (el) {
          actions.push(`enter ${el.tagName}`);
          await act(async () => {
            el.dispatchEvent(
              new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }),
            );
          });
        }
      }
      await flush(1);
    } catch (err) {
      addProblem(
        ctx,
        `[${surface.name}] 第${i + 1}个交互抛异常: ${errText(err)} | 动作序列: ${actions.join(" -> ")}`,
      );
    }
  }
  await flush();
  checkText(ctx, "交互后");

  try {
    await act(async () => {
      root.unmount();
    });
  } catch (err) {
    addProblem(
      ctx,
      `[${surface.name}] 卸载抛异常: ${errText(err)} | 动作序列: ${actions.join(" -> ")}`,
    );
  }
  container.remove();
  document.body.innerHTML = "";
}

// ---------------------------------------------------------------------------
// 主测试：1000 轮分 10 块跑（每块独立断言，失败定位到具体轮次区间）
// ---------------------------------------------------------------------------
const CHUNK = 100;
const coverage = new Map<string, { rounds: number; problems: number }>();

for (let c = 0; c < Math.ceil(ROUNDS / CHUNK); c++) {
  const start = c * CHUNK;
  const end = Math.min(start + CHUNK, ROUNDS);
  test(`全功能模拟用户：第 ${start + 1}-${end} 轮（共 ${ROUNDS} 轮）不崩、不漏 i18n key、不出脏值`, async () => {
    const ctx: RoundCtx = { problems: [], seen: new Map() };
    for (let i = start; i < end; i++) {
      const surface = schedule[i % schedule.length];
      if (!surface) continue;
      await runRound(surface, ctx);
      const cov = coverage.get(surface.name) ?? { rounds: 0, problems: 0 };
      cov.rounds += 1;
      coverage.set(surface.name, cov);
    }
    for (const w of keyWarnings) addProblem(ctx, w);
    keyWarnings.length = 0;
    if (ctx.problems.length > 0) {
      console.log(`\n===== 第 ${start + 1}-${end} 轮缺陷（${ctx.problems.length} 条）=====`);
      for (const p of ctx.problems) console.log("  " + p);
    }
    expect(ctx.problems.slice(0, 200)).toEqual([]);
  }, 900_000);
}

test("覆盖度报告：每个功能面都被模拟用户访问过", () => {
  const missed = SURFACES.filter((s) => !coverage.has(s.name)).map((s) => s.name);
  // 只有跑满至少一轮全覆盖（ROUNDS >= 功能面数量）时才做强制断言；
  // 缩小轮数做探针时只出报告不判失败。
  if (ROUNDS >= SURFACES.length) expect(missed).toEqual([]);
  else if (missed.length > 0)
    console.log(`（探针模式 ROUNDS=${ROUNDS}，未覆盖 ${missed.length} 个功能面）`);
  console.log("\n===== 覆盖度 =====");
  for (const s of SURFACES) {
    const cov = coverage.get(s.name);
    console.log(`  ${cov ? String(cov.rounds).padStart(4) : "   0"} 轮  ${s.name}`);
  }
});
