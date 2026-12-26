/**
 * 右侧「浏览器」面板的宿主（主进程）。
 *
 * 面板里的页面是主进程托管的 WebView2 原生子视图（partition `persist:panel`），
 * 不是 iframe。本模块负责：
 * - Tab registry（id / url / title / owner / partition）与变更推送；
 * - 调试端口生命周期（首个 tab 打开、最后一个 tab 销毁后关闭），见 port.ts；
 * - BrowserView 绑定、导航门禁（S4）、敏感页面（S6）与可见错误；
 * - 通过 CDP driver 把 Agent 的浏览器操作落到同一个面板实例（见 cdp.ts）。
 *
 * 平台范围：只实现 Windows（WebView2）。driver 接口留在 cdp.ts，换平台只换实现。
 */
import type { BrowserView } from "electrobun/bun";
import type { BrowserWindowWithRPC } from "../rpc";
import { getElectrobunNative } from "./native";
import { getSetting } from "../db/settings";
import { logEvent } from "../app-log";
import { asQuietProbe } from "../proxy";
import { sanitizeUrl } from "../browser-policy";
import { createWindowsCdpDriver, logAttachFailure, type PanelDriver } from "./cdp";
import {
  PANEL_PARTITION,
  decidePopupRoute,
  evaluateNavigation,
  isUserFacingUrl,
  nativeNavigationRules,
  normalizeNavigationInput,
} from "./policy";
import {
  BrowserTabRegistry,
  pickAgentTab,
  type BrowserPanelTab,
  type BrowserPanelTabSnapshot,
  type BrowserTabOwner,
} from "./registry";
import {
  ensureDebugPort,
  getPanelPortState,
  markPanelWebviewCreated,
  markPortClosed,
  probeDebugPort,
  resetPanelPort,
  waitForPortClosed,
} from "./port";

// 只借用 rpc 模块导出的带 RPC 类型的窗口别名（type-only，不产生运行时循环依赖）。
type BroadcastWindow = BrowserWindowWithRPC;

export type BrowserPanelState = {
  enabled: boolean;
  tabs: ReturnType<BrowserTabRegistry["snapshot"]>;
  activeTabId: string | null;
  port: { open: boolean; port: number | null };
  driver: string;
};

export type BrowserPanelNotice = {
  tabId: string;
  kind: "denied" | "native-failed";
  message: string;
};

export type BrowserPanelCreateResult =
  | { ok: true; tab: ReturnType<BrowserTabRegistry["snapshot"]>[number] }
  | { ok: false; error: string; code?: "disabled" | "denied" };

export type BrowserPanelNavigateResult =
  | { ok: true; url: string }
  | { ok: false; error: string; code: "denied" | "unavailable"; sanitized?: string };

const registry = new BrowserTabRegistry();
const bindDeadlines = new Map<string, number>();
/** 已挂过事件的视图 id：常驻视图下 bind 可能重复调用。 */
const attachedViewIds = new Set<number>();

/** 切标签时等待原生视图消失的上限（只在关闭页签 / 原生失败回退时销毁视图）。 */
const DESTROY_TIMEOUT_MS = 1500;
/** 旧视图从 JS 注册表消失后再等一小段，让原生侧的销毁 IPC 落地。 */
const DESTROY_GRACE_MS = 150;
/** 激活请求串行化：连点标签时保证 active 顺序与广播顺序一致。 */
let activateChain: Promise<unknown> = Promise.resolve();

let hostWin: BroadcastWindow | null = null;
let hostWebviewId: number | null = null;
let initialized = false;
let reconcileTimer: ReturnType<typeof setInterval> | null = null;
let titleTimer: ReturnType<typeof setInterval> | null = null;
let closingPort: Promise<boolean> | null = null;
let lastTitlePollAt = 0;
/** syncTitles 连续探测失败次数：浏览器进程已退出时用它收口端口记账。 */
let titlePollFailures = 0;

const driver: PanelDriver = createWindowsCdpDriver({
  getPort: () => getPanelPortState().port,
  onRegistryUrlChanged: (tabId, url) => {
    const tab = registry.get(tabId);
    if (!tab) return;
    const safe = normalizeNavigationInput(url);
    if (tab.url === safe) return;
    registry.update(tabId, { url: safe, title: tab.title || hostOf(safe) });
  },
});

/** 面板浏览器功能总开关（复用 Agent 浏览器开关，语义相同：关掉即不再提供浏览器）。 */
export function isBrowserPanelEnabled(): boolean {
  return getSetting("AGENT_BROWSER_ENABLED") !== "0";
}

export function initBrowserPanel(win: BroadcastWindow): void {
  if (initialized) return;
  initialized = true;
  hostWin = win;
  hostWebviewId = win.webview.id;

  registry.subscribe(() => broadcastChanged());

  getElectrobunNative().BrowserView.on("created", (view: BrowserView) => {
    if (view.partition !== PANEL_PARTITION) return;
    if (hostWebviewId != null && view.hostWebviewId !== hostWebviewId) return;
    if (getPanelPortState().open) markPanelWebviewCreated();
  });

  reconcileTimer = setInterval(() => {
    void reconcile();
  }, 250);

  logEvent({
    level: "info",
    source: "browser",
    event: "browser.panel.init",
    message: "面板浏览器宿主已初始化",
  });
}

function hostOf(raw: string): string {
  try {
    return new URL(raw).host || raw;
  } catch {
    return raw;
  }
}

function snapshotState(): BrowserPanelState {
  return {
    enabled: isBrowserPanelEnabled(),
    tabs: registry.snapshot(),
    activeTabId: registry.getActiveId(),
    port: {
      open: getPanelPortState().open,
      port: getPanelPortState().port,
    },
    driver: driver.kind,
  };
}

function broadcastChanged(): void {
  const win = hostWin;
  if (!win) return;
  try {
    win.webview.rpc?.send.browserPanelChanged({
      enabled: snapshotState().enabled,
      tabs: registry.snapshot(),
      activeTabId: registry.getActiveId(),
      port: snapshotState().port,
    });
  } catch {
    // 窗口已销毁 / 推送通道断开：下一轮 poll 会重新对齐。
  }
}

function pushNotice(notice: BrowserPanelNotice): void {
  const win = hostWin;
  if (!win) return;
  try {
    win.webview.rpc?.send.browserPanelNotice(notice);
  } catch {
    // 同上。
  }
}

