/**
 * Agent 浏览器控制工具：基于 Playwright 的浏览器自动化。
 *
 * 为什么需要这个模块：
 * `web_fetch` 只能 GET + 去标签返回纯文本——不能点击按钮、填表单、上传文件、
 * 处理登录。用户经常需要 Agent 在网页里操作（发布内容、填表格、抓需要 JS 渲染
 * 才能看到的页面），没有浏览器控制就只能让用户自己手工点。
 *
 * 设计：
 * - 单例浏览器进程：lazy init，跨工具调用复用同一个 browser context（登录态、
 *   Cookie 不丢）；
 * - 所有页面都在会话右侧「浏览器」面板里：用户看得到 Agent 在做什么，也能在
 *   需要时手动辅助（比如扫码登录）；
 * - 没有独立 Chromium 回退：面板不可用时直接给 Agent 可操作的错误，不弹新窗口；
 * - 每个操作是一个 `action`：navigate / click / type / screenshot / get_text /
 *   get_html / wait / upload / evaluate / select / press / scroll / close；
 * - 超时控制、错误处理、统一日志。
 *
 * 安全：
 * - browser_control 是 gated tool（权限层要弹窗）；
 * - `evaluate` 执行任意 JS —— 在权限描述里标明风险，弹窗里能看到代码；
 * - 上传文件的路径要过路径校验（不能上传凭据目录里的文件）。
 */
import { existsSync, statSync } from "fs";
import { Type } from "typebox";
import type { AgentToolResult } from "@earendil-works/pi-agent-core";

