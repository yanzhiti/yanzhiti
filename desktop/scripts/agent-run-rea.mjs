import { resolveControlSocket } from "./lib/yanzhiti-paths.mjs";

const SOCK = await resolveControlSocket();
if (!SOCK) {
  console.error(
    "找不到运行中的 YANZHITI DESK 控制 socket。请确认应用已启动；" +
      "或用 YANZHITI_CONTROL_SOCKET / YANZHITI_DATA_DIR 显式指定。",
  );
  process.exit(1);
}

// 用法: bun agent-run-rea.mjs [prompt] [conversationId] [workspace]
// 不传 conversationId → 新建会话；传了 → 在该会话上继续
// workspace 缺省用当前目录（E:\temp 是当初那台 Windows 机器的解压目录，不可移植）
const conversationId = process.argv[3] ? parseInt(process.argv[3], 10) : undefined;
const workspace = process.argv[4] ?? process.env.YANZHITI_AGENT_WORKSPACE ?? process.cwd();

const defaultPrompt =
  "继续之前的逆向分析任务。请用 REA 逆向工具（mcp_rea_* 前缀工具）分析已解压的软件：1) 先列出目录结构识别软件类型和技术栈；2) 对关键可执行文件/入口点做逆向分析；3) 输出软件结构、技术栈和功能逻辑报告。";

const prompt = process.argv[2] ?? defaultPrompt;

const payload = {
  prompt,
  workspace,
  mode: "agent",
  stream: true,
  ...(conversationId !== undefined ? { conversationId } : {}),
};

console.log(`>>> control socket: ${SOCK}`);
console.log(`>>> workspace: ${workspace}`);
console.log(">>> Sending agentRun...");
console.log(">>> prompt:", prompt.slice(0, 120) + "...");
console.log();

try {
  const res = await fetch("http://control/", {
    unix: SOCK,
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cmd: "agentRun", payload }),
  });
  if (!res.ok) {
    console.error(`HTTP ${res.status}: ${await res.text()}`);
    process.exit(1);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let lineCount = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    const lines = buf.split("\n");
    buf = lines.pop() ?? "";
    for (const line of lines) {
      if (!line.trim()) continue;
      lineCount++;
      try {
        const evt = JSON.parse(line);
        const type = evt.type ?? evt.event ?? "?";
        if (type === "chunk" && evt.text) {
          process.stdout.write(evt.text);
        } else if (type === "result") {
          console.log("\n=== RESULT ===");
          console.log(JSON.stringify(evt, null, 2));
        } else if (type === "error") {
          console.error("ERROR:", JSON.stringify(evt));
        } else if (type === "tool_start" || type === "tool_end") {
          console.log(
            `\n[${type}] ${evt.name ?? ""} ${evt.detail ? JSON.stringify(evt.detail).slice(0, 150) : ""}`,
          );
        } else {
          console.log(`[${type}]`, JSON.stringify(evt).slice(0, 250));
        }
      } catch {
        console.log("[raw]", line.slice(0, 200));
      }
    }
  }
  if (buf.trim()) console.log("[tail]", buf.slice(0, 300));
  console.log(`\n>>> Done. ${lineCount} events received.`);
} catch (e) {
  console.error("fetch failed:", e.message || e);
  process.exit(1);
}
