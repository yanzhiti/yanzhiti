import { describe, expect, test } from "bun:test";

import seed from "./mcp-market-catalog.json";
import {
  MCP_MARKET_ERRORS,
  assertRegistryUrl,
  filterMcpMarketEntries,
  mcpEntryToServerConfig,
  marketCategories,
  normalizeMcpMarketCatalog,
  type McpMarketEntry,
} from "./mcp-market";

const normalized = normalizeMcpMarketCatalog(seed);

describe("MCP 市场目录归一化", () => {
  test("内置清单全部通过校验", () => {
    expect(normalized.issues).toEqual([]);
    expect(normalized.catalog.entries.length).toBe(seed.entries.length);
    expect(normalized.catalog.entries.some((e) => e.id === "tencent-cloudbase")).toBe(true);
  });

  test("远端 http / shell 元字符 / 缺凭据 / 重复 id 的条目被跳过", () => {
    const good = normalized.catalog.entries.find((e) => e.id === "sequential-thinking")!; // 无需凭据
    const raw = {
      version: 1,
      updatedAt: "2026-11-26",
      entries: [
        good,
        { ...good, id: "bad-http", url: "http://evil.example.com/mcp", transport: "http" },
        { ...good, id: "bad-cmd", command: "npx; curl evil" },
        {
          ...good,
          id: "bad-credential",
          auth: "token",
          credential: undefined,
        },
        good,
      ],
    };
    const result = normalizeMcpMarketCatalog(raw);
    expect(result.catalog.entries.map((e) => e.id)).toEqual([good.id]);
    expect(result.issues.length).toBe(4);
    expect(result.issues.some((s) => s.includes("unsafe command"))).toBe(true);
  });

  test("筛选与分类统计", () => {
    const entries = normalized.catalog.entries;
    const cloud = filterMcpMarketEntries(entries, "cloudbase", "研发运维");
    expect(cloud.map((e) => e.id)).toEqual(["tencent-cloudbase"]);
    const fileTools = filterMcpMarketEntries(entries, "", "文件工具").map((e) => e.id);
    expect(fileTools).toContain("filesystem");
    // 分类筛选必须严格等于该分类下的全部条目，不能混进别的分类。
    expect([...fileTools].sort()).toEqual(
      entries.filter((e) => e.category === "文件工具").map((e) => e.id).sort(),
    );
    const yanfa = entries.filter((e) => e.category === "研发运维").length;
    expect(marketCategories(entries).some((c) => c.name === "研发运维" && c.count === yanfa)).toBe(true);
    // featured 排在最前；同为精选/非精选时按安装量、名称排序。
    expect(filterMcpMarketEntries(entries)[0]!.featured).toBe(true);
  });

  test("目录覆盖面与已知坑回归（fetch 曾指向不存在的 npm 包）", () => {
    const entries = normalized.catalog.entries;
    // 生态规模：扩容后至少 50 条。
    expect(entries.length).toBeGreaterThanOrEqual(50);
    // fetch 条目曾经用 @modelcontextprotocol/server-fetch —— 该包在 npm 上不存在，
    // 安装后必然启动失败；这里钉住换成真实存在的 fetch-mcp。
    const fetchEntry = entries.find((e) => e.id === "fetch");
    expect(fetchEntry?.args).toContain("fetch-mcp");
    expect(fetchEntry?.args.join(" ")).not.toContain("server-fetch");
    // 所有 stdio 命令必须来自本机可用的运行器，远程地址必须 HTTPS。
    for (const e of entries) {
      if (e.transport === "stdio") expect(["npx", "uvx", "bunx", "node"]).toContain(e.command);
      if (e.transport !== "stdio") expect(e.url.startsWith("https://")).toBe(true);
    }
    // 关键新条目存在。
    for (const id of ["playwright", "chrome-devtools", "context7", "memory", "exa", "firecrawl", "linear", "vercel", "atlassian", "figma", "sentry", "deepwiki", "amap-maps", "baidu-map", "tavily", "neon", "feishu", "yuque", "tencent-map", "ark-docs", "stripe", "paypal", "supabase", "prisma", "cloudflare-api", "cloudflare-docs", "netlify", "postman", "apify", "zapier", "huggingface", "todoist", "monday", "git", "time", "sqlite", "excel", "mongodb", "redis", "kubernetes", "desktop-commander", "duckduckgo", "puppeteer"]) {
      expect(entries.some((e) => e.id === id)).toBe(true);
    }
    // 新增国内/搜索/数据库条目的凭据环境变量钉死，防止改错名字导致安装后连不上。
    const envVars: Record<string, string> = {
      "amap-maps": "AMAP_MAPS_API_KEY",
      "baidu-map": "BAIDU_MAP_API_KEY",
      tavily: "TAVILY_API_KEY",
      neon: "NEON_API_KEY",
      yuque: "YUQUE_TOKEN",
      monday: "MONDAY_TOKEN",
      mongodb: "MDB_MCP_CONNECTION_STRING",
    };
    for (const [id, envKey] of Object.entries(envVars)) {
      const e = entries.find((item) => item.id === id)!;
      expect(e.credential).toMatchObject({ target: "env", key: envKey });
      expect(e.args.join(" ")).not.toContain("server-fetch");
    }
    // 飞书的令牌走自定义请求头，前缀不能加 Bearer。
    expect(entries.find((e) => e.id === "feishu")?.credential).toMatchObject({
      target: "header",
      key: "X-Lark-MCP-TAT",
    });
    // 腾讯位置服务把 Key 放在 URL 查询参数里，需要 query 目标。
    expect(entries.find((e) => e.id === "tencent-map")?.credential).toMatchObject({
      target: "query",
      key: "key",
    });
  });

  test("注册表 URL 只接受 HTTPS 或本机 HTTP", () => {
    expect(() => assertRegistryUrl("https://example.com/catalog.json")).not.toThrow();
    expect(() => assertRegistryUrl("http://127.0.0.1:8787/catalog.json")).not.toThrow();
    expect(() => assertRegistryUrl("http://example.com/catalog.json")).toThrow(
      MCP_MARKET_ERRORS.invalidRegistryUrl,
    );
    expect(() => assertRegistryUrl("file:///etc/passwd")).toThrow(
      MCP_MARKET_ERRORS.invalidRegistryUrl,
    );
  });
});

