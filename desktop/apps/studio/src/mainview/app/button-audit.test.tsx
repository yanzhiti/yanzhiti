import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 全界面按钮点击普查（用户报告：「前端有些按钮点了不起作用」）。
 *
 * 与 1000 轮随机测试互补：那个测「随机动作下崩不崩」，这个测**每一个按钮
 * 点下去到底有没有反应」。React 事件处理器里抛的异常不会冒泡成可见错误
 * （不进 error boundary、界面无变化），是「按钮点了不起作用」的头号真因，
 * 只能靠主动监听 window error / console.error 抓。
 *
 * 判定三态：
 *   crash  —— 点击期间出现真实错误（window error / unhandledrejection /
 *             console.error 里的 TypeError 等）→ 硬失败，这就是用户遇到的bug
 *   silent —— 点击后 DOM 指纹（textContent+元素标签序列）零变化且无错误
 *             → 嫌疑清单。合理静默（复制剪贴板/开外链/异步RPC）进白名单，
 *             不在白名单的打印出来人工定性
 *   ok     —— DOM 有变化，或出现 "Not implemented"（window.open 等外部
 *             副作用的证据，说明按钮确实在干活）
 *
 * 对每个功能面循环扫描：点完当前所有新按钮后重新扫描（对话框/下拉会展开
 * 新按钮），直到没有新按钮或达到扫描轮数上限。disabled 按钮只统计不点
 * （数据未加载时禁用是合理产品行为）。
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

// happy-dom 缺 Radix/Base UI 组件要用的几个指针/滚动 API，补空实现（环境适配，非产品逻辑）。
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

