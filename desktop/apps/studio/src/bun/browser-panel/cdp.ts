/**
 * 面板浏览器的 CDP 驱动（Windows 实现）。
 *
 * 通过 Playwright `connectOverCDP` 附着到**面板自己的** WebView2 浏览器进程
 * （127.0.0.1 上由 port.ts 打开的随机调试端口），把每个面板页签映射到一个
 * Playwright Page。附着失败由上层给 Agent 明确错误，不回退独立浏览器。
 *
 * 这里保持一个轻量 driver 接口（`PanelDriver`），以后要换 CEF / JS 桥只改实现。
 */
import { logEvent } from "../app-log";
import { isUserFacingUrl } from "./policy";
import type { BrowserPanelTab } from "./registry";

type CdpPage = {
  url(): string;
  title(): Promise<string>;
  isClosed(): boolean;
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
  evaluate(fn: string | ((...args: unknown[]) => unknown), ...args: unknown[]): Promise<unknown>;
  setInputFiles(
    selector: string,
    files: string | string[] | { name: string; mimeType: string; buffer: Buffer }[],
  ): Promise<void>;
  setViewportSize(opts: { width: number; height: number }): Promise<void>;
  mainFrame?(): unknown;
  on(event: "close", fn: () => void): void;
  on(event: "load" | "framenavigated", fn: (arg: unknown) => void): void;
};

type CdpContext = {
  pages(): CdpPage[];
  newCDPSession(
    page: CdpPage,
  ): Promise<{ send(method: string, params?: Record<string, unknown>): Promise<unknown> }>;
};

type CdpBrowser = {
  contexts(): CdpContext[];
  on(event: "disconnected", fn: () => void): void;
  close(): Promise<void>;
};

type PlaywrightModule = {
  chromium: {
    connectOverCDP(
      endpointURL: string,
      opts?: { timeout?: number; headers?: Record<string, string> },
    ): Promise<CdpBrowser>;
  };
};

/** 可替换的 driver 接口（当前只有 Windows CDP 一份实现）。 */
export interface PanelDriver {
  readonly kind: string;
  ensureConnected(): Promise<boolean>;
  resolvePage(tab: BrowserPanelTab, opts?: { timeoutMs?: number }): Promise<CdpPage | null>;
  pageForTab(tabId: string): CdpPage | null;
  releaseTab(tabId: string): void;
  disconnect(): Promise<void>;
}

let pwModule: PlaywrightModule | null = null;

async function loadPlaywright(): Promise<PlaywrightModule> {
  if (pwModule) return pwModule;
  // 变量 specifier：打包器无法静态追踪，运行时标准 ESM 解析。
  const specifier = "playwright";
  const mod = (await (import(specifier) as Promise<unknown>)) as PlaywrightModule;
  pwModule = mod;
  return mod;
}

/** 单个 tab → page 的映射：URL 匹配优先，避免"两个同名页面"时来回跳。 */
function normalizeForMatch(raw: string): string {
  try {
    const url = new URL(raw);
    return `${url.origin}${url.pathname}`;
  } catch {
    return raw;
  }
}

