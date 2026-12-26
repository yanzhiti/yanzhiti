/**
 * canonical HTML → PDF（本地无头 Chromium）。
 *
 * 参考项目里已有的 Playwright 用法（`agent-browser.ts`）：playwright 是 optional
 * dependency，用变量 specifier 的动态 import 懒加载，避免打包器把它塞进应用；
 * 浏览器二进制不属于应用安装包，所以按「用户指定路径 → 系统 Edge → 系统 Chrome →
 * Playwright 自带 Chromium」依次尝试，哪个能用用哪个，并把成功的方式缓存下来。
 *
 * 整个过程只处理本地字符串，不访问任何远程 URL。
 */

import { getSetting } from "../db/settings";

/** Playwright 的最小类型面（不 import 它的 d.ts，避免打包器追踪）。 */
type PwPage = {
  setContent(html: string, opts?: { waitUntil?: string; timeout?: number }): Promise<unknown>;
  evaluate(script: string): Promise<unknown>;
  emulateMedia(opts: { media: string }): Promise<void>;
  pdf(opts: Record<string, unknown>): Promise<Uint8Array>;
  close(): Promise<void>;
};
type PwBrowser = {
  newPage(): Promise<PwPage>;
  close(): Promise<void>;
};
type PwModule = {
  chromium: {
    launch(opts: {
      headless?: boolean;
      args?: string[];
      channel?: string;
      executablePath?: string;
    }): Promise<PwBrowser>;
  };
};

let cachedModule: PwModule | null = null;
let cachedLaunch: Record<string, unknown> | null = null;

async function loadPlaywright(): Promise<PwModule> {
  if (cachedModule) return cachedModule;
  // 变量 specifier 的动态 import：打包器无法静态追踪（不会把 playwright 打进
  // bundle），运行时才解析 —— 与 agent-browser.ts 同一手法。
  const specifier = "playwright";
  const mod = (await import(specifier)) as unknown as PwModule;
  cachedModule = mod;
  return cachedModule;
}

function launchCandidates(): Record<string, unknown>[] {
  const common = {
    headless: true,
    args: ["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--no-first-run"],
  };
  const out: Record<string, unknown>[] = [];
  // 用户在设置里显式指定了浏览器：先试它。
  let configured = "";
  try {
    configured = getSetting("AGENT_PLAYWRIGHT_EXECUTABLE")?.trim() ?? "";
  } catch {
    configured = "";
  }
  if (configured) out.push({ ...common, executablePath: configured });
  // Windows 自带 Edge：省掉几百 MB 的 Chromium 下载，绝大多数用户走这条。
  out.push({ ...common, channel: "msedge" });
  out.push({ ...common, channel: "chrome" });
  out.push(common);
  return out;
}

export class PdfEngineUnavailableError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "PdfEngineUnavailableError";
  }
}

async function launchBrowser(pw: PwModule): Promise<PwBrowser> {
  const candidates = cachedLaunch ? [cachedLaunch, ...launchCandidates()] : launchCandidates();
  const failures: string[] = [];
  for (const opts of candidates) {
    try {
      const browser = await pw.chromium.launch(
        opts as Parameters<PwModule["chromium"]["launch"]>[0],
      );
      cachedLaunch = opts;
      return browser;
    } catch (e) {
      failures.push(
        `${opts.executablePath ?? opts.channel ?? "chromium"}: ${e instanceof Error ? e.message : String(e)}`,
      );
    }
  }
  throw new PdfEngineUnavailableError(
    `找不到可用的无头浏览器（已尝试系统 Edge / Chrome / Playwright Chromium）。` +
      `可安装 Chromium：bunx playwright install chromium，或在设置里指定 AGENT_PLAYWRIGHT_EXECUTABLE。` +
      `\n${failures.slice(0, 3).join("\n")}`,
  );
}

/** 把完整 HTML 字符串渲染成 A4 PDF 字节。 */
export async function renderPdf(html: string): Promise<Uint8Array> {
  const pw = await loadPlaywright();
  const browser = await launchBrowser(pw);
  let page: PwPage | null = null;
  try {
    page = await browser.newPage();
    await page.setContent(html, { waitUntil: "load", timeout: 30_000 });
    // 字体与内联 SVG 就绪后再分页，避免中文落在半页 / 图表只画一半。
    await page.evaluate(
      "Promise.all([document.fonts.ready, Promise.all(Array.from(document.images).filter(i => !i.complete).map(i => new Promise(r => { i.onload = r; i.onerror = r; })))]).then(() => true)",
    );
    await page.emulateMedia({ media: "print" });
    return await page.pdf({
      format: "A4",
      printBackground: true,
      preferCSSPageSize: false,
      margin: { top: "16mm", right: "14mm", bottom: "18mm", left: "14mm" },
    });
  } finally {
    try {
      await page?.close();
    } catch {
      // 页面可能已经随浏览器一起关闭，忽略。
    }
    try {
      await browser.close();
    } catch {
      // 同上。
    }
  }
}
