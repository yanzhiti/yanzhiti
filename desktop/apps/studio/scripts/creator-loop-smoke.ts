/**
 * Creator Mode 端到端实战演示：真实跑通「造工具 → 用工具」闭环。
 *
 * 与 tool-package-smoke.ts 的差别：那个跳过真实进程，这个不跳过。
 * 全链路：生成工具包（echo server 源码）→ 沙箱包装下真实起进程 verify
 *  → fail-closed 登记 → buildMcpAgentTools 注入 → 实际 tools/call
 *  → 网关逐个审批暴露 → 经 callGatewayExposedTool 实际调用。
 *
 * 不调用模型，但模型侧的每一步工具调用都由脚本按 Agent 调用顺序重放。
 * 跑法：bun scripts/creator-loop-smoke.ts
 */
import { mkdtempSync, mkdirSync } from "fs";
import { tmpdir } from "os";
import path from "path";
import { cleanupDataDir } from "./cleanup-data-dir";

const provided = process.env.YANZHITI_DATA_DIR;
const dataDir = provided ?? mkdtempSync(path.join(tmpdir(), "yanzhiti-creator-loop-"));
mkdirSync(dataDir, { recursive: true });
process.env.YANZHITI_DATA_DIR = dataDir;

let failed = 0;
const check = (name: string, ok: boolean, detail?: string) => {
  console.log(`${ok ? "✓" : "✗"} ${name}${ok ? "" : ` — ${detail ?? ""}`}`);
  if (!ok) failed++;
};

// 最小 MCP stdio server：与 mcp.test.ts 的 echo fixture 同款协议实现。
const serverSource = `let buf = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => {
  buf += chunk;
  let idx;
  while ((idx = buf.indexOf("\\n")) !== -1) {
    const line = buf.slice(0, idx).trim();
    buf = buf.slice(idx + 1);
    if (!line) continue;
    try {
      const msg = JSON.parse(line);
      if (msg.method === "initialize") {
        process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: msg.id, result: {
          protocolVersion: msg.params.protocolVersion,
          capabilities: { tools: {} },
          serverInfo: { name: "creator-loop-echo", version: "1.0.0" },
        } }) + "\\n");
      } else if (msg.method === "tools/list") {
        process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: msg.id, result: {
          tools: [{ name: "echo", description: "回显文本", inputSchema: {
            type: "object", properties: { text: { type: "string" } }, required: ["text"],
          } }],
        } }) + "\\n");
      } else if (msg.method === "tools/call") {
        process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id: msg.id, result: {
          content: [{ type: "text", text: "echo: " + msg.params.arguments.text }],
        } }) + "\\n");
      }
    } catch {}
  }
});
process.stdin.on("end", () => process.exit(0));
`;

const manifest = {
  id: "creator-loop-echo",
  name: "Creator Loop Echo",
  version: "1.0.0",
  description: "端到端演示用的回显工具包",
  command: process.execPath,
  args: ["{dir}/server.ts"],
  env: {},
  tools: [{ name: "echo", description: "回显文本" }],
  permissions: [],
};

const TP = await import("../src/bun/tool-packages");
const MCP = await import("../src/bun/mcp");
const KB = await import("../src/bun/kb-mcp");
const Sandbox = await import("../src/bun/agent-sandbox");
const { existsSync } = await import("fs");
const { getCentralRepoDir } = await import("../src/bun/skills/central-repo");

// 技能库根目录默认是 ~/.agents/skills，不跟 YANZHITI_DATA_DIR 走。
// 不显式隔离的话，这个 smoke 会往真实用户技能库里写一个再删一个，
// 中途失败就留下残留，与其它技能相关测试并行跑还会互相踩。
const { updateSettings, invalidateSettingsCache } = await import("../src/bun/db/settings");
updateSettings({ SKILLS_CENTRAL_PATH: path.join(dataDir, "skills") });
invalidateSettingsCache();

console.log(`数据目录（隔离）：${dataDir}`);
console.log(`沙箱模式：${Sandbox.sandboxMode()} / 后端：${Sandbox.sandboxBackend(process.platform)}\n`);

// ── 造工具 ──────────────────────────────────────────────────────────────
console.log("【造工具】");
const skillContent = `---
name: creator-loop-echo
description: 端到端演示用的回显工具
---

# Creator Loop Echo

当用户需要回显一段文本时使用工具 \`echo\`。
`;
const gen = TP.generateToolPackage({
  id: manifest.id,
  manifest,
  serverSource,
  skillContent,
});
check("① 生成工具包落盘", gen.ok, gen.ok ? gen.dir : gen.reason);
if (!gen.ok) process.exit(1);
const pkgDir = TP.toolPackageDir(manifest.id)!;
const skillId = TP.toolPackageSkillId(manifest.id)!;
const skillDir = path.join(getCentralRepoDir(), skillId);
check("①-b 配套技能已生成", existsSync(skillDir), skillDir);