export function createWindowsCdpDriver(options: {
  getPort: () => number | null;
  onRegistryUrlChanged?: (tabId: string, url: string, title: string) => void;
}): PanelDriver {
  let browser: CdpBrowser | null = null;
  let context: CdpContext | null = null;
  let connecting: Promise<boolean> | null = null;
  const pageByTab = new Map<string, CdpPage>();

  async function connect(): Promise<boolean> {
    const port = options.getPort();
    if (!port) return false;
    const pw = await loadPlaywright();
    const next = await pw.chromium.connectOverCDP(`http://127.0.0.1:${port}`, { timeout: 4000 });
    browser = next;
    browser.on("disconnected", () => {
      browser = null;
      context = null;
      pageByTab.clear();
    });
    context = next.contexts()[0] ?? null;
    if (!context) {
      await next.close().catch(() => undefined);
      browser = null;
      return false;
    }

    // 下载是写操作：面板浏览器 fail-closed（需要下载请走外部浏览器）。
    try {
      const pages = context.pages();
      const firstPage = pages[0];
      if (firstPage) {
        const session = await context.newCDPSession(firstPage);
        await session.send("Browser.setDownloadBehavior", { behavior: "deny" });
      }
    } catch {
      // 部分 WebView2 版本不支持该 CDP 方法；不影响主流程。
    }

    // 页面级导航 / 加载事件 → 把真实 URL 写回注册表（标题由 /json/list 轮询补齐）。
    for (const page of context.pages()) {
      page.on("framenavigated", (frame) => {
        try {
          const candidate = frame as { url?: () => string; parentFrame?: () => unknown } | null;
          // 只认主框架：`framenavigated` 对子框架（广告 iframe、加载失败的子导航）也会触发，
          // 那会把注册表地址顶成 ads.* / chrome-error://chromewebdata/，进而让兜底清扫
          // 把真正的页面 target 当成"多余"反复关闭。
          const main = page.mainFrame?.();
          if (main) {
            if (frame !== main) return;
          } else if (
            typeof candidate?.parentFrame === "function" &&
            candidate.parentFrame() !== null
          ) {
            return;
          }
          const maybeUrl = candidate?.url?.();
          if (!maybeUrl || !isUserFacingUrl(maybeUrl)) return;
          const tabId = tabIdForPage(page);
          if (tabId) options.onRegistryUrlChanged?.(tabId, maybeUrl, "");
        } catch {
          // 事件回调不能把浏览器连接搞崩。
        }
      });
    }

    return true;
  }

  function tabIdForPage(page: CdpPage): string | null {
    for (const [tabId, candidate] of pageByTab) {
      if (candidate === page) return tabId;
    }
    return null;
  }

  async function ensureConnected(): Promise<boolean> {
    if (browser && context) return true;
    if (connecting) return connecting;
    connecting = connect()
      .catch(() => false)
      .finally(() => {
        connecting = null;
      });
    return connecting;
  }

  async function resolvePage(
    tab: BrowserPanelTab,
    opts: { timeoutMs?: number } = {},
  ): Promise<CdpPage | null> {
    const cached = pageByTab.get(tab.id);
    if (cached && !cached.isClosed()) return cached;

    const deadline = Date.now() + (opts.timeoutMs ?? 2500);
    while (Date.now() < deadline) {
      if (!(await ensureConnected()) || !context) return null;
      const pages = context.pages().filter((page) => !page.isClosed());
      const used = new Set(pageByTab.values());
      const target = normalizeForMatch(tab.url);

      let match = pages.find(
        (page) => !used.has(page) && target && normalizeForMatch(page.url()) === target,
      );
      if (!match) match = pages.find((page) => !used.has(page));
      if (!match && pages.length === 1 && !tab.url) match = pages[0];

      if (match) {
        pageByTab.set(tab.id, match);
        match.on("close", () => {
          if (pageByTab.get(tab.id) === match) pageByTab.delete(tab.id);
        });
        return match;
      }
      await new Promise((resolve) => setTimeout(resolve, 150));
    }
    return null;
  }

  return {
    kind: "windows-cdp",
    ensureConnected,
    resolvePage,
    pageForTab: (tabId) => pageByTab.get(tabId) ?? null,
    releaseTab: (tabId) => {
      pageByTab.delete(tabId);
    },
    disconnect: async () => {
      const current = browser;
      browser = null;
      context = null;
      pageByTab.clear();
      if (current) await current.close().catch(() => undefined);
    },
  };
}

/** 面板浏览器附着失败时统一落一条日志（detail 只留原因，绝不放 URL）。 */
export function logAttachFailure(reason: string): void {
  logEvent({
    level: "warn",
    source: "browser",
    event: "browser.panel.attach_failed",
    message: `面板浏览器 CDP 附着失败：${reason}`,
    detail: { reason },
  });
}
