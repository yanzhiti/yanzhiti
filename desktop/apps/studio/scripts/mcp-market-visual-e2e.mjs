/**
 * 插件页（本地工具 / MCP 生态 + OAuth）可视化 E2E。
 *
 * 原理：vite dev server（127.0.0.1:5199）加载真实 mainview 前端；导航前通过
 * addInitScript 注入 Electrobun webview shim —— `window.__electrobun = {}`
 * （Electroview init 需要往上面挂 receiveMessageFromHost）+
 * `window.__electrobunHostBridge.postMessage`（transport.send 的兜底通道），
 * 按方法名回 mock 响应包 `{type:"response", id, success, payload}`。
 * 主进程零参与：目录/安装/OAuth 全部是有状态 mock（安装后本地列表会出现新行、
 * 授权后状态徽标变化），UI 链路（react-query、Dialog、mutation）全真。
 *
 * 产物：逐步截图 + 断言表 + 控制台错误，汇总成自包含 HTML 报告。
 * 运行：node scripts/mcp-market-visual-e2e.mjs（在 apps/studio 下）
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { spawn } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const STUDIO_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const ROOT_DIR = path.resolve(STUDIO_DIR, "..", "..");
const SHOTS_DIR = path.join(STUDIO_DIR, ".tmp-shots", "mcp-market-e2e");
const REPORT_PATH = path.join(ROOT_DIR, "docs", "ui-review", "mcp-market-e2e-report.html");
const DEV_URL = "http://127.0.0.1:5199/";
const CHROME_CANDIDATES = [
  "C:/Users/QQ/.agent-browser/browsers/chrome-win64/chrome.exe",
];

const shot = (name) => path.join(SHOTS_DIR, name);

// ---------------------------------------------------------------- mock 目录

function catalog() {
  const oauthNotion = { authorizationServer: "https://mcp.notion.com", scopes: ["mcp:read", "mcp:write"] };
  const oauthCloudBase = { authorizationServer: "https://tcb-api.cloud.tencent.com", scopes: ["mcp:full"] };
  return [
    { id: "sequential-thinking", name: "Sequential Thinking", publisher: "MCP 社区", category: "推理",
      description: "把复杂任务拆成可回溯的多步推理链，支持分支与修订。", version: "0.6.2",
      auth: "none", transport: "stdio", command: "npx", args: ["-y", "@modelcontextprotocol/server-sequential-thinking"],
      url: "", headers: {}, env: {}, tools: ["sequentialthinking"], installs: 1234, featured: true },
    { id: "fetch", name: "Fetch", publisher: "MCP 社区", category: "网络",
      description: "抓取网页并转成 Markdown 供模型阅读。", version: "0.4.1",
      auth: "none", transport: "stdio", command: "uvx", args: ["mcp-server-fetch"],
      url: "", headers: {}, env: {}, tools: ["fetch"], installs: 900, featured: true },
    { id: "playwright", name: "Playwright", publisher: "Microsoft", category: "自动化",
      description: "驱动真实浏览器完成导航、点击、截图等页面操作。", version: "0.0.30",
      auth: "none", transport: "stdio", command: "npx", args: ["-y", "@playwright/mcp@latest"],
      url: "", headers: {}, env: {}, tools: ["browser_navigate", "browser_click", "browser_snapshot"], installs: 760 },
    { id: "memory", name: "Memory", publisher: "MCP 社区", category: "知识库",
      description: "基于知识图谱的长期记忆存取。", version: "0.7.0",
      auth: "none", transport: "stdio", command: "npx", args: ["-y", "@modelcontextprotocol/server-memory"],
      url: "", headers: {}, env: {}, tools: ["create_entities", "search_nodes"], installs: 512 },
    { id: "github", name: "GitHub", publisher: "GitHub", category: "开发",
      description: "仓库检索、Issue 管理等 GitHub 工具集。", version: "1.2.0",
      auth: "token", transport: "http", command: "", args: [],
      url: "https://api.githubcopilot.com/mcp", headers: {}, env: {},
      credential: { target: "header", key: "Authorization", label: "访问令牌", prefix: "Bearer " },
      tools: ["search", "fetch", "create_issue"], installs: 2100, featured: true },
    { id: "notion", name: "Notion", publisher: "Notion", category: "知识库",
      description: "搜索与读写 Notion 页面、数据库。", version: "1.0.4",
      auth: "oauth", transport: "http", command: "", args: [],
      url: "https://mcp.notion.com/mcp", headers: {}, env: {},
      oauth: oauthNotion,
      credential: { target: "header", key: "Authorization", label: "集成令牌", prefix: "Bearer " },
      tools: ["search", "fetch", "create_page"], installs: 1800, featured: true },
    { id: "cloudbase", name: "腾讯云 CloudBase", publisher: "腾讯云", category: "云服务",
      description: "云函数、数据库、静态托管等 CloudBase 资源操作。", version: "2.1.0",
      auth: "oauth", transport: "http", command: "", args: [],
      url: "https://tcb-api.cloud.tencent.com/mcp", headers: {}, env: {},
      oauth: oauthCloudBase, tools: ["env_list", "function_list", "database_query"], installs: 640 },
    { id: "filesystem", name: "Filesystem", publisher: "MCP 社区", category: "开发",
      description: "受限目录内的文件读写与目录列表。", version: "0.5.3",
      auth: "path", transport: "stdio", command: "npx", args: ["-y", "@modelcontextprotocol/server-filesystem"],
      url: "", headers: {}, env: {},
      credential: { target: "arg", key: "1", label: "允许访问的目录" },
      tools: ["list_directory", "read_file"], installs: 300 },
  ];
}

function categoriesOf(entries) {
  const counts = new Map();
  for (const e of entries) counts.set(e.category, (counts.get(e.category) ?? 0) + 1);
  return [...counts].map(([name, count]) => ({ name, count }));
}

// ---------------------------------------------------------------- 注入脚本

const SHIM_SOURCE = String.raw`
(() => {
  window.__electrobun = {};
  const CATALOG = ${JSON.stringify(catalog())};
  const state = {
    nextServerId: 2,
    registryUrl: "",
    oauth: {}, // id -> McpOAuthStatus
    // 初始已安装：Sequential Thinking（对应目录第一条）
    servers: [{
      id: 1, name: "Sequential Thinking", type: "stdio",
      command: "npx", args: ["-y", "@modelcontextprotocol/server-sequential-thinking"],
      url: "", headers: {}, env: {}, enabled: true,
      status: { connected: true, toolCount: 1 },
    }],
  };

  // 未知 RPC 方法的兜底：常见集合给空数组，其余 undefined（plain object，避免魔法代理进 React）。
  const DEFAULT_KEYS = {
    ok: true, settings: {}, configured: true, platform: "win32",
    entries: [], categories: [], servers: [], models: [], items: [], list: [], data: [],
    documents: [], skills: [], sessions: [], messages: [], providers: [], results: [],
    total: 0, hasMore: false, status: "stopped", error: "", tasks: [],
  };

  const handlers = {
    getSettings: async () => ({ configured: true, settings: {}, platform: "win32" }),
    getTheme: async () => ({ mode: "light", pack: "appica", surface: "warm", style: "solid" }),
    updateSettings: async () => ({ ok: true }),
    // 顶栏 DownloadsButton 首屏就拉一次列表；缺 tasks 会让整个界面崩（.filter of undefined）。
    listDownloads: async () => ({ tasks: [] }),
    // Agent 首屏的「复用空会话」effect：conversations 里没有空会话且 createAgentSession
    // 不返回真 session 时，activeConversationId 永远立不起来 → 无限循环建会话，把 RPC
    // 通道淹掉（OAuth 响应被排队吞掉，授权步骤假超时）。返回一条空会话让 effect 落定。
    listConversations: async () => ({
      conversations: [{ id: 9001, title: "新任务", app: "agent", messageCount: 0, pinned: 0 }],
    }),
    createAgentSession: async () => ({
      session: { id: 9001, title: "新任务", createdAt: Date.now(), updatedAt: Date.now() },
    }),
    listAgentSessions: async () => ({ sessions: [] }),
    // 打开会话要拉的 9 份数据（见 app/agent/conversation-queries.ts）。多个消费点
    // 直接 .field 非可选链访问（agent-screen.tsx 的 setEvents / setTodos /
    // runStateQuery.data.running 等），字段缺失就是整页崩，不能靠兜底包。
    getConversation: async () => ({
      conversation: { id: 9001, title: "新任务", app: "agent", workspace: "" },
      messages: [],
    }),
    listAgentEvents: async () => ({ events: [] }),
    getAgentRunState: async () => ({ running: false }),
    listAgentInteractions: async () => ({ permissions: [], questions: [] }),
    listAgentTodos: async () => ({ todos: [] }),
    listAgentArtifacts: async () => ({ artifacts: [] }),
    getAgentGoal: async () => ({ goal: null }),
    getAgentPlan: async () => ({ plan: null }),
    listAgentSnapshots: async () => ({ snapshots: [] }),
    // 插件页两个内置 section 的下载进度：未 mock 时兜底包会把 store 的 idle 状态覆盖成
    // undefined，下一次渲染 .phase 直接崩。状态结构与 shared/craftanything、
    // shared/reasonnetwork 的 XxxDownloadState 一致。
    craftAnythingDownloadStatus: async () =>
      ({ state: { phase: "idle", received: 0, total: null, percent: null, speed: 0 } }),
    reasonNetworkDownloadStatus: async () =>
      ({ state: { phase: "idle", received: 0, total: null, percent: null, speed: 0 } }),
    getServerStats: async () => ({
      sessionStartedAt: Date.now(), serverStartedAt: 0, prefillTokens: 0, generationTokens: 0,
      requests: 0, prefillTokensPerSec: 0, generationTokensPerSec: 0, activeModels: [],
      system: { loadAvg: [0, 0, 0], totalMem: 16e9, freeMem: 8e9, disk: { total: 1e12, free: 5e11 } },
      modelsSize: 0, gpus: [],
    }),
    getServerStatus: async () => ({ status: "stopped" }),
    listServedModels: async () => ({ models: [] }),

    mcpListServers: async () => ({ servers: state.servers }),
    mcpSetServerEnabled: async ({ id, enabled }) => {
      const s = state.servers.find((x) => x.id === id);
      if (s) s.enabled = enabled;
      return { ok: true };
    },
    mcpTestServer: async () => ({ ok: true, toolCount: 3 }),

    mcpMarketList: async ({ query = "", category = "" } = {}) => {
      // 过滤规则与主进程 filterMcpMarketEntries 一致：name/publisher/description/
      // category/tools 拼一起做 includes，category 精确匹配；排序同样对齐（精选优先、
      // 安装量、名称）。query/category 由界面传入，shim 必须真的过滤，否则搜索步骤失真。
      const q = String(query).trim().toLocaleLowerCase();
      const matched = CATALOG.filter((e) => {
        if (category && category !== "全部" && e.category !== category) return false;
        if (!q) return true;
        return [e.name, e.publisher, e.description, e.category, ...(e.tools ?? [])]
          .join(" ")
          .toLocaleLowerCase()
          .includes(q);
      });
      matched.sort((a, b) => {
        if (!!b.featured !== !!a.featured) return b.featured ? 1 : -1;
        if ((b.installs ?? 0) !== (a.installs ?? 0)) return (b.installs ?? 0) - (a.installs ?? 0);
        return a.name.localeCompare(b.name, "zh-CN");
      });
      return {
        entries: matched,
        categories: categoriesOf(CATALOG),
        source: "bundled",
        updatedAt: "2026-11-26T03:00:00.000Z",
      };
    },
    mcpMarketDetail: async ({ id }) => {
      const entry = CATALOG.find((e) => e.id === id) ?? null;
      const local = entry ? state.servers.find((s) => s.name === entry.name) : null;
      return {
        entry,
        installed: local ? { id: local.id, enabled: local.enabled } : null,
        oauthStatus: state.oauth[id] ?? { status: entry?.oauth ? "none" : "unsupported" },
      };
    },
    mcpMarketRegistry: async (params) => {
      if (!params || typeof params.url !== "string") return { ok: true, url: state.registryUrl };
      const url = params.url.trim();
      let parsed = null;
      try { parsed = new URL(url); } catch { /* fallthrough */ }
      const valid = !!parsed && parsed.protocol === "https:"
        || (!!parsed && parsed.protocol === "http:" && ["localhost", "127.0.0.1"].includes(parsed.hostname));
      if (!valid && url !== "") {
        return { ok: false, url: state.registryUrl, error: "invalid registry url" };
      }
      state.registryUrl = url;
      return { ok: true, url };
    },
    mcpMarketOAuthStart: async ({ id }) => {
      await new Promise((r) => setTimeout(r, 700)); // 模拟浏览器授权等待
      state.oauth[id] = { status: "authorized", expiresAt: Date.now() + 3600_000, scope: "mcp:full" };
      return { ok: true, status: state.oauth[id] };
    },
    mcpMarketOAuthStatus: async ({ id }) => ({ status: state.oauth[id] ?? { status: "none" } }),
    mcpMarketOAuthCancel: async ({ id }) => {
      delete state.oauth[id];
      return { ok: true };
    },
    mcpMarketOAuthDisconnect: async ({ id }) => {
      delete state.oauth[id];
      return { ok: true };
    },
    mcpMarketInstall: async ({ id, credential, useOAuth }) => {
      const entry = CATALOG.find((e) => e.id === id);
      if (!entry) return { ok: false, error: "MCP_MARKET_ENTRY_NOT_FOUND" };
      const needsSecret = entry.auth !== "none";
      const oauthReady = useOAuth === true && state.oauth[id]?.status === "authorized";
      if (needsSecret && !credential && !oauthReady) {
        return { ok: false, error: "MCP_MARKET_OAUTH_REQUIRED" };
      }
      const headers = { ...entry.headers };
      const env = { ...entry.env };
      const args = [...entry.args];
      if (credential && entry.credential) {
        const c = entry.credential;
        const value = (c.prefix ?? "") + credential;
        if (c.target === "header") headers[c.key] = value;
        else if (c.target === "env") env[c.key] = value;
        else args[Number(c.key)] = value;
      }
      if (oauthReady && entry.credential?.target === "header") {
        headers[entry.credential.key] = (entry.credential.prefix ?? "") + "mock-access-token";
      }
      const existing = state.servers.find((s) => s.name === entry.name);
      const server = existing ?? {
        id: state.nextServerId++, name: entry.name, type: entry.transport,
        command: entry.command, args, url: entry.url, headers, env, enabled: true,
      };
      if (existing) { server.args = args; server.headers = headers; server.env = env; }
      else state.servers.push(server);
      return { ok: true, server };
    },
  };

  function categoriesOf(entries) {
    const counts = new Map();
    for (const e of entries) counts.set(e.category, (counts.get(e.category) ?? 0) + 1);
    return [...counts].map(([name, count]) => ({ name, count }));
  }

  window.__mockRpcHandlers = handlers;

  window.__electrobunHostBridge = {
    postMessage(str) {
      let packet;
      try { packet = JSON.parse(str); } catch { return; }
      if (packet?.type !== "request") return;
      const { id, method, params } = packet;
      Promise.resolve().then(async () => {
        try {
          const h = handlers[method];
          const payload = h ? await h(params ?? {}) : { ...DEFAULT_KEYS };
          window.__electrobun.receiveMessageFromHost?.({
            type: "response", id, success: true, payload,
          });
        } catch (e) {
          window.__electrobun.receiveMessageFromHost?.({
            type: "response", id, success: false, error: String(e?.message ?? e),
          });
        }
      });
    },
  };
})();
`;

// ---------------------------------------------------------------- 主流程

const results = [];
const consoleErrors = [];
const pageErrors = [];
let browser;
let viteProc;

function record(name, status, note = "", ms = 0) {
  results.push({ name, status, note, ms });
  const icon = status === "pass" ? "✓" : status === "warn" ? "!" : "✗";
  console.log(`${icon} ${name}${note ? ` — ${note}` : ""} (${ms}ms)`);
}

async function startViteIfNotRunning() {
  try {
    const res = await fetch(DEV_URL);
    if (res.ok) {
      console.log("dev server 已在 5199 端口运行，直接复用");
      return;
    }
  } catch {
    /* 端口空闲，需要自己起 */
  }
  viteProc = spawn("bun", ["run", "hmr"], {
    cwd: STUDIO_DIR,
    shell: true,
    stdio: ["ignore", "pipe", "pipe"],
  });
  let out = "";
  viteProc.stdout.on("data", (d) => (out += d));
  viteProc.stderr.on("data", (d) => (out += d));
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(DEV_URL);
      if (res.ok) {
        console.log("vite dev server 就绪");
        return;
      }
    } catch {
      /* 还没起来 */
    }
    await new Promise((r) => setTimeout(r, 300));
  }
  throw new Error(`vite dev server 60s 未就绪。\n${out.slice(-2000)}`);
}

async function launchBrowser() {
  const { chromium } = await import("playwright");
  const executablePath = CHROME_CANDIDATES.find((p) => existsSync(p));
  return chromium.launch(
    executablePath
      ? { headless: true, executablePath }
      : { headless: true, channel: "msedge" },
  );
}

async function step(page, pageIdx, name, note, fn) {
  const started = Date.now();
  try {
    await fn();
    const ms = Date.now() - started;
    await page.screenshot({ path: shot(`${String(pageIdx).padStart(2, "0")}-${name}.png`), fullPage: false });
    record(name, "pass", note, ms);
    return true;
  } catch (e) {
    const ms = Date.now() - started;
    try {
      await page.screenshot({ path: shot(`${String(pageIdx).padStart(2, "0")}-${name}-FAIL.png`) });
    } catch { /* 截图失败不掩盖断言失败 */ }
    record(name, "fail", String(e).split("\n")[0], ms);
    return false;
  }
}

async function main() {
  mkdirSync(SHOTS_DIR, { recursive: true });
  await startViteIfNotRunning();
  browser = await launchBrowser();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1.5 });
  page.setDefaultTimeout(15_000);
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text().slice(0, 300));
  });
  page.on("pageerror", (err) => pageErrors.push(String(err).slice(0, 300)));

  await page.addInitScript(SHIM_SOURCE);

  let idx = 1;
  const ok = (r) => r !== false;
  let allPass = true;

  await page.goto(DEV_URL, { waitUntil: "domcontentloaded" });

  allPass &= ok(await step(page, idx++, "boot-agent-view", "BootGate 通过，Agent 首屏渲染", async () => {
    await page.getByText("插件", { exact: true }).first().waitFor({ timeout: 45_000 });
  }));

  allPass &= ok(await step(page, idx++, "open-plugins-local", "点击侧栏「插件」进入本地工具视图", async () => {
    await page.getByText("插件", { exact: true }).first().click();
    await page.getByRole("tab", { name: "本地工具" }).waitFor();
    await page.getByText("Sequential Thinking").first().waitFor();
  }));

  allPass &= ok(await step(page, idx++, "switch-market", "切到「MCP 生态」，目录卡片渲染", async () => {
    await page.getByRole("tab", { name: "MCP 生态" }).click();
    await page.getByText("Sequential Thinking").first().waitFor({ timeout: 20_000 });
    const cards = page.locator("article");
    if ((await cards.count()) < 8) throw new Error(`目录卡片数 ${await cards.count()} < 8`);
  }));

  allPass &= ok(await step(page, idx++, "search-notion", "搜索 notio → 只剩 Notion", async () => {
    await page.getByPlaceholder("搜索连接器、发布者或工具…").fill("notio");
    await page.waitForFunction(() => document.querySelectorAll("article").length === 1);
    await page.locator("article").first().getByText("Notion", { exact: true }).waitFor();
  }));

  allPass &= ok(await step(page, idx++, "search-clear", "清空搜索恢复 8 张卡片", async () => {
    await page.getByPlaceholder("搜索连接器、发布者或工具…").fill("");
    await page.waitForFunction(() => document.querySelectorAll("article").length >= 8);
  }));

  allPass &= ok(await step(page, idx++, "notion-detail-unauthorized", "打开 Notion 详情：OAuth 区块、未授权、手工令牌入口", async () => {
    await page.locator("article", { has: page.getByRole("heading", { name: "Notion", exact: true }) })
      .getByRole("button", { name: "详情" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByText("浏览器授权").first().waitFor();
    await dialog.getByText("未授权").waitFor();
    await dialog.getByText("改用手工令牌").waitFor();
  }));

  allPass &= ok(await step(page, idx++, "notion-oauth-pending", "点「浏览器授权」→ 等待中可取消", async () => {
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("button", { name: "浏览器授权", exact: true }).click();
    await dialog.getByText("等待浏览器授权…").waitFor();
    await dialog.getByRole("button", { name: "取消授权" }).waitFor();
  }));

  allPass &= ok(await step(page, idx++, "notion-oauth-authorized", "授权完成：已授权徽标 + 断开授权入口", async () => {
    const dialog = page.getByRole("dialog");
    await dialog.getByText("已授权").waitFor({ timeout: 10_000 });
    await dialog.getByRole("button", { name: "断开授权" }).waitFor();
  }));

  allPass &= ok(await step(page, idx++, "notion-install-success", "安装成功提示 + 弹窗关闭 + 卡片出现「已安装」", async () => {
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("button", { name: "安装", exact: true }).click();
    await page.getByText("已安装「Notion」，到「本地工具」可查看和启停。").waitFor();
    await page.getByText("已安装「Notion」，到「本地工具」可查看和启停。").waitFor({ state: "detached", timeout: 10_000 }).catch(() => {});
    await dialog.waitFor({ state: "detached" });
    await page.locator("article", { has: page.getByRole("heading", { name: "Notion", exact: true }) })
      .getByText("已安装", { exact: true }).waitFor();
  }));

  allPass &= ok(await step(page, idx++, "github-credential-required", "GitHub 详情：未填令牌时安装按钮禁用并提示", async () => {
    await page.locator("article", { has: page.getByRole("heading", { name: "GitHub", exact: true }) })
      .getByRole("button", { name: "详情" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.locator("input[type=password]").waitFor();
    const btn = dialog.getByRole("button", { name: "请填写 访问令牌" });
    await btn.waitFor();
    if (!(await btn.isDisabled())) throw new Error("未填令牌时安装按钮应为禁用态");
  }));

  allPass &= ok(await step(page, idx++, "github-install", "填入令牌 → 安装成功", async () => {
    const dialog = page.getByRole("dialog");
    await dialog.locator("input[type=password]").fill("ghp_mock_token_123");
    await dialog.getByRole("button", { name: "安装", exact: true }).click();
    await page.getByText("已安装「GitHub」，到「本地工具」可查看和启停。").waitFor();
    await dialog.waitFor({ state: "detached" });
    await page.locator("article", { has: page.getByRole("heading", { name: "GitHub", exact: true }) })
      .getByText("已安装", { exact: true }).waitFor();
  }));

  allPass &= ok(await step(page, idx++, "registry-invalid-url", "注册表地址填非法值 → 报错提示", async () => {
    await page.getByText("注册表地址").first().click();
    const input = page.getByPlaceholder("https://example.com/mcp-catalog.json");
    await input.fill("not-a-url");
    await page.getByRole("button", { name: "保存地址" }).click();
    await page.getByText("注册表地址必须是 HTTPS 或本机 HTTP。").waitFor();
  }));

  allPass &= ok(await step(page, idx++, "back-local-installed", "回到本地工具：新装的两个服务器出现在列表", async () => {
    await page.getByRole("tab", { name: "本地工具" }).click();
    await page.getByText("Sequential Thinking").first().waitFor();
    await page.getByText("Notion").first().waitFor();
    await page.getByText("GitHub").first().waitFor();
  }));

  const passed = results.filter((r) => r.status === "pass").length;
  const failed = results.filter((r) => r.status === "fail").length;
  allPass = failed === 0;
  writeReport(allPass);
  console.log(`\n${passed}/${results.length} 步通过，console.error ${consoleErrors.length} 条，pageerror ${pageErrors.length} 条`);
  console.log(`报告：${REPORT_PATH}`);
  console.log(allPass ? "MCP_MARKET_VISUAL_E2E=PASS" : "MCP_MARKET_VISUAL_E2E=FAIL");
  return allPass ? 0 : 1;
}

function esc(s) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function writeReport(allPass) {
  const steps = results.map((r, i) => {
    const img = shot(`${String(i + 1).padStart(2, "0")}-${r.name}.png`);
    const hasImg = existsSync(img);
    const data = hasImg ? `data:image/png;base64,${readFileSync(img).toString("base64")}` : "";
    const badge = r.status === "pass"
      ? '<span class="b pass">通过</span>'
      : '<span class="b fail">失败</span>';
    return `<section class="step">
      <h2>${badge} ${esc(r.name)} <small>${r.ms}ms</small></h2>
      <p>${esc(r.note)}</p>
      ${data ? `<img src="${data}" alt="${esc(r.name)}" loading="lazy">` : "<p class='missing'>截图缺失</p>"}
    </section>`;
  }).join("\n");

  const errs = [
    ...pageErrors.map((e) => ["pageerror", e]),
    ...consoleErrors.map((e) => ["console.error", e]),
  ];
  const errHtml = errs.length
    ? `<ul class="errs">${errs.map(([k, e]) => `<li><b>${k}</b>: ${esc(e)}</li>`).join("")}</ul>`
    : '<p class="ok-note">无控制台错误</p>';

  mkdirSync(path.dirname(REPORT_PATH), { recursive: true });
  writeFileSync(REPORT_PATH, `<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MCP 生态插件页 · 可视化 E2E 报告</title>