function pushAgentActivity(tabId: string, busy: boolean): void {
  const win = hostWin;
  if (!win) return;
  try {
    win.webview.rpc?.send.browserPanelAgentActivity({ tabId, busy });
  } catch {
    // 同上。
  }
}

/**
 * Agent 建的标签必须把右侧「浏览器」面板页签亮出来：
 * 面板页签列表属于 webview 自己的 store，主进程的 tab registry 变化不会自动加页签。
 */
function pushBrowserPanelReveal(tabId: string): void {
  const win = hostWin;
  if (!win) return;
  try {
    win.webview.rpc?.send.browserPanelReveal({ tabId });
  } catch {
    // 窗口已销毁：页签仍在 registry 里，用户手动加浏览器页签也能看到。
  }
}

function livePanelViews(): BrowserView[] {
  return getElectrobunNative()
    .BrowserView.getAll()
    .filter(
      (view) =>
        view.partition === PANEL_PARTITION &&
        (hostWebviewId == null || view.hostWebviewId === hostWebviewId),
    );
}

function viewForTab(tab: BrowserPanelTab | null | undefined): BrowserView | null {
  if (!tab?.webviewId) return null;
  const view = getElectrobunNative().BrowserView.getById(tab.webviewId);
  if (!view || view.partition !== PANEL_PARTITION) return null;
  return view;
}

function logDenied(tabId: string, reason: string, sanitized: string): void {
  logEvent({
    level: "warn",
    source: "browser",
    event: "browser.navigate_denied",
    message: `面板导航被拒绝（${reason}）`,
    detail: { tabId, reason, url: sanitized },
  });
}

function bindNavigationRules(tab: BrowserPanelTab): void {
  const view = viewForTab(tab);
  if (!view) return;
  try {
    view.setNavigationRules(nativeNavigationRules());
  } catch {
    // 原生调用失败不改变应用层门禁；失败会体现在 will-navigate 的 allowed。
  }
}

function updateLoading(tabId: string, loading: boolean): void {
  const tab = registry.get(tabId);
  if (!tab || tab.loading === loading) return;
  registry.update(tabId, { loading });
}

function handleNavigationEvent(tabId: string, rawUrl: string): void {
  const tab = registry.get(tabId);
  if (!tab) return;
  const url = normalizeNavigationInput(rawUrl);
  // 失败导航的 chrome-error:// 与内部伪协议不是"用户所在的页面"：
  // 写进注册表会让地址栏跳成噪音地址，兜底清扫也会因此把真实 target 判成多余。
  if (!url || !isUserFacingUrl(url)) return;
  const title = tab.title || hostOf(url);
  registry.update(tabId, { url, title, loading: false });
}

/**
 * 页面内跳转 / 重定向命中门禁时，尽量把页面拉回上一个允许的地址：
 * 原生 navigation-rules 覆盖不到的规则（例如回调 URL 带 code= / state=）只能
 * 在 will-navigate 里主动回退，否则拒绝只是一条提示，页面照样加载。
 *
 * 注意：没有"上一个允许地址"时**不要**导航到 about:blank —— 那会把用户正在
 * 看的页面顶成空白（现象：点页面按钮后面板自己变成 about:blank）。这种情况
 * 只保留提示，让页面停在原地。
 */
const blockingTabs = new Set<string>();
function blockDeniedNavigation(tabId: string, view: BrowserView, deniedUrl: string): void {
  if (blockingTabs.has(tabId)) return;
  const tab = registry.get(tabId);
  const previous =
    tab?.url &&
    tab.url !== deniedUrl &&
    evaluateNavigation(tab.url).kind === "allow"
      ? tab.url
      : "";
  if (!previous) {
    logEvent({
      level: "warn",
      source: "browser",
      event: "browser.panel.navigate_denied_keep",
      message: "被拒导航没有可回退的地址，保留当前页面（不回退到 about:blank）",
      detail: { tabId, url: sanitizeUrl(deniedUrl) },
    });
    return;
  }
  blockingTabs.add(tabId);
  try {
    view.loadURL(previous);
  } catch {
    // 视图可能已经被卸载。
  }
  setTimeout(() => blockingTabs.delete(tabId), 900);
}

function attachViewEvents(tabId: string, view: BrowserView): void {
  // 常驻视图下同一个原生视图可能被多次 bind（前端 remount / 竞态）：重复挂事件会让
  // will-navigate 产生两份提示与两次回退，这里按视图 id 去重。
  if (attachedViewIds.has(view.id)) return;
  attachedViewIds.add(view.id);
  // BrowserView.on 的 handler 收到的是 ElectrobunEvent：真实载荷在 event.data.detail。
  const on = (event: string, fn: (detail: unknown) => void) => {
    try {
      (view as unknown as { on(event: string, handler: (event: unknown) => void): void }).on(
        event,
        (raw: unknown) => {
          fn(eventDetail(raw));
        },
      );
    } catch {
      // 某些事件在旧 WebView2 上不可用。
    }
  };

  on("will-navigate", (detail) => {
    const tab = registry.get(tabId);
    if (!tab) return;
    const rawUrl = extractUrl(detail);
    if (!rawUrl) return;
    const verdict = evaluateNavigation(rawUrl);
    if (verdict.kind === "allow") return;

    logDenied(tabId, verdict.reason, verdict.sanitized);
    pushNotice({
      tabId,
      kind: "denied",
      message: `${verdict.message}（${verdict.sanitized || "无效地址"}）`,
    });
    blockDeniedNavigation(tabId, view, verdict.url);
  });

  on("did-navigate", (detail) => {
    const rawUrl = extractUrl(detail);
    if (rawUrl) handleNavigationEvent(tabId, rawUrl);
  });
  on("did-navigate-in-page", (detail) => {
    const rawUrl = extractUrl(detail);
    if (rawUrl) handleNavigationEvent(tabId, rawUrl);
  });
  // WebView2 的加载事件只有 dom-ready 暴露给 JS 侧（load-started / load-finished
  // 没有注册到 webviewEvents，收不到）。导航发起时已置 loading=true。
  on("dom-ready", () => {
    updateLoading(tabId, false);
  });
  on("new-window-open", (detail) => {
    const rawUrl = extractUrl(detail);
    // Ctrl/Cmd+点击这类"用户明确要新窗口"的请求：不再只提示，直接转成面板内
    // 页签（同源复用 / 跨源新标签），与页面脚本弹窗走同一套门禁。
    if (!rawUrl) {
      logDenied(tabId, "new-window", "");
      pushNotice({
        tabId,
        kind: "denied",
        message: "页面尝试打开新窗口，但没有可用的地址，已拦截。",
      });
      return;
    }
    void requestBrowserPanelPopup(tabId, rawUrl, "new-window-open");
  });
  on("download-started", () => {
    logEvent({
      level: "warn",
      source: "browser",
      event: "browser.panel.download_denied",
      message: "面板浏览器下载已被拦截（下载属于写操作，默认走外部浏览器）",
      detail: { tabId },
    });
    pushNotice({
      tabId,
      kind: "denied",
      message: "下载已被拦截；需要下载请用「在外部浏览器打开」。",
    });
  });
}

