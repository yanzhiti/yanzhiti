// 最小 MCP 旧版 SSE 服务器：GET /sse 打开事件流（endpoint 事件给出 POST 地址），
// POST /messages 收 JSON-RPC 上行、响应从事件流回推。打印端口后保持运行。
// 仅供 mcp.test.ts 起独立子进程验证 LegacySseTransport（同进程 Bun.serve + fetch
// 会有连接复用怪癖，必须分成两个进程才贴近真实部署）。
const encoder = new TextEncoder();
const responders = new Set();

const server = Bun.serve({
  port: 0,
  async fetch(req) {
    const url = new URL(req.url);
    if (req.method === "GET" && url.pathname === "/sse") {
      const stream = new ReadableStream({
        start(controller) {
          controller.enqueue(encoder.encode("event: endpoint\ndata: /messages\n\n"));
          responders.add((payload) =>
            controller.enqueue(encoder.encode(`event: message\ndata: ${payload}\n\n`)),
          );
        },
      });
      return new Response(stream, { headers: { "content-type": "text/event-stream" } });
    }
    if (req.method === "POST" && url.pathname === "/messages") {
      const body = await req.text();
      let msg;
      try {
        msg = JSON.parse(body);
      } catch {
        return new Response(null, { status: 400 });
      }
      if (msg.method === "initialize") {
        respond(
          msg.id,
          JSON.stringify({
            protocolVersion: msg.params.protocolVersion,
            capabilities: { tools: {} },
            serverInfo: { name: "sse-echo", version: "1.0.0" },
          }),
        );
      } else if (msg.method === "tools/list") {
        respond(
          msg.id,
          JSON.stringify({
            tools: [
              {
                name: "ping",
                description: "pong",
                inputSchema: { type: "object", properties: {} },
              },
            ],
          }),
        );
      } else if (msg.method === "tools/call") {
        respond(msg.id, JSON.stringify({ content: [{ type: "text", text: "pong" }] }));
      }
      return new Response(null, { status: 202 });
    }
    return new Response("not found", { status: 404 });
  },
});

function respond(id, resultJson) {
  const payload = JSON.stringify({ jsonrpc: "2.0", id, result: JSON.parse(resultJson) });
  for (const r of responders) r(payload);
}

process.stdout.write(`${server.port}\n`);