import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import {
  assertReadable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";
import {
  acquireAgentPage,
  type AgentPanelOpenResult,
  checkAgentNavigation,
  closeAgentTab,
  ensureAgentPanelTab,
  noteAgentPageState,
  shutdownBrowserPanel,
  type AgentPageHandle,
} from "./browser-panel";
import { sanitizeUrl } from "./browser-policy";

/**
 * page 来自 browser-panel 的 CDP driver（driver 自己动态加载 Playwright），
 * 这里只声明本文件用到的 Page 接口。
 */

type PlaywrightPage = {
  goto(url: string, opts?: { waitUntil?: string; timeout?: number }): Promise<unknown>;
  click(selector: string, opts?: { timeout?: number }): Promise<void>;
  fill(selector: string, text: string, opts?: { timeout?: number }): Promise<void>;
  type(selector: string, text: string, opts?: { delay?: number }): Promise<void>;
  press(selector: string, key: string): Promise<void>;
  selectOption(selector: string, values: string | string[]): Promise<string[]>;
  waitForSelector(selector: string, opts?: { timeout?: number; state?: string }): Promise<unknown>;
  waitForTimeout(ms: number): Promise<void>;
  screenshot(opts?: { fullPage?: boolean; type?: string }): Promise<Buffer>;
  content(): Promise<string>;
  title(): Promise<string>;
  url(): string;
  evaluate(fn: string | ((...args: unknown[]) => unknown), ...args: unknown[]): Promise<unknown>;
  setInputFiles(
    selector: string,
    files: string | string[] | { name: string; mimeType: string; buffer: Buffer }[],
  ): Promise<void>;
  setViewportSize(opts: { width: number; height: number }): Promise<void>;
  on(event: "close", fn: () => void): void;
  close(): Promise<void>;
};

// ---------------------------------------------------------------------------
// 单例管理
// ---------------------------------------------------------------------------

/**
 * 浏览器会话，跨工具调用复用。
 * page 一定来自右侧「浏览器」面板的 WebView2（CDP 附着）；
 * 页面生命周期归主进程面板，Agent 只持有操作句柄。
 */
type BrowserSession = {
  page: PlaywrightPage;
  panel: AgentPageHandle;
};

/** 可注入依赖：单测不必真开 WebView2 / CDP，也能验证自愈与严格不回退。 */
export type BrowserToolDeps = {
  ensurePanelTab?: (preferredTabId?: string | null) => Promise<AgentPanelOpenResult>;
  acquirePage?: typeof acquireAgentPage;
};

let toolDeps: BrowserToolDeps = {};

/**
 * 浏览器进程已死（崩溃 / 被杀 / 连接丢失）的典型错误文案特征。
 * Playwright 抛这类错误时代表底层连接已断 —— 清空会话让下次调用自动重建，
 * 并给用户可操作的提示而不是原始的 "Target page has been closed"。
 */
const BROWSER_DEAD_RE =
  /has been closed|Target.*closed|Connection.*closed|Browser.*closed|Protocol error/i;

let session: BrowserSession | null = null;
let initPromise: Promise<BrowserSession> | null = null;
/** 本次工具调用请求的面板页签（只在建立新会话时生效）。 */
let preferredTabIdForInit: string | null = null;

/** 释放面板会话（不关闭页面，页面属于用户的右侧面板）。 */
function releasePanelSession(): void {
  if (!session?.panel) return;
  try {
    session.panel.release();
  } catch {
    // 页签可能已关闭。
  }
  session = null;
  initPromise = null;
  pageSnapshot = null;
}

/** 浏览器操作超时（毫秒），默认 30 秒。 */
function browserTimeout(): number {
  const raw = Number(getSetting("AGENT_BROWSER_TIMEOUT_MS"));
  if (Number.isFinite(raw) && raw > 0) return Math.min(raw, 120_000);
  return 30_000;
}

/**
 * 获取或创建浏览器会话。
 *
 * 没有可操作的面板标签时先自愈建一个（并显现右侧页签），再附着 CDP。
 * 面板不可用 / 附着失败都直接抛给 Agent，绝不启动独立浏览器。
 */
async function getSession(): Promise<BrowserSession> {
  if (session) {
    // 指定了别的面板页签：先把当前面板会话放开，再重新附着。
    if (preferredTabIdForInit && session.panel.tabId !== preferredTabIdForInit) {
      releasePanelSession();
    } else {
      return session;
    }
  }
  if (initPromise) return initPromise;

  const pending = (async () => {
    const ready = await (toolDeps.ensurePanelTab ?? ensureAgentPanelTab)(preferredTabIdForInit);
    if (!ready.ok) throw new Error(ready.error);

    // 附着右侧面板的 WebView2（CDP）。Agent 读写的页面就是用户眼前那一页。
    const acquired = await (toolDeps.acquirePage ?? acquireAgentPage)(preferredTabIdForInit);
    if (acquired.ok) {
      const page = acquired.handle.page as PlaywrightPage;
      page.on("close", () => {
        if (session?.panel.tabId === acquired.handle.tabId) {
          session = null;
          initPromise = null;
          pageSnapshot = null;
        }
      });
      const next: BrowserSession = { page, panel: acquired.handle };
      session = next;
      logEvent({
        level: "info",
        source: "agent",
        event: "browser.session.ready",
        message: `浏览器已就绪（右侧面板 CDP，页签 ${acquired.handle.tabId}）`,
        detail: { tabId: acquired.handle.tabId, owner: acquired.handle.owner },
      });
      return next;
    }
    if (!acquired.fallback) {
      // 明确的门禁理由（敏感页）：原样告诉 Agent。
      throw new Error(acquired.error);
    }
    throw new Error(
      `无法附着右侧浏览器面板（${acquired.reason}）。请确认会话右侧的「浏览器」页签已打开，` +
        "以及「设置 → Agent 能力 → 面板浏览器」已启用；Agent 不会改用独立浏览器。",
    );
  })();
  initPromise = pending;

  try {
    return await pending;
  } finally {
    initPromise = null;
  }
}

/** 关闭浏览器会话（只放开面板页签的控制权，不关用户的页面）。 */
async function closeSession(): Promise<void> {
  if (!session) return;
  const s = session;
  session = null;
  initPromise = null;
  pageSnapshot = null;
  try {
    s.panel.release();
  } catch {
    // 页签可能已关闭。
  }
  logEvent({
    level: "info",
    source: "agent",
    event: "browser.session.closed",
    message: "已停止控制面板页签（页面保持打开）",
  });
}

// ---------------------------------------------------------------------------
// 页面快照（JEV 操作决策器的决策依据 + Guard 的状态基准）
// ---------------------------------------------------------------------------

/**
 * 最近一次操作成功后的页面状态投影。Policy Facade（agent-policy-model.ts）
 * 把它编译成封闭动作菜单；执行前的 Guard 用 generation 校验页面未变
 * （决策到执行之间页面可能被脚本/跳转改掉 —— TOCTOU 防护）。
 */
export type BrowserPageSnapshot = {
  url: string;
  title: string;
  /** 每次快照更新递增：Guard 比对决策时的 generation 与执行时的是否一致。 */
  generation: number;
  capturedAt: number;
  /** 页面上可交互控件的保守投影（≤60 个，菜单编译再截到 30）。 */
  elements: {
    selector: string;
    text: string;
    role: string;
    kind: "click" | "input" | "link" | "select";
  }[];
};

let pageSnapshot: BrowserPageSnapshot | null = null;
let snapshotGeneration = 0;

/** 当前页面快照（无浏览器会话或尚未操作过 → null）。 */
export function getBrowserPageSnapshot(): BrowserPageSnapshot | null {
  return pageSnapshot;
}

/**
 * 浏览器侧控件提取脚本：可见的 a/button/input/select/textarea/[role] 节点 →
 * { selector, text, role, kind }。selector 优先 id / data-testid / name，
 * 兜底 nth-of-type 路径 —— LLM 的 browser_control 也用同款 selector 语法。
 */
const SNAPSHOT_EXTRACT = `(() => {
  const out = [];
  const nodes = document.querySelectorAll('a[href], button, input, select, textarea, [role="button"], [role="link"], [role="tab"], [contenteditable="true"]');
  for (const el of nodes) {
    if (out.length >= 60) break;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) continue;
    const tag = el.tagName.toLowerCase();
    if (tag === "input" && (el.type === "hidden" || el.type === "file")) continue;
    let selector = "";
    if (el.id) selector = "#" + CSS.escape(el.id);
    else if (el.getAttribute("data-testid")) selector = tag + '[data-testid="' + el.getAttribute("data-testid") + '"]';
    else if (el.getAttribute("name")) selector = tag + '[name="' + el.getAttribute("name") + '"]';
    else {
      let path = "";
      let node = el;
      for (let depth = 0; depth < 4 && node && node !== document.body; depth++) {
        const parent = node.parentElement;
        if (!parent) break;
        const siblings = Array.from(parent.children).filter((c) => c.tagName === node.tagName);
        const idx = siblings.indexOf(node) + 1;
        path = node.tagName.toLowerCase() + (siblings.length > 1 ? ":nth-of-type(" + idx + ")" : "") + (path ? " > " + path : "");
        node = parent;
      }
      selector = path || tag;
    }
    const text = (el.innerText || el.value || el.getAttribute("aria-label") || el.getAttribute("placeholder") || "").trim().replace(/\\s+/g, " ").slice(0, 40);
    const role = el.getAttribute("role") || el.tagName.toLowerCase();
    let kind = "click";
    if (tag === "a") kind = "link";
    else if (tag === "select") kind = "select";
    else if (tag === "input" || tag === "textarea" || el.isContentEditable) kind = "input";
    out.push({ selector, text, role, kind });
  }
  return out;
})()`;

/** 操作成功后刷新快照（失败不影响主流程 —— 快照只是决策辅助）。 */
async function refreshPageSnapshot(): Promise<void> {
  if (!session) return;
  try {
    const raw = (await session.page.evaluate(SNAPSHOT_EXTRACT)) as unknown;
    const elements = Array.isArray(raw)
      ? (raw as BrowserPageSnapshot["elements"]).filter(
          (e) => e && typeof e.selector === "string" && e.selector.length > 0,
        )
      : [];
    snapshotGeneration += 1;
    pageSnapshot = {
      url: session.page.url(),
      title: await session.page.title(),
      generation: snapshotGeneration,
      capturedAt: Date.now(),
      elements,
    };
    // 面板页签：把 Agent 看到的 URL / 标题同步回面板注册表（地址栏与标签条）。
    if (session.panel)
      noteAgentPageState(session.panel.tabId, pageSnapshot.url, pageSnapshot.title);
  } catch {
    // 页面正在跳转/导航中断时 evaluate 可能抛错：保留上一份快照即可。
  }
}

// ---------------------------------------------------------------------------
// 操作实现
// ---------------------------------------------------------------------------

/** 操作结果：成功时带文本和可选截图（base64）。 */
type ActionResult = {
  text: string;
  screenshot?: string;
};

/** 导航到 URL。 */
async function actNavigate(url: string): Promise<ActionResult> {
  const s = await getSession();
  // 会话只可能是面板会话：协议 / 回环 / 私网 / 敏感页都由面板 policy 决定。
  const gate = checkAgentNavigation(s.panel.tabId, url);
  if (!gate.ok) return { text: `拒绝导航：${gate.error}` };
  const timeout = browserTimeout();
  await s.page.goto(gate.url, { waitUntil: "domcontentloaded", timeout });

  // 重定向逐跳：Playwright 在 goto 内部跟随，这里对最终落地地址再判一次。
  const landed = s.page.url();
  const landGate = checkAgentNavigation(s.panel.tabId, landed);
  if (!landGate.ok) {
    await s.page.goto("about:blank").catch(() => undefined);
    return { text: `拒绝导航：重定向落地地址被拒绝（${sanitizeUrl(landed)}）` };
  }
  const title = await s.page.title();
  return {
    text: `已导航到 ${sanitizeUrl(landed)}\n页面标题：${title}`,
  };
}

/** 点击元素。 */
async function actClick(selector: string): Promise<ActionResult> {
  const s = await getSession();
  const timeout = browserTimeout();
  await s.page.click(selector, { timeout });
  return { text: `已点击元素：${selector}` };
}

/** 在元素中填入文本（覆盖原有内容）。 */
async function actType(selector: string, text: string, pressEnter: boolean): Promise<ActionResult> {
  const s = await getSession();
  const timeout = browserTimeout();
  await s.page.fill(selector, text, { timeout });
  if (pressEnter) {
    await s.page.press(selector, "Enter");
  }
  return {
    text: `已在 ${selector} 中输入文本（${text.length} 字符）${pressEnter ? "并按了回车" : ""}`,
  };
}

/** 模拟键盘按键。 */
async function actPress(selector: string, key: string): Promise<ActionResult> {
  const s = await getSession();
  await s.page.press(selector, key);
  return { text: `已在 ${selector} 上按了 ${key}` };
}

/** 下拉选择。 */
async function actSelect(selector: string, values: string[]): Promise<ActionResult> {
  const s = await getSession();
  const selected = await s.page.selectOption(selector, values);
  return { text: `已在 ${selector} 中选择了：${selected.join(", ")}` };
}

/** 截图并返回 base64（附带到工具结果，让视觉模型能"看到"页面）。 */
async function actScreenshot(fullPage: boolean): Promise<ActionResult> {
  const s = await getSession();
  const buf = await s.page.screenshot({ fullPage });
  if (!buf || buf.length === 0) {
    return { text: `截图失败：返回了空数据（页面可能已关闭或渲染超时）。` };
  }
  const title = await s.page.title();
  const url = s.page.url();
  return {
    text: `截图成功（页面：${title}，URL：${url}，${fullPage ? "整页" : "可视区域"}，${buf.length} 字节）`,
    screenshot: buf.toString("base64"),
  };
}

/** 获取页面的文本内容（去 HTML 标签）。 */
async function actGetText(): Promise<ActionResult> {
  const s = await getSession();
  const html = await s.page.content();
  const text = htmlToText(html);
  const url = s.page.url();
  return {
    text: `页面文本内容（URL：${url}）：\n${text.slice(0, 12_000)}`,
  };
}

/** 获取页面的 HTML 源码。 */
async function actGetHtml(): Promise<ActionResult> {
  const s = await getSession();
  const html = await s.page.content();
  const url = s.page.url();
  return {
    text: `页面 HTML（URL：${url}）：\n${html.slice(0, 12_000)}`,
  };
}

/** 等待元素出现或超时。 */
async function actWait(selector: string, timeoutMs: number): Promise<ActionResult> {
  const s = await getSession();
  const timeout = Math.min(timeoutMs || browserTimeout(), 120_000);
  if (selector) {
    await s.page.waitForSelector(selector, { timeout });
    return { text: `元素 ${selector} 已出现（等待了 ≤${timeout}ms）` };
  }
  await s.page.waitForTimeout(timeout);
  return { text: `已等待 ${timeout}ms` };
}

/** 上传文件到 file input 元素。 */
async function actUpload(
  ctx: ToolContext,
  selector: string,
  files: string[],
): Promise<ActionResult> {
  const s = await getSession();
  // 校验每个文件路径：必须存在且可读，且不是凭据目录。
  const resolved: string[] = [];
  for (const f of files) {
    const target = resolvePath(ctx.workspace, f);
    assertReadable(ctx, target);
    if (!existsSync(target)) throw new Error(`文件不存在：${target}`);
    if (!statSync(target).isFile()) throw new Error(`不是文件：${target}`);
    resolved.push(target);
  }
  await s.page.setInputFiles(selector, resolved);
  return {
    text: `已上传 ${resolved.length} 个文件到 ${selector}：\n${resolved.join("\n")}`,
  };
}

/** 执行 JavaScript 并返回结果。 */
async function actEvaluate(code: string): Promise<ActionResult> {
  const s = await getSession();
  const result = await s.page.evaluate(code);
  const text = typeof result === "string" ? result : JSON.stringify(result, null, 2);
  return {
    text: `执行结果：${text?.slice(0, 8_000) ?? "(undefined)"}`,
  };
}

/** 滚动页面。 */
async function actScroll(direction: "up" | "down", amount: number): Promise<ActionResult> {
  const s = await getSession();
  const pixels = amount || 500;
  const dy = direction === "down" ? pixels : -pixels;
  await s.page.evaluate(`window.scrollBy(0, ${dy})`);
  return { text: `已向${direction === "down" ? "下" : "上"}滚动 ${pixels} 像素` };
}

// ---------------------------------------------------------------------------
// 工具定义
// ---------------------------------------------------------------------------

/** 极简 HTML → 文本：与 web_fetch 的 htmlToText 保持一致。 */
function htmlToText(html: string): string {
  return html
    .replace(/<script[\s\S]*?<\/script>/gi, " ")
    .replace(/<style[\s\S]*?<\/style>/gi, " ")
    .replace(/<noscript[\s\S]*?<\/noscript>/gi, " ")
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/<\/(p|div|section|article|li|tr|h[1-6])>/gi, "\n")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/[ \t\u00a0]+/g, " ")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

