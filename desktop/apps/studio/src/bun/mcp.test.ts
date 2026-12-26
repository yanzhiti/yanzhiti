/**
 * MCP 协议层（pi-mcp）真实链路测试。
 *
 * 不 mock 协议：stdio 起真实子进程（fixtures/mcp-echo-server.mjs），旧版 SSE 用
 * Bun.serve 起本地服务器，走 `testMcpServer` / `buildMcpAgentTools` 的公开路径，
 * 验证三件事：
 *
 * 1. StdioTransport 全链路：spawn（含 env sanitize + PATH 补全）→ initialize 握手
 *    → tools/list → 工具命名 `mcp_<服务器>_<工具>` → tools/call 回显。
 * 2. LegacySseTransport：GET 事件流 + endpoint 事件 + POST 上行 + 响应从事件流回推。
 * 3. 连接状态与缓存失效（enabled 关闭后工具消失）。
 */
import { afterAll, describe, expect, test } from "bun:test";
import {
  buildMcpAgentTools,
  deleteMcpServer,
  setMcpServerEnabled,
  testMcpServer,
  upsertMcpServer,
} from "./mcp";

const created: number[] = [];
afterAll(() => {
  for (const id of created) deleteMcpServer(id);
});

const echoServerArgs = [`${import.meta.dir}/fixtures/mcp-echo-server.mjs`];

describe("MCP stdio（pi-mcp StdioTransport）", () => {
  test("无 id 配置：connect + listTools，不落库不缓存", async () => {
    const res = await testMcpServer({
      name: "echo-standalone",
      type: "stdio",
      command: process.execPath,
      args: echoServerArgs,
      url: "",
      headers: {},
      env: {},
      enabled: true,
    });
    expect(res.ok).toBe(true);
    expect(res.error).toBeUndefined();
    expect(res.tools).toHaveLength(1);
    expect(res.tools[0]!.name).toBe("echo");
    expect(res.tools[0]!.inputSchema).toEqual({
      type: "object",
      properties: { text: { type: "string" } },
    });
  });

  test("落库 + buildMcpAgentTools：命名前缀与调用回显", async () => {
    const saved = upsertMcpServer({
      name: "Echo Test",
      type: "stdio",
      command: process.execPath,
      args: echoServerArgs,
      url: "",
      headers: {},
      env: {},
      enabled: true,
    });
    created.push(saved.id!);

    const tools = await buildMcpAgentTools();
    const echoTool = tools.find((t) => t.name === "mcp_echo_test_echo");
    expect(echoTool).toBeDefined();
    expect(echoTool!.label).toBe("Echo Test · echo");

    const result = await echoTool!.execute("call-1", { text: "你好" });
    expect(result.details).toEqual({ isError: false });
    expect(result.content).toEqual([{ type: "text", text: "echo: 你好" }]);
  });

  test("禁用后工具消失（缓存失效）", async () => {
    const toolsBefore = await buildMcpAgentTools();
    expect(toolsBefore.some((t) => t.name === "mcp_echo_test_echo")).toBe(true);
    const id = created[created.length - 1]!;
    setMcpServerEnabled(id, false);
    const toolsAfter = await buildMcpAgentTools();
    expect(toolsAfter.some((t) => t.name === "mcp_echo_test_echo")).toBe(false);
    setMcpServerEnabled(id, true);
  });

  test("env 注入键被 sanitize：服务器仍能启动（业务变量放行）", async () => {
    const res = await testMcpServer({
      name: "echo-env",
      type: "stdio",
      command: process.execPath,
      args: echoServerArgs,
      url: "",
      headers: {},
      env: { NODE_OPTIONS: "--inspect-brk", ECHO_API_KEY: "secret-value" },
      enabled: true,
    });
    // NODE_OPTIONS 被剥掉：进程不会被 --inspect-brk 挂住，握手正常完成。
    expect(res.ok).toBe(true);
    expect(res.tools).toHaveLength(1);
  });
});

describe("MCP 旧版 SSE（LegacySseTransport）", () => {
  test("GET 事件流 + endpoint 事件 + POST 上行 + 事件流回推", async () => {
    // 服务器必须是独立子进程：同进程 Bun.serve + fetch 会复用挂着的 GET 连接，
    // POST 直接 AbortError（连接池怪癖），分进程才贴近真实远端服务器。
    const proc = Bun.spawn([process.execPath, `${import.meta.dir}/fixtures/mcp-sse-server.mjs`], {
      stdin: "ignore",
      stdout: "pipe",
      stderr: "ignore",
    });
    try {
      // 逐块读 stdout 第一行（端口）；Response.text() 会等到子进程退出才返回。
      const reader = proc.stdout.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      while (!buf.includes("\n")) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value);
      }
      const port = Number(buf.split("\n")[0]);
      expect(Number.isFinite(port) && port > 0).toBe(true);

      const res = await testMcpServer({
        name: "sse-echo",
        type: "sse",
        command: "",
        args: [],
        url: `http://127.0.0.1:${port}/sse`,
        headers: {},
        env: {},
        enabled: true,
      });
      expect(res.ok).toBe(true);
      expect(res.error).toBeUndefined();
      expect(res.tools).toHaveLength(1);
      expect(res.tools[0]!.name).toBe("ping");
    } finally {
      try {
        proc.kill();
      } catch {}
    }
  });
});
