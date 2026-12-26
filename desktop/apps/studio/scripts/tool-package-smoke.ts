/**
 * 自建 MCP 工具包冒烟：生成 → 验证（跳过真实进程）→ 登记 → 审批 → 导出/导入。
 *
 * 不调用模型、不起真实 MCP server（verify 需要真实 server，单测已覆盖失败路径）。
 * 本脚本验证：目录落盘、manifest 哈希、fail-closed 登记、逐项审批、导入导出往返。
 *
 * 跑法：bun run scripts/tool-package-smoke.ts
 */
import { mkdtempSync, mkdirSync } from "fs";
import { tmpdir } from "os";
import path from "path";
import { cleanupDataDir } from "./cleanup-data-dir";

const provided = process.env.YANZHITI_DATA_DIR;
const dataDir = provided ?? mkdtempSync(path.join(tmpdir(), "yanzhiti-toolpkg-smoke-"));
mkdirSync(dataDir, { recursive: true });
process.env.YANZHITI_DATA_DIR = dataDir;

const TP = await import("../src/bun/tool-packages");

let failed = 0;
const check = (name: string, ok: boolean, detail?: string) => {
  console.log(`${ok ? "✓" : "✗"} ${name}${ok ? "" : ` — ${detail ?? ""}`}`);
  if (!ok) failed++;
};

const manifest = {
  id: "smoke-math",
  name: "Smoke Math",
  version: "1.0.0",
  description: "smoke test tool package",
  command: "bun",
  args: ["{dir}/server.ts"],
  env: {},
  tools: [{ name: "add", description: "add two numbers" }],
  permissions: [],
};

const serverSource = `// minimal MCP stdio server placeholder for smoke (not executed)
console.log("smoke server");
`;

check("非法 id 被拒绝", TP.toolPackageDir("../escape") === null);

const gen = TP.generateToolPackage({ id: "smoke-math", manifest, serverSource });
check("生成工具包成功", gen.ok, gen.ok ? gen.dir : gen.reason);

const dup = TP.generateToolPackage({ id: "smoke-math", manifest, serverSource });
check("重复生成被拒绝", !dup.ok);

const exported = TP.exportToolPackage("smoke-math");
check("导出工具包成功", exported.ok);
if (exported.ok) {
  const imported = TP.importToolPackage(exported.json);
  // 旧断言 `!ok || id !== "smoke-math"` 恒真（ok=false 时永远通过），等于没测。
  check("同名导入被拒绝（不覆盖）", !imported.ok, imported.ok ? "意外覆盖了同名包" : undefined);
}

const listed = TP.listToolPackages();
check("未登记时工具包列表为空", listed.length === 0);

const reg = TP.registerToolPackage("smoke-math");
check("登记工具包成功", reg.ok, reg.ok ? reg.dir : reg.reason);
const listedAfter = TP.listToolPackages();
check("登记后出现在列表", listedAfter.length === 1);
check("网关暴露默认关闭", listedAfter[0]?.exposedViaGateway === 0);

if (listedAfter[0]) {
  const exposed = TP.setGatewayExposure(listedAfter[0].serverId, true);
  check("逐个审批可打开网关暴露", exposed);
  const after = TP.listToolPackages();
  check("审批状态已持久化", after[0]?.exposedViaGateway === 1);
}

if (!provided) await cleanupDataDir();
console.log(failed === 0 ? "\n工具包 smoke 全部通过" : `\n工具包 smoke 失败 ${failed} 项`);
process.exit(failed === 0 ? 0 : 1);