function eventDetail(raw: unknown): unknown {
  if (raw && typeof raw === "object" && "data" in raw) {
    const data = (raw as { data?: { detail?: unknown } }).data;
    if (data && typeof data === "object" && "detail" in data) return data.detail;
  }
  return raw;
}

function extractUrl(detail: unknown): string {
  if (typeof detail === "string") {
    const text = detail.trim();
    // 某些 WebView2 事件把 detail 序列化成 JSON（如 {"url":"https://..."}）。
    if (text.startsWith("{")) {
      try {
        return extractUrl(JSON.parse(text));
      } catch {
        return "";
      }
    }
    return text;
  }
  if (detail && typeof detail === "object" && "url" in detail) {
    const value = (detail as { url?: unknown }).url;
    return typeof value === "string" ? value : "";
  }
  return "";
}

/** RPC：面板状态（可轮询验证端口 / 页签 / 开关）。 */
export function getBrowserPanelState(): BrowserPanelState {
  return snapshotState();
}

/** RPC：新建一个面板页签（owner 默认 user）。 */
export async function createBrowserPanelTab(input: {
  url?: string;
  owner?: BrowserTabOwner;
}): Promise<BrowserPanelCreateResult> {
  if (!isBrowserPanelEnabled()) {
    return { ok: false, error: "面板浏览器已在设置中停用", code: "disabled" };
  }

  const rawUrl = input.url ? normalizeNavigationInput(input.url) : "";
  let intendedUrl = "";
  let deniedVerdict: ReturnType<typeof evaluateNavigation> | null = null;
  if (rawUrl) {
    const verdict = evaluateNavigation(rawUrl);
    if (verdict.kind !== "allow") deniedVerdict = verdict;
    else intendedUrl = verdict.url;
  }

  // 端口必须在首个 persist:panel 视图创建之前写进环境；创建由前端挂载 tag 触发。
  // 常驻视图：不再销毁当前激活页签的视图 —— 所有页签的视图同时存在，非激活页由
  // 前端 toggleHidden(true) 隐藏（见 browser-tab.tsx）。
  await ensureDebugPort();

  // 被拒的地址也建一个 tab：面板里要能看见"为什么被拒"。tab.url 只用于地址栏展示，
  // 绑定后的自动导航仍会走一遍 evaluateNavigation，绝不会真的加载。
  const tab = registry.create({
    url: deniedVerdict ? deniedVerdict.url : intendedUrl,
    owner: input.owner ?? "user",
  });
  bindDeadlines.set(tab.id, Date.now() + 4000);
  if (deniedVerdict) {
    logDenied(tab.id, deniedVerdict.reason, deniedVerdict.sanitized);
    pushNotice({
      tabId: tab.id,
      kind: "denied",
      message: `${deniedVerdict.message}（${deniedVerdict.sanitized || "无效地址"}）`,
    });
  }
  broadcastChanged();
  logEvent({
    level: "debug",
    source: "browser",
    event: "browser.panel.tab_created",
    message: "面板页签已创建",
    detail: { tabId: tab.id, owner: tab.owner, hasUrl: Boolean(tab.url) },
  });
  return { ok: true, tab: registry.snapshot().find((item) => item.id === tab.id)! };
}

// ---------------------------------------------------------------------------
// Agent 专用入口：所有 Agent 发起的网页打开都落到右侧面板，不再有外部浏览器回退
// ---------------------------------------------------------------------------

export type AgentPanelOpenResult =
  | { ok: true; tab: BrowserPanelTabSnapshot }
  | { ok: false; error: string };

/** 面板可用性前置检查：关闭 / 非 Windows 直接报错，绝不退回系统浏览器。 */
async function requireAgentPanel(): Promise<string | null> {
  if (!isBrowserPanelEnabled()) {
    return "面板浏览器已在设置中停用，无法在右侧打开网页。请到「设置 → Agent 能力 → 面板浏览器」开启。";
  }
  const port = await ensureDebugPort();
  if (port == null) {
    return "右侧面板浏览器在当前平台不可用（仅支持 Windows / WebView2）。";
  }
  return null;
}

/** 等前端把原生子视图绑到页签上；超时不报错，让后续的 CDP 附着自己给出诊断。 */
async function waitForTabBound(tabId: string, timeoutMs: number): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (registry.get(tabId)?.webviewId != null) return true;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  return false;
}

function snapshotOf(tabId: string): BrowserPanelTabSnapshot | null {
  return registry.snapshot().find((tab) => tab.id === tabId) ?? null;
}

/**
 * Agent 打开一个网址：在右侧面板新建 agent 标签并显现「浏览器」面板页签。
 * 导航策略与面板地址栏共用一份判定（公网 http(s)、敏感页默认拦截）。
 */