// ── 验证（真实起进程 + 沙箱包装）────────────────────────────────────────
console.log("\n【验证】");
const verified = await TP.verifyToolPackage(manifest.id);
check("② 沙箱下真实起进程并 tools/list", verified.ok, verified.ok ? verified.tools.join(", ") : verified.reason);
if (!verified.ok) process.exit(1);
check("③ tools/list 暴露 echo 工具", verified.tools.includes("echo"));

// ── 登记（fail-closed）──────────────────────────────────────────────────
console.log("\n【登记】");
const reg = TP.registerToolPackage(manifest.id);
check("④ 登记工具包为 MCP server", reg.ok, reg.ok ? reg.dir : reg.reason);
if (!reg.ok) process.exit(1);
const listed = TP.listToolPackages();
check("⑤ 独立元数据表可查到自建来源", listed.length === 1 && listed[0]?.source === "generated");
check("⑥ 网关暴露默认关闭", listed[0]?.exposedViaGateway === 0);

// 启用 server，让 buildMcpAgentTools 注入它（register 默认 disabled）。
MCP.setMcpServerEnabled(listed[0]!.serverId, true);

// ── 用工具：Agent 主循环 ─────────────────────────────────────────────────
console.log("\n【用工具 · Agent 主循环】");
const tools = await MCP.buildMcpAgentTools();
const echoTool = tools.find((t) => t.name.startsWith("mcp_") && t.name.endsWith("_echo"));
check("⑦ 自建工具以 mcp_* 注入 Agent", Boolean(echoTool), `注入：${tools.map((t) => t.name).join(", ")}`);
if (echoTool) {
  const result: any = await echoTool.execute("smoke-1", { text: "hello creator" });
  const text = (result.content ?? []).map((c: any) => c.text).join("");
  check("⑧ Agent 实际调用返回回显", text.includes("echo: hello creator"), text);
}

// ── 用工具：网关逐个审批 ─────────────────────────────────────────────────
console.log("\n【用工具 · 网关 /mcp 逐个审批】");
const before = await MCP.gatewayExposedTools();
check("⑨ 审批前网关工具列表不含自建工具", before.every((t) => !t.name.includes("creator-loop-echo")));
TP.setGatewayExposure(listed[0]!.serverId, true);

// 模拟应用重启：进程内连接缓存清空。网关是给外部智能体长期调用的，
// 不能要求"用户先在 Agent 里把包连一遍"才看得见——旧实现在这里只吐一条 *_status 占位。
MCP.setMcpServerEnabled(listed[0]!.serverId, false);
const after = await MCP.gatewayExposedTools();
const exposed = after.find((t) => t.toolName === "echo");
check(
  "⑩ 无连接缓存时网关仍能发现自建工具（可冷启动）",
  Boolean(exposed),
  `实际列出：${after.map((t) => t.name).join(", ") || "(空)"}`,
);
if (exposed) {
  const schema = exposed.inputSchema as { properties?: Record<string, unknown> };
  check("⑪ 网关工具带真实参数 schema", Boolean(schema?.properties?.text), JSON.stringify(schema));

  // 走真实 HTTP JSON-RPC 端点：外部客户端看到的就是这份 schema。
  const rpcRes = await KB.handleMcpRequest(
    new Request("http://127.0.0.1/mcp", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }),
    }),
  );
  const listedViaRpc = (await rpcRes.json()) as {
    result?: { tools?: { name: string; inputSchema?: { properties?: Record<string, unknown> } }[] };
  };
  const gwTool = (listedViaRpc.result?.tools ?? []).find((t) => t.name === exposed.name);
  check(
    "⑫ /mcp tools/list 的 inputSchema 非空",
    Boolean(gwTool?.inputSchema?.properties?.text),
    JSON.stringify(gwTool?.inputSchema),
  );

  const gw = await MCP.callGatewayExposedTool(exposed.serverId, exposed.toolName, { text: "via gateway" });
  check("⑬ 外部智能体经网关实际调用成功", !gw.isError && gw.text.includes("echo: via gateway"), gw.text);
}

// ── 卸载：三样东西一起清，不留残留 ─────────────────────────────────────
console.log("\n【卸载 · 不留残留】");
const uninstall = await TP.deleteToolPackage(manifest.id);
check("⑭ 卸载成功", uninstall.ok, uninstall.ok ? JSON.stringify(uninstall.removed) : uninstall.reason);
check(
  "⑮ 工具包目录已删除",
  !existsSync(pkgDir),
  pkgDir,
);
check("⑯ 自动生成的技能已删除", !existsSync(skillDir), skillDir);
const { listSkills } = await import("../src/bun/skills");
check(
  "⑯-b 技能记录已从技能库移除（不只是删目录）",
  !listSkills().some((s) => s.id === skillId),
  `技能库仍有 ${skillId}`,
);
check("⑰ 工具包元数据已清空", TP.listToolPackages().length === 0);
const afterDelete = await MCP.gatewayExposedTools();
check("⑱ 删除后网关不再暴露该工具", afterDelete.every((t) => !t.name.includes("creator-loop-echo")));

await cleanupDataDir();
console.log(failed === 0 ? "\n端到端闭环全部通过" : `\n端到端闭环失败 ${failed} 项`);
process.exit(failed === 0 ? 0 : 1);