<style>
  :root { color-scheme: light; }
  body { margin: 0 auto; max-width: 1080px; padding: 32px 20px 64px;
    font: 14px/1.6 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
    background: #faf9f7; color: #1f1d1a; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  .meta { color: #8a8580; font-size: 12px; margin-bottom: 20px; }
  .banner { border: 1px solid; border-radius: 10px; padding: 12px 16px; margin-bottom: 24px; font-weight: 600; }
  .banner.pass { border-color: #2f7d4f; background: #eef7f1; color: #2f7d4f; }
  .banner.fail { border-color: #b3383b; background: #fbeeee; color: #b3383b; }
  .step { border: 1px solid #e3e0dc; border-radius: 10px; margin: 18px 0; overflow: hidden; background: #fff; }
  .step h2 { font-size: 14px; margin: 0; padding: 10px 16px; border-bottom: 1px solid #efece8; }
  .step small { color: #8a8580; font-weight: 400; }
  .step p { padding: 8px 16px 0; margin: 0; color: #57534d; }
  .step img { display: block; width: 100%; height: auto; padding: 12px 16px 16px; box-sizing: border-box; }
  .missing { color: #b3383b; padding-bottom: 12px !important; }
  .b { display: inline-block; font-size: 11px; padding: 1px 8px; border-radius: 99px; margin-right: 6px; }
  .b.pass { background: #eef7f1; color: #2f7d4f; }
  .b.fail { background: #fbeeee; color: #b3383b; }
  .errs { background: #fbeeee; border-radius: 8px; padding: 10px 16px 10px 30px; font-size: 12px; color: #7c2d2e; }
  .ok-note { color: #2f7d4f; font-size: 12px; }
  h1 + .meta { margin-top: 0; }
</style></head><body>
<h1>MCP 生态插件页 · 可视化 E2E 报告</h1>
<p class="meta">真实前端（vite dev @ 5199）+ 注入式 RPC mock · Chromium headless · 1440×900 @1.5x · ${new Date().toLocaleString("zh-CN")}</p>
<div class="banner ${allPass ? "pass" : "fail"}">${allPass ? "全部通过" : "存在失败步骤"} · ${results.filter((r) => r.status === "pass").length}/${results.length} 步</div>
${errHtml}
${steps}
</body></html>`, "utf8");
}

try {
  process.exitCode = await main();
} catch (e) {
  console.error(e);
  process.exitCode = 1;
} finally {
  await browser?.close().catch(() => {});
  if (viteProc) {
    if (process.platform === "win32") {
      spawn("taskkill", ["/pid", String(viteProc.pid), "/T", "/F"], { shell: true });
    } else {
      viteProc.kill("SIGTERM");
    }
  }
}