/** 递归"安全值"：既能当空数组用也能继续取属性，避免 undefined.map() 崩。 */
function magic(): unknown {
  const fn = function () {} as unknown as Record<string, unknown>;
  return new Proxy(fn, {
    get(_t, prop) {
      if (prop === Symbol.iterator) return function* () {};
      if (prop === "then") return undefined;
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
    // ── 列表/详情端点：返回形状正确的非空数据，让"数据为空才渲染空态"的界面也能出现按钮 ──
    kbList: async () => ({ kbs: [FAKE_KB] }),
    kbDocList: async () => ({
      docs: [
        {
          id: 1,
          name: "示例文档.md",
          kind: "file",
          status: "ready",
          chunkCount: 10,
          embeddedCount: 10,
          charCount: 2048,
          sizeBytes: 4096,
          createdAt: Date.now(),
          updatedAt: Date.now(),
        },
      ],
    }),
    skillsListProjects: async () => ({
      projects: [{ id: "p1", name: "示例项目", path: "/tmp/project" }],
    }),
    getUsageStats: async () =>
      ({
        summary: { totalRequests: 100, totalTokens: 50000, totalCost: 0.5 },
        trend: { series: [], other: [], days: [] },
        activity: [],
        models: [],
        range: { tokens: 0 },
        providers: [],
        channels: [],
      }) as never,
    getDocument: async () => ({
      document: {
        id: 1,
        name: "示例文档.md",
        path: "/tmp/示例文档.md",
        content: "示例内容",
        type: "text/markdown",
        size: 4096,
        status: "completed",
        completedAt: Date.now(),
        processingStartedAt: Date.now() - 1000,
        totalPages: 1,
        processedPages: 1,
        error: null,
        pages: [{ pageNumber: 0, status: "completed", markdown: "示例", raw: "示例" }],
        chunks: [] as never,
        createdAt: Date.now(),
        updatedAt: Date.now(),
      },
    }),
    getAgentSessionStatus: async () => ({ running: false, status: "idle" }) as never,
    listWorkspaceFiles: async () => ({
      nodes: [{ name: "file.txt", path: "/tmp/file.txt", isDir: false }],
      rootId: "/tmp",
    }),
    listQueuedAgentMessages: async () => ({ messages: [] as never }),
  };
  return {
    rpcClient: new Proxy(explicit, {
      get(t, prop) {
        if (typeof prop !== "string") return undefined;
        if (prop in t) return t[prop as string];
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
  // TLS 开关/信任证书走主进程 RPC；假模块返回 null，界面只弹提示。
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

// ---------------------------------------------------------------------------
// 错误捕获：window error / unhandledrejection / console.error 三路合一
// ---------------------------------------------------------------------------
interface CapturedError {
  source: string;
  text: string;
}
let capturedErrors: CapturedError[] = [];

/** 环境/框架噪音：不算按钮崩溃（但 "Not implemented" 单独归类为外部副作用证据）。 */
const NOISE_RE =
  /unique "key" prop|not wrapped in act|Support for defaultProps|Using kebab-case|is using incorrect casing|Invalid DOM property|unknown prop|each child in a list should have|Cannot log after tests|mobx|React does not recognize|Deprecation warning|componentWillReceive|findDOMNode/;
/** 真实崩溃特征：点击处理器里抛了异常（被 React 吞掉的那种）。 */
const REAL_ERROR_RE =
  /TypeError|ReferenceError|RangeError|SyntaxError|EvalError|is not a function|is not defined|is not an object|Cannot read|Cannot set|Cannot access|The above error occurred|Uncaught|Maximum call stack|undefined is not|null is not/;

const origConsoleError = console.error;
console.error = (...args: unknown[]) => {
  capturedErrors.push({
    source: "console.error",
    text: args
      .map((a) => (typeof a === "string" ? a : String(a)))
      .join(" ")
      .slice(0, 500),
  });
  origConsoleError(...args);
};

const onWindowError = (event: Event): void => {
  const e = event as unknown as { message?: string; error?: { stack?: string; message?: string } };
  const stack = e.error?.stack ?? "";
  capturedErrors.push({
    source: "window.error",
    text: `${e.message ?? ""} ${stack}`.slice(0, 500),
  });
};
const onUnhandledRejection = (event: Event): void => {
  const e = event as unknown as { reason?: unknown };
  const reason = e.reason;
  const text = reason instanceof Error ? `${reason.message} ${reason.stack ?? ""}` : String(reason);
  capturedErrors.push({ source: "unhandledrejection", text: text.slice(0, 500) });
};
const domWindow = dom.window as unknown as {
  addEventListener: (t: string, h: (e: Event) => void) => void;
  removeEventListener: (t: string, h: (e: Event) => void) => void;
};
domWindow.addEventListener("error", onWindowError);
domWindow.addEventListener("unhandledrejection", onUnhandledRejection);

afterAll(() => {
  console.error = origConsoleError;
  domWindow.removeEventListener("error", onWindowError);
  domWindow.removeEventListener("unhandledrejection", onUnhandledRejection);
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

/** 把捕获到的原始行分类：noise=环境噪音 / external=外部副作用证据 / real=真崩溃 / nesting=DOM 嵌套违规。 */
function classifyError(text: string): "noise" | "external" | "real" | "nesting" {
  if (/Not implemented/.test(text)) return "external";
  if (NOISE_RE.test(text)) return "noise";
  if (/cannot be a descendant of|validateDOMNesting/.test(text)) return "nesting";
  if (REAL_ERROR_RE.test(text)) return "real";
  // console.error 的非错误性警告（如 React 的其它提示）不当崩溃
  if (!/TypeError|Error:|error/i.test(text)) return "noise";
  return "real";
}

// ---------------------------------------------------------------------------
// 功能面清单（与 all-features-1000-rounds.test.tsx 一致，保证覆盖面相同）
// ---------------------------------------------------------------------------
const FAKE_KB = {
  id: 1,
  name: "模拟知识库",
  description: "按钮普查用的假库",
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
  before?: () => void;
};

type AgentEventRow = import("../../bun/agent").AgentEventRow;

function fakeEvent(args: unknown): AgentEventRow {
  return {
    id: Math.floor(Math.random() * 1_000_000) + 1,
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

const PERMISSION_ASK_EVENT = fakeEvent({
  id: "perm-audit-1",
  permission: "bash",
  pattern: "ls -la",
  title: "运行 shell 命令",
  detail: { command: "ls -la", cwd: "/tmp" },
  always: ["bash"],
  tool: "bash",
});

/** 停靠版授权卡的数据（主进程推来的 PendingPermission，见 bun/agent-interactions.ts）。 */
const PERMISSION_PENDING = {
  id: "perm-audit-1",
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

const QUESTION_ASK_EVENT = fakeEvent({
  id: "question-audit-1",
  questions: [
    {
      question: "要继续执行吗？",
      header: "确认",
      options: [{ label: "继续" }, { label: "取消" }],
    },
  ],
});

/** 停靠版提问卡的数据（主进程推来的 PendingQuestion）。 */
const QUESTION_PENDING = {
  id: "question-audit-1",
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
  {
    name: "KbScreen(知识库)",
    load: async () => (await import("./kb")).KbScreen,
    before: () => {
      useKbStore.getState().setSelectedKbId(FAKE_KB.id);
    },
  },
  {
    name: "KbSidebar(库列表)",
    load: async () => {
      const KbSidebar = (await import("./kb/sidebar")).KbSidebar;
      const { SidebarProvider } = await import("@ui/sidebar");
      // KbSidebar 依赖 useSidebar，必须包在 SidebarProvider 里（真实 app 由 MainLayout 包裹）。
      return (props: Record<string, unknown>) =>
        createElement(SidebarProvider, { defaultOpen: true }, createElement(KbSidebar, props));
    },
  },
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
  {
    name: "AgentRightPanel(右面板)",
    load: async () => (await import("./agent/right-panel")).AgentRightPanel,
    props: { conversationId: 1 },
    before: () => {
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
    before: () => {
      useAgentStore.setState({
        conversationId: 1,
        artifacts: [
          { id: "a1", name: "产物1.md", kind: "file", path: "/tmp/产物1.md" },
          { id: "a2", name: "产物2.ts", kind: "file", path: "/tmp/产物2.ts" },
        ] as never,
        preview: null,
      });
    },
  },
  {
    name: "AgentFilesTab(工作区文件)",
    load: async () => (await import("./agent/artifacts-tab")).FilesTab,
    before: () => {
      useAgentStore.setState({ conversationId: 1, workspace: "/tmp" });
    },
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
    before: () => {
      useAgentStore.setState({
        conversationId: 1,
        goal: { id: 1, title: "测试目标", status: "active", maxContinuations: 3 } as never,
      });
    },
  },
  {
    name: "AgentTodoPanel(待办)",
    load: async () => (await import("./agent/todo-panel")).AgentTodoPanel,
    before: () => {
      useAgentStore.setState({
        conversationId: 1,
        todos: [
          { id: 1, text: "任务一", done: false, status: "pending" },
          { id: 2, text: "任务二", done: true, status: "done" },
        ] as never,
      });
    },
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
    props: { open: true, onOpenChange: () => {}, snapshotId: "snap-audit-1", label: "第 1 轮" },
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
    // 待审批卡现在停靠在输入框上方（AgentApprovalDock）：按钮普查照常覆盖它。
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

// ---------------------------------------------------------------------------
// 普查原语
// ---------------------------------------------------------------------------
function resetStores(): void {
  useRouter.setState({ route: { path: "chat" } });
  useAppStore.setState({ activeApp: "agent" });
  useKbStore.setState({ tab: "docs", selectedKbId: null });
  useSkillsStore.setState({ section: "market" });
  useOcrStore.setState({ tab: "extract" });
  useAgentStore.setState({ subView: "chat" });
  useUILang.setState({ lang: "zh" });
}

async function flush(times = 3): Promise<void> {
  for (let i = 0; i < times; i++) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

/** DOM 指纹：textContent + 元素 class/aria 状态序列。任何可见变化都逃不过
 *  （含 tab 选中态、范围按钮 active 态——纯文本指纹会漏掉这类 class 变化）。 */
function fingerprint(): string {
  const text = document.body.textContent ?? "";
  const sig: string[] = [];
  document.body.querySelectorAll("*").forEach((el, i) => {
    if (i < 300) {
      const cls = typeof el.className === "string" ? el.className : "";
      const aria =
        el.getAttribute("aria-selected") ??
        el.getAttribute("aria-pressed") ??
        el.getAttribute("aria-expanded") ??
        el.getAttribute("aria-current") ??
        "";
      sig.push(`${el.tagName}#${cls.slice(0, 40)}${aria ? `[${aria}]` : ""}`);
    }
  });
  return `t${text.length}:${text.slice(0, 600)}|${sig.join(",")}`;
}

/** 可点击元素：排除 disabled / aria-disabled / aria-hidden。 */
function clickableButtons(): HTMLElement[] {
  const sel =
    'button, [role="button"], [role="tab"], [role="menuitem"], [role="option"], [role="switch"], input[type="button"], input[type="submit"]';
  return ([...document.querySelectorAll(sel)] as HTMLElement[]).filter((el) => {
    const e = el as HTMLElement & { disabled?: boolean };
    if (e.disabled) return false;
    if (el.getAttribute("aria-disabled") === "true") return false;
    if (el.getAttribute("aria-hidden") === "true") return false;
    if (el.closest('[aria-hidden="true"]')) return false;
    if (el.dataset.auditDone === "1") return false;
    return true;
  });
}

function disabledButtonCount(): number {
  const sel = 'button, [role="button"], [role="tab"], [role="menuitem"], input[type="button"]';
  return [...document.querySelectorAll(sel)].filter((el) => {
    const e = el as HTMLElement & { disabled?: boolean };
    return e.disabled === true || el.getAttribute("aria-disabled") === "true";
  }).length;
}

/** 按钮的人类可读描述（优先 aria-label，其次文本，再其次 title/class）。 */
function describeButton(el: HTMLElement): string {
  const aria = el.getAttribute("aria-label");
  if (aria) return aria.trim().slice(0, 40);
  const text = (el.textContent ?? "").trim().replace(/\s+/g, " ");
  if (text) return text.slice(0, 40);
  const title = el.getAttribute("title");
  if (title) return title.trim().slice(0, 40);
  const cls = el.className;
  return `<${el.tagName.toLowerCase()}${typeof cls === "string" && cls ? `.${cls.split(/\s+/)[0]}` : ""}>`;
}

/** 合理静默白名单：这些按钮的动作在 happy-dom 里本来就不产生 DOM 变化。 */
const EXTERNAL_LABEL_RE =
  /复制|拷贝|copy|clipboard|下载|download|保存到|另存|export|帮助|help|关于|about|官网|主页|网站|反馈|feedback|链接|link|external|github|discord|文档|docs?$|登录|登出|授权|注销|升级|会员|vip/i;

interface SurfaceReport {
  name: string;
  clicked: number;
  ok: number;
  silent: number;
  silentLabels: string[];
  crashes: string[];
  nesting: string[];
  disabled: number;
}

async function auditSurface(surface: Surface): Promise<SurfaceReport> {
  const report: SurfaceReport = {
    name: surface.name,
    clicked: 0,
    ok: 0,
    silent: 0,
    silentLabels: [],
    crashes: [],
    nesting: [],
    disabled: 0,
  };
  resetStores();
  surface.before?.();

  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);

  let Comp: unknown;
  try {
    Comp = await surface.load();
  } catch (err) {
    report.crashes.push(`[${surface.name}] 组件导入失败: ${String(err).slice(0, 300)}`);
    container.remove();
    return report;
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
    report.crashes.push(
      `[${surface.name}] 挂载即抛异常: ${err instanceof Error ? err.message : String(err)}`,
    );
  }

  // 多轮扫描：点完当前所有新按钮后重新扫描（对话框/下拉/新页签会展开新按钮）。
  const maxScans = Number(process.env.AUDIT_SCANS ?? 8);
  let settleRetries = 0;
  for (let scan = 0; scan < maxScans; scan++) {
    const buttons = clickableButtons();
    // 首轮若按钮为 0，多半是 React Query 还在异步拉数据（渲染了加载态/空态）。
    // 给一点时间让它 resolve 出真实按钮，而不是误判为"无按钮界面"。
    if (buttons.length === 0 && scan === 0 && settleRetries < 12) {
      settleRetries++;
      await flush(2);
      scan--;
      continue;
    }
    if (buttons.length === 0) break;
    for (const el of buttons) {
      el.dataset.auditDone = "1";
      const label = describeButton(el);
      report.clicked++;
      const errBefore = capturedErrors.length;
      const fpBefore = fingerprint();
      let threw: unknown = null;
      try {
        await act(async () => {
          el.click();
        });
        await flush(2);
      } catch (err) {
        threw = err;
      }
      const newErrors = capturedErrors.slice(errBefore);
      const real = newErrors.filter((e) => classifyError(e.text) === "real");
      const nesting = newErrors.filter((e) => classifyError(e.text) === "nesting");
      const external = newErrors.some((e) => classifyError(e.text) === "external");

      if (threw) {
        const msg = threw instanceof Error ? threw.message : String(threw);
        report.crashes.push(
          `[${surface.name}] 按钮「${label}」点击抛异常（被React吞掉的那种）: ${msg.slice(0, 300)}`,
        );
        continue;
      }
      if (real.length > 0) {
        report.crashes.push(
          `[${surface.name}] 按钮「${label}」点击触发错误: ${real[0]!.text.slice(0, 300)}`,
        );
        continue;
      }
      if (nesting.length > 0) {
        // DOM 嵌套违规（如 button 套 button）：不当点击崩溃，但单独记账——
        // 这是真实的前端结构缺陷，浏览器里内层交互元素行为可能不符合用户预期。
        report.nesting.push(
          `[${surface.name}] 按钮「${label}」附近 DOM 嵌套违规: ${nesting[0]!.text.slice(0, 160)}`,
        );
      }
      if (external) {
        // window.open/clipboard 等：happy-dom 没实现，但说明按钮在调外部能力
        report.ok++;
        continue;
      }
      if (fingerprint() === fpBefore) {
        report.silent++;
        report.silentLabels.push(label);
      } else {
        report.ok++;
      }
    }
  }

  report.disabled = disabledButtonCount();

  try {
    await act(async () => {
      root.unmount();
    });
  } catch {
    // 卸载期的清理错误不归为按钮缺陷（组件自身已点完）
  }
  container.remove();
  document.body.innerHTML = "";
  return report;
}

function errText(err: unknown): string {
  if (err instanceof Error) return err.message.slice(0, 300);
  return String(err).slice(0, 300);
}

// ---------------------------------------------------------------------------
// 主测试
// ---------------------------------------------------------------------------
const FILTER = process.env.AUDIT_SURFACE; // 只跑某个功能面（调试用）

test("按钮点击普查：所有功能面的按钮点了都要有反应（无崩溃、无可疑静默）", async () => {
  const targets = FILTER ? SURFACES.filter((s) => s.name.includes(FILTER)) : SURFACES;
  const reports: SurfaceReport[] = [];
  for (const surface of targets) {
    try {
      reports.push(await auditSurface(surface));
    } catch (err) {
      reports.push({
        name: surface.name,
        clicked: 0,
        ok: 0,
        silent: 0,
        silentLabels: [],
        crashes: [`[${surface.name}] 普查过程本身崩溃: ${errText(err)}`],
        nesting: [],
        disabled: 0,
      });
    }
  }

  const allCrashes = reports.flatMap((r) => r.crashes);
  const allNesting = reports.flatMap((r) => r.nesting);
  const silentRows = reports.flatMap((r) =>
    r.silentLabels.map((label) => `${r.name} → 「${label}」`),
  );
  const unexplained = silentRows.filter((row) => !EXTERNAL_LABEL_RE.test(row));

  // 覆盖度报告
  console.log("\n===== 按钮普查报告 =====");
  for (const r of reports) {
    console.log(
      `  ${r.name}: 点击 ${r.clicked}（有反应 ${r.ok} / 静默 ${r.silent} / 崩溃 ${r.crashes.length} / 嵌套违规 ${r.nesting.length} / 禁用中 ${r.disabled}）`,
    );
  }
  if (silentRows.length > 0) {
    console.log(
      `\n----- 静默按钮（${silentRows.length} 个，白名单外 ${unexplained.length} 个）-----`,
    );
    for (const row of silentRows) {
      const flag = EXTERNAL_LABEL_RE.test(row) ? " [白名单:外部副作用]" : " [待定性]";
      console.log(`  ${row}${flag}`);
    }
  }
  if (allCrashes.length > 0) {
    console.log(`\n----- 点击崩溃（${allCrashes.length} 个）-----`);
    for (const c of allCrashes.slice(0, 50)) console.log("  " + c);
  }
  if (allNesting.length > 0) {
    console.log(`\n----- DOM 嵌套违规（${allNesting.length} 个）-----`);
    for (const n of allNesting.slice(0, 20)) console.log("  " + n);
  }

  // 硬断言：任何按钮点击导致崩溃都是用户遇到的「点了不起作用」
  expect(allCrashes).toEqual([]);
  // DOM 嵌套违规同样是真实缺陷（button 套 button 等），修完全部应为 0
  expect(allNesting).toEqual([]);
  // 覆盖率下限：每个面至少点到过按钮（全禁用说明 mock 数据有问题或界面真空）。
  // 但有几类界面在"无输入 / 空态"下本来就没有可点按钮，属合理产品行为，列入白名单：
  const KNOWN_NO_BUTTONS = new Set<string>([
    "KbRecallTab(召回)", // 召回按钮需先输入查询词，无输入时整面只有 1 个禁用按钮
    "AgentQueuePanel(队列)", // 队列为空时无操作按钮（合理空态）
    "AgentStatusPanel(会话状态)", // 纯展示面板，无交互按钮（合理）
  ]);
  const empty = reports.filter((r) => r.clicked === 0).map((r) => r.name);
  const unexplainedEmpty = empty.filter((n) => !KNOWN_NO_BUTTONS.has(n));
  if (!FILTER) expect(unexplainedEmpty).toEqual([]);
}, 900_000);