/**
 * browser_control 工具：让 Agent 能控制浏览器。
 *
 * 这是一个 gated tool（需要权限放行）：浏览器自动化有副作用——可以在网页里
 * 点击、输入、上传文件，权限层应当让用户知晓。
 *
 * 操作列表：
 * - navigate: 导航到 URL
 * - click: 点击元素（CSS 选择器）
 * - type: 在元素中输入文本（覆盖；可选按回车）
 * - press: 模拟键盘按键
 * - select: 下拉选择
 * - screenshot: 截图（返回 base64 图片，视觉模型能"看到"页面）
 * - get_text: 获取页面文本内容
 * - get_html: 获取页面 HTML 源码
 * - wait: 等待元素出现或固定时间
 * - upload: 上传文件到 file input
 * - evaluate: 执行 JavaScript
 * - scroll: 滚动页面
 * - close: 关闭浏览器
 *
 * 浏览器会话是单例：跨调用复用同一个浏览器进程和上下文（登录态不丢）。
 * 首次调用时 lazy init Playwright（需要安装，未安装时给出指引）。
 */
export function createBrowserControl(ctx: ToolContext, deps: BrowserToolDeps = {}): BuiltTool {
  toolDeps = deps;
  return {
    name: "browser_control",
    label: "Browser control",
    description:
      "Control a browser using Playwright. The browser session persists across calls " +
      "(login state and cookies are kept). Use it for web pages that require interaction: " +
      "clicking buttons, filling forms, uploading files, logging in, or reading JS-rendered content.\n" +
      "Actions:\n" +
      "- navigate: Go to a URL.\n" +
      "- click: Click an element by CSS selector.\n" +
      "- type: Fill text into an input (overwrites; set press_enter=true to submit).\n" +
      "- press: Press a keyboard key on an element.\n" +
      "- select: Select option(s) in a <select> dropdown.\n" +
      "- screenshot: Take a screenshot (returns an image you can see).\n" +
      "- get_text: Get the page's visible text content.\n" +
      "- get_html: Get the page's HTML source.\n" +
      "- wait: Wait for an element to appear, or a fixed number of ms.\n" +
      "- upload: Upload file(s) to a file input element.\n" +
      "- evaluate: Run JavaScript on the page and get the result.\n" +
      "- scroll: Scroll the page up or down.\n" +
      "- close: Close the browser session.\n\n" +
      "Tips:\n" +
      "- Use screenshot to see what the page looks like before clicking.\n" +
      "- CSS selectors: use the same syntax as document.querySelector.\n" +
      "- For login pages: navigate there, let the user log in (they can see the browser), " +
      "then continue with click/type.\n" +
      "- All pages live in the right-side browser panel so the user can see and assist (e.g. logins).\n" +
      "- If the panel browser is disabled or unavailable the tool fails with an actionable error; " +
      "it never opens a separate standalone browser window.",
    parameters: Type.Object({
      action: Type.String({
        description:
          "The action to perform: navigate | click | type | press | select | screenshot | " +
          "get_text | get_html | wait | upload | evaluate | scroll | close",
      }),
      url: Type.Optional(Type.String({ description: "URL to navigate to (for action=navigate)." })),
      selector: Type.Optional(
        Type.String({
          description:
            "CSS selector for the target element (for click / type / press / select / upload / wait).",
        }),
      ),
      text: Type.Optional(Type.String({ description: "Text to type (for action=type)." })),
      key: Type.Optional(
        Type.String({
          description:
            "Keyboard key to press (for action=press). E.g. Enter, Tab, Escape, ArrowDown.",
        }),
      ),
      values: Type.Optional(
        Type.Array(Type.String(), {
          description: "Values to select (for action=select).",
        }),
      ),
      files: Type.Optional(
        Type.Array(Type.String(), {
          description:
            "File paths to upload (for action=upload). Paths relative to workspace or absolute.",
        }),
      ),
      code: Type.Optional(
        Type.String({
          description:
            "JavaScript code to evaluate on the page (for action=evaluate). " +
            "Runs in the page context. Return a value to get it back.",
        }),
      ),
      full_page: Type.Optional(
        Type.Boolean({
          description: "Screenshot the full page, not just the viewport (for action=screenshot).",
        }),
      ),
      wait_ms: Type.Optional(
        Type.Number({
          description:
            "Milliseconds to wait (for action=wait when no selector is given). Default 3000.",
        }),
      ),
      direction: Type.Optional(
        Type.String({
          description: "Scroll direction: up or down (for action=scroll). Default down.",
        }),
      ),
      amount: Type.Optional(
        Type.Number({
          description: "Pixels to scroll (for action=scroll). Default 500.",
        }),
      ),
      press_enter: Type.Optional(
        Type.Boolean({
          description: "After typing, press Enter to submit (for action=type). Default false.",
        }),
      ),
      tab: Type.Optional(
        Type.String({
          description:
            "Optional panel tab id to operate on. Only tabs owned by the Agent or handed over " +
            "by the user are allowed; without it the active agent-controlled panel tab is used.",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: {
        action: string;
        url?: string;
        selector?: string;
        text?: string;
        key?: string;
        values?: string[];
        files?: string[];
        code?: string;
        full_page?: boolean;
        wait_ms?: number;
        direction?: string;
        amount?: number;
        press_enter?: boolean;
        tab?: string;
      },
      signal?: AbortSignal,
    ): Promise<AgentToolResult<any>> => {
      preferredTabIdForInit = params.tab?.trim() || null;
      try {
        // abort 时快速返回
        if (signal?.aborted) {
          return errorResult("browser_control 已中止。");
        }

        const action = params.action?.trim();
        if (!action) return errorResult("browser_control 需要 action 参数。");

        logEvent({
          level: "info",
          source: "agent",
          event: "browser.action",
          message: `browser_control: ${action}`,
          // S5：日志只留 origin+pathname，query 里的 code/state/token 等一律剔除。
          detail: {
            action,
            selector: params.selector,
            tab: params.tab,
            url: params.url ? sanitizeUrl(params.url) : undefined,
          },
        });

        // close 不需要 session
        if (action === "close") {
          if (session?.panel) {
            const panel = session.panel;
            releasePanelSession();
            if (panel.owner === "agent") {
              await closeAgentTab(panel.tabId);
              return textResult("已关闭 Agent 的面板标签页。");
            }
            return textResult("已停止控制面板标签页（页面保持打开）。");
          }
          await closeSession();
          return textResult("浏览器已关闭。");
        }

        let result: ActionResult;

        switch (action) {
          case "navigate": {
            const url = params.url?.trim();
            if (!url) return errorResult("navigate 需要 url 参数。");
            result = await actNavigate(url);
            break;
          }
          case "click": {
            const selector = params.selector?.trim();
            if (!selector) return errorResult("click 需要 selector 参数。");
            result = await actClick(selector);
            break;
          }
          case "type": {
            const selector = params.selector?.trim();
            if (!selector) return errorResult("type 需要 selector 参数。");
            const text = params.text ?? "";
            result = await actType(selector, text, params.press_enter === true);
            break;
          }
          case "press": {
            const selector = params.selector?.trim();
            if (!selector) return errorResult("press 需要 selector 参数。");
            const key = params.key?.trim();
            if (!key) return errorResult("press 需要 key 参数。");
            result = await actPress(selector, key);
            break;
          }
          case "select": {
            const selector = params.selector?.trim();
            if (!selector) return errorResult("select 需要 selector 参数。");
            const values = params.values ?? [];
            if (values.length === 0) return errorResult("select 需要 values 参数。");
            result = await actSelect(selector, values);
            break;
          }
          case "screenshot": {
            result = await actScreenshot(params.full_page === true);
            break;
          }
          case "get_text": {
            result = await actGetText();
            break;
          }
          case "get_html": {
            result = await actGetHtml();
            break;
          }
          case "wait": {
            const timeoutMs = params.wait_ms ?? 3000;
            result = await actWait(params.selector?.trim() ?? "", timeoutMs);
            break;
          }
          case "upload": {
            const selector = params.selector?.trim();
            if (!selector) return errorResult("upload 需要 selector 参数。");
            const files = params.files ?? [];
            if (files.length === 0) return errorResult("upload 需要 files 参数（文件路径数组）。");
            result = await actUpload(ctx, selector, files);
            break;
          }
          case "evaluate": {
            const code = params.code?.trim();
            if (!code) return errorResult("evaluate 需要 code 参数（JavaScript 代码）。");
            result = await actEvaluate(code);
            break;
          }
          case "scroll": {
            const direction = (params.direction?.trim() ?? "down") as "up" | "down";
            result = await actScroll(direction, params.amount ?? 500);
            break;
          }
          default:
            return errorResult(
              `未知 action：${action}。可用：navigate / click / type / press / select / screenshot / get_text / get_html / wait / upload / evaluate / scroll / close`,
            );
        }

        // 操作成功后刷新页面快照：JEV 操作决策器的下一次决策以最新状态为基准。
        await refreshPageSnapshot();

        // 截图作为图片内容块附带在结果里，视觉模型能"看到"页面。
        if (result.screenshot) {
          return {
            content: [
              { type: "text" as const, text: result.text },
              {
                type: "image" as const,
                data: result.screenshot,
                mimeType: "image/png",
              },
            ],
            details: { action },
          };
        }

        return textResult(result.text);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        // 浏览器进程已死：清空会话让下次调用自动重建，并给用户可操作的提示。
        if (BROWSER_DEAD_RE.test(msg)) {
          session = null;
          initPromise = null;
          pageSnapshot = null;
          logEvent({
            level: "warn",
            source: "agent",
            event: "browser.session.dead",
            message: `浏览器会话已断开：${msg.slice(0, 200)}（已清理，下次操作自动重建）`,
          });
          return errorResult(
            `浏览器已断开（可能崩溃或被关闭）。请重新执行该操作，浏览器将自动重建。`,
          );
        }
        logEvent({
          level: "warn",
          source: "agent",
          event: "browser.action.failed",
          message: `browser_control 失败：${msg}`,
        });
        return errorResult(`browser_control 失败：${msg}`);
      } finally {
        preferredTabIdForInit = null;
      }
    },
  };
}

/** 浏览器工具集（目前只有一个，但留出扩展空间——未来可能加 tab 管理）。 */
export function buildBrowserTools(ctx: ToolContext, deps: BrowserToolDeps = {}): BuiltTool[] {
  // 设置项 AGENT_BROWSER_ENABLED 控制是否注册浏览器工具（同时控制面板开关）。
  if (getSetting("AGENT_BROWSER_ENABLED") === "0") return [];
  return [createBrowserControl(ctx, deps)];
}

/** 关闭浏览器会话（应用退出时调）。 */
export async function cleanupBrowser(): Promise<void> {
  await closeSession();
  // 面板宿主的调试端口 / CDP 连接也要一起收掉（只影响浏览器子系统，不动用户页签数据）。
  await shutdownBrowserPanel();
}