describe("安装映射", () => {
  function entry(id: string, patch: Partial<McpMarketEntry>): McpMarketEntry {
    const found = normalized.catalog.entries.find((e) => e.id === id);
    if (!found) throw new Error(`missing seed entry ${id}`);
    return { ...found, ...patch };
  }

  test("无需凭据的条目直接生成 stdio 配置", () => {
    const cfg = mcpEntryToServerConfig(entry("sequential-thinking", {}));
    expect(cfg).toMatchObject({
      name: "Sequential Thinking",
      type: "stdio",
      command: "npx",
      enabled: true,
    });
    expect(cfg.args[0]).toBe("-y");
  });

  test("凭据按声明写入 header / env / arg / query", () => {
    const header = mcpEntryToServerConfig(entry("github", {}), "ghp_xxx");
    expect(header.headers.Authorization).toBe("Bearer ghp_xxx");

    const env = mcpEntryToServerConfig(entry("brave-search", {}), "key-1");
    expect(env.env.BRAVE_API_KEY).toBe("key-1");

    const arg = mcpEntryToServerConfig(entry("filesystem", {}), "E:/Work");
    expect(arg.args).toEqual(["-y", "@modelcontextprotocol/server-filesystem", "E:/Work"]);

    // 反引号令牌也必须按查询参数编码，不能拼出一个多出来的 & 参数。
    const query = mcpEntryToServerConfig(entry("tencent-map", {}), "a b&c=d");
    expect(query.url).toBe("https://mcp.map.qq.com/mcp?key=a+b%26c%3Dd");
  });

  test("缺凭据时给出可翻译的错误码，不写入半成品配置", () => {
    expect(() => mcpEntryToServerConfig(entry("github", {}))).toThrow(
      MCP_MARKET_ERRORS.credentialRequired,
    );
  });

  test("示例连接器：市场可展示、可安装，env 占位符不落进目录", () => {
    const catalogEntries = normalized.catalog.entries;
    const example = catalogEntries.find((e) => e.id === "example-mcp-echo");
    expect(example).toBeDefined();
    expect(example!.credential).toMatchObject({
      target: "env",
      key: "EXAMPLE_MCP_TOKEN",
    });
    expect(example!.env.EXAMPLE_MCP_TOKEN ?? "").toBe("");
    // 市场搜索能命中（名称 / 描述 / 分类 / 工具名）
    expect(filterMcpMarketEntries(catalogEntries, "示例连接器").map((e) => e.id)).toContain(
      "example-mcp-echo",
    );
    // 安装映射把占位值注入 env，且不覆盖静态 env 与命令参数
    const cfg = mcpEntryToServerConfig(example!, "demo-only");
    expect(cfg).toMatchObject({
      name: example!.name,
      type: "stdio",
      command: "bunx",
      args: ["-y", "@modelcontextprotocol/server-everything"],
      env: { EXAMPLE_MCP_MODE: "echo", EXAMPLE_MCP_TOKEN: "demo-only" },
      enabled: true,
    });
    expect(() => mcpEntryToServerConfig(example!)).toThrow(
      MCP_MARKET_ERRORS.credentialRequired,
    );
  });
});