export async function openAgentUrlInPanel(rawUrl: string): Promise<AgentPanelOpenResult> {
  const url = (rawUrl ?? "").trim();
  if (!/^https?:\/\//i.test(url)) return { ok: false, error: "只支持 http/https URL。" };

  const unavailable = await requireAgentPanel();
  if (unavailable) return { ok: false, error: unavailable };

  const verdict = evaluateNavigation(url);
  if (verdict.kind !== "allow") {
    return { ok: false, error: `${verdict.message}（${verdict.sanitized || "无效地址"}）` };
  }

  const created = await createBrowserPanelTab({ url: verdict.url, owner: "agent" });
  if (!created.ok) return { ok: false, error: created.error };

  pushBrowserPanelReveal(created.tab.id);
  const bound = await waitForTabBound(created.tab.id, 4000);
  if (!bound) {
    logEvent({
      level: "warn",
      source: "browser",
      event: "browser.panel.agent_reveal_timeout",
      message: "Agent 新建的面板标签迟迟未绑定原生视图",
      detail: { tabId: created.tab.id },
    });
  }
  return { ok: true, tab: created.tab };
}

/**
 * browser_control 需要一个可操作的面板标签时调用：已有 agent 标签就复用，
 * 没有就建一个 about:blank 标签并显现面板页签。
 */
export async function ensureAgentPanelTab(
  preferredTabId?: string | null,
): Promise<AgentPanelOpenResult> {
  const unavailable = await requireAgentPanel();
  if (unavailable) return { ok: false, error: unavailable };

  const picked = pickAgentTab(registry.list(), preferredTabId, registry.getActiveId());
  if (picked) {
    const snap = snapshotOf(picked.id);
    if (snap) return { ok: true, tab: snap };
  }

  const created = await createBrowserPanelTab({ owner: "agent" });
  if (!created.ok) return { ok: false, error: created.error };
  pushBrowserPanelReveal(created.tab.id);
  await waitForTabBound(created.tab.id, 4000);
  return { ok: true, tab: created.tab };
}

/** RPC：前端把原生子视图的 webviewId 绑定到页签。 */
export function bindBrowserPanelTab(
  tabId: string,
  webviewId: number,
): { ok: boolean; error?: string } {
  const fail = (reason: string, error: string) => {
    // 绑定失败必须留痕：否则只能看到页签静默退回 iframe，无从定位。
    logEvent({
      level: "warn",
      source: "browser",
      event: "browser.panel.bind_failed",
      message: `面板页签绑定原生子视图失败：${error}`,
      detail: { tabId, webviewId, reason },
    });
    return { ok: false, error };
  };
  const tab = registry.get(tabId);
  if (!tab) return fail("no-tab", "页签不存在");
  const view = getElectrobunNative().BrowserView.getById(webviewId);
  if (!view) return fail("no-view", "webview 不存在");
  if (view.partition !== PANEL_PARTITION)
    return fail("partition", `分区不匹配（${view.partition}）`);
  if (hostWebviewId != null && view.hostWebviewId !== hostWebviewId) {
    return fail("host", "不属于主窗口");
  }

  registry.bind(tabId, webviewId);
  bindDeadlines.delete(tabId);
  logEvent({
    level: "debug",
    source: "browser",
    event: "browser.panel.bind_ok",
    message: "面板页签已绑定原生子视图",
    detail: { tabId, webviewId },
  });
  // 视图重建后导航规则按当前策略重绑。
  bindNavigationRules(tab);
  attachViewEvents(tabId, view);

  if (tab.url) {
    navigateActiveTab(tabId, tab.url).catch(() => undefined);
  }
  return { ok: true };
}

/** RPC：前端在 4s 内没有拿到 webviewId 时上报，标记为回退 iframe。 */
export function reportBrowserPanelNativeFailed(tabId: string, reason?: string): void {
  const tab = registry.get(tabId);
  if (!tab) {
    logEvent({
      level: "warn",
      source: "browser",
      event: "browser.panel.native_failed",
      message: "面板原生子视图创建失败（页签已不存在）",
      detail: { tabId, reason: reason ?? "timeout" },
    });
    return;
  }
  // 回退后前端会卸载 tag（原生视图随之销毁）。把 webviewId 清空，reconcile 才不会
  // 把这个"没有原生视图但仍在使用"的页签当作已销毁。
  registry.update(tabId, { nativeFailed: true, loading: false, webviewId: null });
  bindDeadlines.delete(tabId);
  logEvent({
    level: "warn",
    source: "browser",
    event: "browser.panel.native_failed",
    message: "面板原生子视图创建失败，已回退 iframe",
    detail: { tabId, reason: reason ?? "timeout" },
  });
  pushNotice({
    tabId,
    kind: "native-failed",
    message: "原生浏览器不可用，已回退到 iframe（功能受限，Agent 无法操作该页）。",
  });
}

/** RPC：关闭页签。 */
export async function closeBrowserPanelTab(tabId: string): Promise<{ ok: boolean }> {
  const tab = registry.get(tabId);
  if (!tab) return { ok: false };
  // 常驻视图：关闭激活页签时先把相邻页签设为激活，避免"唯一的可见视图被移除"后
  // 面板整块空白；前端收到广播后立即把相邻视图 toggleHidden(false)，再销毁旧视图。
  if (registry.getActiveId() === tabId) {
    const list = registry.list();
    const index = list.findIndex((item) => item.id === tabId);
    const neighbor = list[index + 1] ?? list[index - 1];
    if (neighbor) registry.activate(neighbor.id);
  }
  await destroyTabView(tab);
  driver.releaseTab(tabId);
  bindDeadlines.delete(tabId);
  registry.close(tabId);
  if (registry.list().length === 0) {
    void closePortIfIdle();
  }
  return { ok: true };
}

/**
 * 销毁某个页签的原生视图（只用于关闭页签 / 原生创建失败，不用于切标签）。
 *
 * 销毁后等待 `BrowserView.getAll()` 不再含旧 id，确保关闭后不会残留一个可见视图。
 */
async function destroyTabView(
  tab: BrowserPanelTab,
  timeoutMs = DESTROY_TIMEOUT_MS,
): Promise<boolean> {
  const webviewId = tab.webviewId;
  try {
    viewForTab(tab)?.remove();
  } catch {
    // 视图可能已经被 tag 卸载（收起面板 / 上一次切换）。
  }
  driver.releaseTab(tab.id);
  bindDeadlines.delete(tab.id);
  registry.update(tab.id, { webviewId: null, loading: false });
  if (webviewId == null) return true;

  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (!getElectrobunNative().BrowserView.getById(webviewId)) {
      await new Promise((resolve) => setTimeout(resolve, DESTROY_GRACE_MS));
      return true;
    }
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  logEvent({
    level: "warn",
    source: "browser",
    event: "browser.panel.destroy_timeout",
    message: "旧页签视图未在限定时间内销毁",
    detail: { tabId: tab.id, webviewId },
  });
  return false;
}

/**
 * 切换激活页签（常驻视图：只切 active + 广播，不销毁 / 重建任何视图）。
 *
 * 前端把所有页签的 `<electrobun-webview>` 同时挂着，激活项只决定谁
 * `toggleHidden(false)`；因此这里不需要等待任何原生调用，切换是同步的。
 */
async function doActivate(tabId: string): Promise<{ ok: boolean; error?: string }> {
  const tab = registry.get(tabId);
  if (!tab) return { ok: false, error: "页签不存在" };

  const previousId = registry.getActiveId();
  if (previousId === tabId && tab.webviewId != null) return { ok: true };

  if (tab.nativeFailed) registry.update(tabId, { nativeFailed: false });
  // 视图尚未挂载（例如浏览器功能页刚被重新添加）时给前端一个绑定兜底期限。
  if (tab.webviewId == null) bindDeadlines.set(tabId, Date.now() + 4000);
  // 端口状态必须在视图可见之前是 open（WebView2 环境参数已在进程环境里固定）。
  await ensureDebugPort();
  registry.activate(tabId);
  logEvent({
    level: "debug",
    source: "browser",
    event: "browser.panel.tab_activated",
    message: "面板页签已激活",
    detail: { tabId, previousTabId: previousId ?? null },
  });
  return { ok: true };
}

/** RPC：激活页签（常驻视图：同步切换激活项）。 */
export function activateBrowserPanelTab(tabId: string): Promise<{ ok: boolean; error?: string }> {
  const next = activateChain.then(() => doActivate(tabId));
  activateChain = next.catch(() => undefined);
  return next;
}

/** RPC：导航（地址栏 / 页面按钮）。 */
export async function navigateBrowserPanelTab(
  tabId: string,
  rawUrl: string,
): Promise<BrowserPanelNavigateResult> {
  const tab = registry.get(tabId);
  if (!tab) return { ok: false, error: "页签不存在", code: "unavailable" };
  const url = normalizeNavigationInput(rawUrl);
  const verdict = evaluateNavigation(url);
  if (verdict.kind !== "allow") {
    logDenied(tabId, verdict.reason, verdict.sanitized);
    pushNotice({
      tabId,
      kind: "denied",
      message: `${verdict.message}（${verdict.sanitized || "无效地址"}）`,
    });
    return {
      ok: false,
      error: `${verdict.message}（${verdict.sanitized || "无效地址"}）`,
      code: "denied",
      sanitized: verdict.sanitized,
    };
  }

  const view = viewForTab(tab);
  if (!view) {
    // 原生视图还没绑定：先记下目标，绑定后 bindBrowserPanelTab 会自动导航。
    registry.update(tabId, { url: verdict.url, title: tab.title || hostOf(verdict.url) });
    return { ok: true, url: verdict.url };
  }

  try {
    view.loadURL(verdict.url);
  } catch (error) {
    logEvent({
      level: "warn",
      source: "browser",
      event: "browser.panel.navigate_failed",
      message: "面板导航调用失败",
      detail: { tabId, error: error instanceof Error ? error.message : String(error) },
    });
    return { ok: false, error: "导航失败", code: "unavailable" };
  }
  registry.update(tabId, {
    url: verdict.url,
    title: tab.title || hostOf(verdict.url),
    loading: true,
  });
  return { ok: true, url: verdict.url };
}

async function navigateActiveTab(tabId: string, url: string): Promise<void> {
  const tab = registry.get(tabId);
  if (!tab) return;
  const verdict = evaluateNavigation(url);
  if (verdict.kind !== "allow") return;
  const view = viewForTab(tab);
  if (!view) return;
  try {
    view.loadURL(verdict.url);
    registry.update(tabId, { loading: true });
  } catch {
    // 绑定后立即导航失败：下一次用户输入会重试。
  }
}

/** 关闭端口（最后一个面板视图销毁后）。 */
async function closePortIfIdle(): Promise<void> {
  if (closingPort) {
    await closingPort;
    return;
  }
  const run = (async (): Promise<boolean> => {
    try {
      // 只看活着的原生视图：页签可能还在 registry 里（浏览器功能页被关掉后视图已卸载），
      // 那种情况下端口照旧要关 —— 用 registry 判断会让状态永远停在 open。
      if (livePanelViews().length > 0) return false;
      await driver.disconnect();
      if (!getPanelPortState().open) return true;
      return await waitForPortClosed(1500);
    } catch (error) {
      logEvent({
        level: "error",
        source: "browser",
        event: "browser.panel.port_close_failed",
        message: "关闭面板调试端口时出错",
        detail: { error: String(error) },
      });
      return false;
    }
  })();
  // `closingPort` 必须在 promise 创建之后赋值、由这里清理，不能写在 IIFE 的 finally 里：
  // IIFE 若没有 await 就直接返回（端口还没关 → `return false`），finally 会先于本次赋值执行，
  // 结果 `closingPort` 永久停在一个已完成的 promise 上，后续调用全都在入口处早退，
  // 端口状态永远保持 open（表现为关掉全部页签后没有 port_close、还持续探测死端口）。
  closingPort = run;
  try {
    await run;
  } finally {
    if (closingPort === run) closingPort = null;
    broadcastChanged();
  }
}

async function reconcile(): Promise<void> {
  const live = livePanelViews();
  const liveIds = new Set(live.map((view) => view.id));

  // 视图消失只在「关闭页签 / 原生创建失败回退」时发生；常驻视图下切标签与收起
  // 面板都不会销毁视图，所以这里解绑只可能是前端卸载了功能页。
  // 已销毁视图的 id 从去重表里移除，避免长会话里无限增长。
  for (const id of attachedViewIds) {
    if (!liveIds.has(id)) attachedViewIds.delete(id);
  }
  const detached = registry.detachMissing(liveIds);
  for (const tab of detached) {
    driver.releaseTab(tab.id);
    bindDeadlines.delete(tab.id);
    logEvent({
      level: "info",
      source: "browser",
      event: "browser.panel.tab_detached",
      message: "面板页签的原生视图已销毁，页签保留等待重建",
      detail: { tabId: tab.id },
    });
  }

  const now = Date.now();
  for (const tab of registry.list()) {
    const deadline = bindDeadlines.get(tab.id);
    if (deadline && now > deadline && tab.webviewId == null && !tab.nativeFailed) {
      reportBrowserPanelNativeFailed(tab.id, "bind-timeout");
    }
  }

  const pending = registry
    .list()
    .some((tab) => tab.webviewId == null && !tab.nativeFailed && bindDeadlines.has(tab.id));
  // 只在端口还记账为 open 时尝试收口：状态已经是 closed 且没有活视图，就没有事情可做，
  // 每 250ms 重复走一遍只会带来无意义的广播。
  if (live.length === 0 && !pending && getPanelPortState().open) {
    void closePortIfIdle();
  }

  const port = getPanelPortState().port;
  if (port && getPanelPortState().open && now - lastTitlePollAt > 500) {
    lastTitlePollAt = now;
    void syncTitles(port);
  }
}

async function syncTitles(port: number): Promise<void> {
  try {
    // asQuietProbe：面板关掉后端口消失是正常分支（下面 catch 计数收口），
    // 探测失败不该在 app.log 里刷 local-direct-failed。
    const response = await fetch(
      `http://127.0.0.1:${port}/json/list`,
      asQuietProbe({ signal: AbortSignal.timeout(800) }),
    );
    if (!response.ok) return;
    titlePollFailures = 0;
    const targets = (await response.json()) as {
      id?: string;
      type?: string;
      url?: string;
      title?: string;
    }[];
    if (!Array.isArray(targets)) return;

    const leaked = targets.some(
      (target) => typeof target.url === "string" && target.url.startsWith("views://"),
    );
    if (leaked) {
      logEvent({
        level: "error",
        source: "browser",
        event: "browser.panel.isolation_warning",
        message: "调试端口暴露了主 UI 目标（隔离失败）",
      });
    }

    // 兜底：原生弹窗窗口既不属于页签，也会在关页签后残留 —— 这里关掉并按规则收编。
    await sweepStrayTargets(port, targets);

    for (const tab of registry.list()) {
      if (!tab.url) continue;
      const target = targets.find(
        (item) => typeof item.url === "string" && samePublicUrl(item.url, tab.url),
      );
      if (!target?.title) continue;
      if (target.title !== tab.title) registry.update(tab.id, { title: target.title });
    }
  } catch {
    // 端口已关闭 / 页面还没就绪：下一轮再试。
    // 但如果连续多轮探不通、没有活视图、也没有正在绑定的页签，说明 WebView2 浏览器进程
    // 已经退出（崩溃 / 被外部结束 / 端口提前关闭）：必须在这里收口记账，否则 reconcile
    // 会一直探测死端口，local-direct-failed 每分钟刷一条。
    titlePollFailures += 1;
    const pendingBind = registry
      .list()
      .some((tab) => tab.webviewId == null && !tab.nativeFailed && bindDeadlines.has(tab.id));
    if (
      titlePollFailures >= 3 &&
      livePanelViews().length === 0 &&
      !pendingBind &&
      getPanelPortState().open
    ) {
      titlePollFailures = 0;
      void driver.disconnect();
      markPortClosed();
      broadcastChanged();
    }
  }
}

function samePublicUrl(a: string, b: string): boolean {
  return sanitizeUrl(a) === sanitizeUrl(b);
}

// ---------------------------------------------------------------------------
// 弹窗接管：页面上任何新窗口请求都留在面板内
// ---------------------------------------------------------------------------

export type BrowserPanelPopupResult = {
  ok: boolean;
  action: "same-tab" | "new-tab" | "ignored" | "denied" | "dropped";
  url?: string;
  error?: string;
};

/**
 * 页面发起的新窗口请求（`window.open` / `target=_blank` / Ctrl+点击 / 漏网的 CDP target）。
 *
 * 一律留在面板内：同源或空页签复用当前页签，跨源开面板内新标签；门禁拒绝的地址
 * 只提示不导航，**绝不**交给系统浏览器（系统浏览器只允许用户点面板自己的入口）。
 */
export async function requestBrowserPanelPopup(
  tabId: string,
  rawUrl: string,
  via: "page" | "new-window-open" = "page",
  gesture = true,
): Promise<BrowserPanelPopupResult> {
  const tab = registry.get(tabId);
  if (!tab) return { ok: false, action: "dropped", error: "页签不存在" };
  if (!isBrowserPanelEnabled())
    return { ok: false, action: "dropped", error: "面板浏览器已在设置中停用" };

  // 没有用户手势的脚本弹窗按浏览器弹窗拦截规则丢弃（广告 / 统计 iframe 常这么干）。
  if (!gesture) {
    logEvent({
      level: "debug",
      source: "browser",
      event: "browser.panel.popup_suppressed",
      message: "已丢弃没有用户手势的弹窗请求",
      detail: { tabId, via, url: sanitizeUrl(rawUrl) },
    });
    return { ok: false, action: "dropped", error: "弹窗请求没有用户手势" };
  }

  const url = normalizeNavigationInput(rawUrl);
  if (!url || url === "about:blank") {
    // window.open() 的空白弹窗：不建空页签，也不打扰用户。
    logEvent({
      level: "debug",
      source: "browser",
      event: "browser.panel.popup_suppressed",
      message: "已丢弃空白地址的弹窗请求（不建空页签）",
      detail: { tabId, via },
    });
    return { ok: false, action: "dropped", error: "没有可用的地址" };
  }

  const verdict = evaluateNavigation(url);
  if (verdict.kind !== "allow") {
    logDenied(tabId, `${via}:${verdict.reason}`, verdict.sanitized);
    pushNotice({
      tabId,
      kind: "denied",
      message: `${verdict.message}（${verdict.sanitized || "无效地址"}）`,
    });
    logEvent({
      level: "warn",
      source: "browser",
      event: "browser.panel.popup_blocked",
      message: "面板弹窗被门禁拦截（未交给系统浏览器）",
      detail: { tabId, via, url: verdict.sanitized, reason: verdict.reason },
    });
    return {
      ok: false,
      action: "denied",
      error: `${verdict.message}（${verdict.sanitized || "无效地址"}）`,
      url: verdict.url,
    };
  }

  const route = decidePopupRoute(tab.url, verdict.url);
  if (route === "ignore") {
    logEvent({
      level: "debug",
      source: "browser",
      event: "browser.panel.popup_ignored",
      message: "弹窗地址与当前页相同，忽略以避免重载",
      detail: { tabId, via, url: verdict.sanitized },
    });
    return { ok: true, action: "ignored", url: verdict.url };
  }

  if (route === "same-tab") {
    const result = await navigateBrowserPanelTab(tabId, verdict.url);
    logEvent({
      level: "info",
      source: "browser",
      event: "browser.panel.popup_same_tab",
      message: "弹窗请求已复用当前页签",
      detail: { tabId, via, url: verdict.sanitized },
    });
    return result.ok
      ? { ok: true, action: "same-tab", url: verdict.url }
      : { ok: false, action: "dropped", error: result.error };
  }

  const created = await createBrowserPanelTab({ url: verdict.url, owner: "user" });
  logEvent({
    level: "info",
    source: "browser",
    event: "browser.panel.popup_new_tab",
    message: "弹窗请求已转成面板内新页签",
    detail: { tabId, via, url: verdict.sanitized, newTabId: created.ok ? created.tab.id : null },
  });
  if (!created.ok) return { ok: false, action: "dropped", error: created.error };
  return { ok: true, action: "new-tab", url: verdict.url };
}

/**
 * 面板自己的「在浏览器打开」入口（用户显式操作）：唯一允许调用系统浏览器的路径，
 * 且必须先过一遍和面板导航相同的门禁（协议白名单）。
 */
export function openBrowserPanelExternal(tabId: string): { ok: boolean; error?: string } {
  const tab = registry.get(tabId);
  if (!tab?.url) return { ok: false, error: "没有可打开的地址" };

  const verdict = evaluateNavigation(tab.url);
  if (verdict.kind !== "allow") {
    logEvent({
      level: "warn",
      source: "browser",
      event: "browser.panel.open_external_denied",
      message: "在系统浏览器打开被门禁拒绝",
      detail: { tabId, url: verdict.sanitized, reason: verdict.reason },
    });
    return { ok: false, error: `${verdict.message}（${verdict.sanitized || "无效地址"}）` };
  }

  let opened = false;
  let failure = "";
  try {
    opened = getElectrobunNative().Utils.openExternal(verdict.url);
  } catch (error) {
    failure = error instanceof Error ? error.message : String(error);
  }
  logEvent({
    level: opened ? "info" : "warn",
    source: "browser",
    event: "browser.panel.open_external",
    message: opened ? "已交给系统浏览器（用户显式入口）" : "系统浏览器调用失败",
    detail: { tabId, url: verdict.sanitized, failure: failure || undefined },
  });
  return opened ? { ok: true } : { ok: false, error: failure || "系统浏览器调用失败" };
}

/**
 * 兜底清扫：页面里的 iframe / 早于守卫脚本执行的代码仍可能让 WebView2 建出原生
 * 弹窗窗口（不属于任何页签）。按 URL 计数找出"多出来的 target"：
 *
 * - 连续 3 轮（约 1.5s）都多余才动手，避免误杀正在导航 / 重建的页签 target；
 * - 只 `/json/close/<id>` 关闭，**不**收编成页签、更不交给系统浏览器 —— 这类弹窗
 *   无法确认有用户手势（广告 iframe 会在加载时连弹，收编会把用户页面顶走）；
 * - about:blank / 非 http 同样只关闭，绝不建空页签。
 */
const strayStrikes = new Map<string, number>();
/** 已发出关闭请求但 target 仍在：记录尝试时间，避免对关不掉的目标无限重试、刷日志。 */
const strayCloseAttempts = new Map<string, number>();
/** WebView2 不允许关闭的 target（例如主页面 target）一旦确认就长期跳过。 */
const unclosableStrays = new Set<string>();
let lastSweepMismatchAt = 0;

async function sweepStrayTargets(
  port: number,
  targets: { id?: string; type?: string; url?: string }[],
): Promise<void> {
  const pageTargets = targets.filter(
    (target): target is { id: string; type: string; url: string } =>
      target.type === "page" &&
      typeof target.id === "string" &&
      typeof target.url === "string" &&
      !target.url.startsWith("views://"),
  );

  // 目标消失后立即清掉记账，避免 id 复用 / 内存堆积。
  const present = new Set(pageTargets.map((target) => target.id));
  for (const id of strayStrikes.keys()) if (!present.has(id)) strayStrikes.delete(id);
  for (const id of strayCloseAttempts.keys()) if (!present.has(id)) strayCloseAttempts.delete(id);
  for (const id of unclosableStrays) if (!present.has(id)) unclosableStrays.delete(id);

  // D1：同一时刻只有激活页签挂着原生视图，其余页签的 target 本就不存在。
  // 因此"忙"只看激活页签，不能要求所有页签都有 webviewId（那样多页签时永远跳过）。
  const active = registry.activeTab();
  if (!active || active.loading || active.webviewId == null || !active.url) {
    strayStrikes.clear();
    return;
  }

  const expected = new Map<string, number>();
  for (const tab of registry.list()) {
    if (tab.webviewId == null || !tab.url) continue;
    const key = targetKey(tab.url);
    expected.set(key, (expected.get(key) ?? 0) + 1);
  }

  let matched = 0;
  const extras: { id: string; url: string }[] = [];
  for (const target of pageTargets) {
    const key = targetKey(target.url);
    const remaining = expected.get(key) ?? 0;
    if (remaining > 0) {
      expected.set(key, remaining - 1);
      matched++;
      continue;
    }
    extras.push({ id: target.id, url: target.url });
  }

  // 一个 target 都对不上 = 注册表 URL 与实际页面不一致（子框架导航 / 失败导航
  // 留下的旧数据）。此时任何 target 都可能是用户正在看的页面，一律不动。
  if (matched === 0) {
    const now = Date.now();
    if (now - lastSweepMismatchAt > 30_000) {
      lastSweepMismatchAt = now;
      logEvent({
        level: "warn",
        source: "browser",
        event: "browser.panel.sweep_url_mismatch",
        message: "面板注册表地址与实际 target 不一致，跳过兜底清扫",
        detail: {
          activeUrl: sanitizeUrl(active.url),
          pages: pageTargets.map((target) => sanitizeUrl(target.url)),
        },
      });
    }
    return;
  }

  for (const extra of extras) {
    if (unclosableStrays.has(extra.id)) continue;

    const attemptedAt = strayCloseAttempts.get(extra.id);
    if (attemptedAt != null) {
      // 关闭请求已发出、约 2s 后仍存在：WebView2 不让关（主页面 target），放弃。
      if (Date.now() - attemptedAt < 2000) continue;
      strayCloseAttempts.delete(extra.id);
      unclosableStrays.add(extra.id);
      logEvent({
        level: "warn",
        source: "browser",
        event: "browser.panel.popup_window_unclosable",
        message: "该 target 关闭请求无效，已停止重试（WebView2 不允许关闭主页面目标）",
        detail: { id: extra.id, url: sanitizeUrl(extra.url) },
      });
      continue;
    }

    const strikes = (strayStrikes.get(extra.id) ?? 0) + 1;
    strayStrikes.set(extra.id, strikes);
    if (strikes < 3) continue;

    strayStrikes.delete(extra.id);
    strayCloseAttempts.set(extra.id, Date.now());
    await fetch(`http://127.0.0.1:${port}/json/close/${encodeURIComponent(extra.id)}`, {
      signal: AbortSignal.timeout(800),
    }).catch(() => undefined);

    // 不属于任何页签的 target = iframe / 早于守卫脚本的代码建出的原生弹窗窗口。
    // WebView2 不做弹窗拦截，这里直接关掉：既不建空页签，也不收编成页签
    //（否则广告 iframe 会连续弹出把用户页面顶走），更不会交给系统浏览器。
    logEvent({
      level: "warn",
      source: "browser",
      event: "browser.panel.popup_window_closed",
      message:
        extra.url === "about:blank" || !/^http(s)?:/i.test(extra.url)
          ? "已关闭面板里的原生弹窗窗口（空白或非 http 地址，不建页签）"
          : "已关闭面板里的原生弹窗窗口（未交给系统浏览器）",
      detail: { url: sanitizeUrl(extra.url) },
    });
  }
}

function targetKey(raw: string): string {
  try {
    const parsed = new URL(raw);
    parsed.hash = "";
    return parsed.href;
  } catch {
    return raw;
  }
}

// ---------------------------------------------------------------------------
// Agent 侧接口（agent-browser.ts 使用）
// ---------------------------------------------------------------------------

export type AgentPageHandle = {
  page: unknown;
  tabId: string;
  owner: BrowserTabOwner;
  release(): void;
};

export type AcquireAgentPageResult =
  | { ok: true; handle: AgentPageHandle }
  | { ok: false; fallback: true; reason: string }
  | { ok: false; fallback: false; error: string };

/** 给 Agent 选一个可操作的页签并附着 CDP；不可用由调用方报错，不回退独立浏览器。 */
export async function acquireAgentPage(
  preferredTabId?: string | null,
): Promise<AcquireAgentPageResult> {
  if (!isBrowserPanelEnabled()) return { ok: false, fallback: true, reason: "disabled" };
  if (!getPanelPortState().open) return { ok: false, fallback: true, reason: "port-closed" };

  const tab = pickAgentTab(registry.list(), preferredTabId, registry.getActiveId());
  if (!tab) return { ok: false, fallback: true, reason: "no-agent-tab" };

  // D1：目标页签不是激活页时先 activate（同一条「销毁旧视图 → 重建」路径），
  // 否则 CDP 上根本没有这个页签的 target，后续操作会落到错误页面。
  if (registry.getActiveId() !== tab.id) {
    const activated = await activateBrowserPanelTab(tab.id);
    if (!activated.ok) {
      return {
        ok: false,
        fallback: false,
        error: `无法激活目标页签：${activated.error ?? "未知原因"}`,
      };
    }
    const rebuildDeadline = Date.now() + 3000;
    while (Date.now() < rebuildDeadline && registry.get(tab.id)?.webviewId == null) {
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    if (registry.get(tab.id)?.webviewId == null) {
      logEvent({
        level: "warn",
        source: "browser",
        event: "browser.panel.agent_rebuild_failed",
        message: "Agent 目标页签未能在面板中重建",
        detail: { tabId: tab.id },
      });
      return {
        ok: false,
        fallback: false,
        error: "目标页签未能在面板中重建（右侧浏览器面板可能未打开），请先打开面板再让 Agent 操作",
      };
    }
  }

  const alreadyAttached = driver.pageForTab(tab.id) != null;
  const page = await driver.resolvePage(tab, { timeoutMs: 2500 });
  if (!page) {
    logAttachFailure("resolve-page-timeout");
    return { ok: false, fallback: true, reason: "attach-failed" };
  }

  if (!alreadyAttached) {
    logEvent({
      level: "info",
      source: "browser",
      event: "browser.panel.attach_ok",
      message: `CDP 已附着到面板页签（${tab.owner}）`,
      detail: { tabId: tab.id, owner: tab.owner },
    });
  }

  registry.update(tab.id, { agentBusy: true });
  pushAgentActivity(tab.id, true);
  let released = false;
  return {
    ok: true,
    handle: {
      page,
      tabId: tab.id,
      owner: tab.owner,
      release: () => {
        if (released) return;
        released = true;
        registry.update(tab.id, { agentBusy: false });
        pushAgentActivity(tab.id, false);
      },
    },
  };
}

/** Agent 导航前的门禁。 */
export function checkAgentNavigation(
  tabId: string,
  rawUrl: string,
): { ok: true; url: string } | { ok: false; error: string } {
  const tab = registry.get(tabId);
  if (!tab) return { ok: false, error: "页签不存在" };
  const verdict = evaluateNavigation(rawUrl);
  if (verdict.kind !== "allow") {
    logDenied(tabId, verdict.reason, verdict.sanitized);
    return { ok: false, error: `${verdict.message}（${verdict.sanitized || "无效地址"}）` };
  }
  return { ok: true, url: verdict.url };
}

/** Agent 操作后刷新页签 URL / 标题。 */
export function noteAgentPageState(tabId: string, url: string, title?: string): void {
  const tab = registry.get(tabId);
  if (!tab) return;
  const patch: Partial<Pick<BrowserPanelTab, "url" | "title">> = {};
  const safe = normalizeNavigationInput(url);
  if (safe && safe !== tab.url) patch.url = safe;
  if (title && title !== tab.title) patch.title = title;
  if (Object.keys(patch).length > 0) registry.update(tabId, patch);
}

/** Agent 主动关闭页签。 */
export async function closeAgentTab(tabId: string): Promise<void> {
  await closeBrowserPanelTab(tabId);
}

/** 端口是否可用于 CDP（前端 / 诊断轮询用）。 */
export async function isPanelPortReachable(): Promise<boolean> {
  return probeDebugPort(getPanelPortState().port);
}

/** 退出清理：断开 CDP、撤掉调试参数、清空注册表。 */
export async function shutdownBrowserPanel(): Promise<void> {
  if (reconcileTimer) clearInterval(reconcileTimer);
  if (titleTimer) clearInterval(titleTimer);
  reconcileTimer = null;
  titleTimer = null;
  await driver.disconnect();
  registry.closeAll();
  resetPanelPort();
  logEvent({
    level: "info",
    source: "browser",
    event: "browser.panel.shutdown",
    message: "面板浏览器已关闭",
  });
}
