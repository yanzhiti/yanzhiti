/**
 * 模块加载健全性检查（分层门禁的第 1 层 sanity）。
 *
 * 在临时数据目录下触发数据库迁移，并把本次新增的全部模块 import 一遍 —— 验证：
 *   - 编译/依赖闭环没问题；
 *   - 迁移 0034 能在空库上跑通（新表/新字段就位）；
 *   - 内核锁与编排接缝在最小输入下行为正确（安全工具放行、内核完好）。
 *
 * 由 `scripts/test-layered.ts` 在 `YANZHITI_DATA_DIR` 指向临时目录时调用，不碰用户真实数据。
 */
import { mkdirSync } from "node:fs";

const dir = process.env.YANZHITI_DATA_DIR;
if (!dir) throw new Error("YANZHITI_DATA_DIR must be set for sanity check");
mkdirSync(dir, { recursive: true });

const mods = [
  "../src/bun/atomic-write",
  "../src/bun/hash-embed",
  "../src/bun/agent-kernel",
  "../src/bun/memory-evolution",
  "../src/bun/skills/evolution",
  "../src/bun/agent-orchestration",
];
for (const m of mods) {
  const mod = await import(m);
  if (!mod) throw new Error(`empty module: ${m}`);
}

const { kernelStatus } = await import("../src/bun/agent-kernel");
const ks = kernelStatus();
if (!ks.ok) throw new Error(`kernel check failed: ${ks.error}`);

const { deliberate } = await import("../src/bun/agent-orchestration");
// 读文件是安全工具，即便轻量模式也应直接放行。
const d = await deliberate({ toolName: "read_file", args: {}, light: true });
if (d.decision !== "comply") throw new Error(`unexpected decision on safe tool: ${d.decision}`);
// 安全红线必须拦下（fail-closed）。
const danger = await deliberate({ toolName: "bash", args: { command: "rm -rf /" }, light: true });
if (danger.decision !== "refuse")
  throw new Error(`dangerous command not refused: ${danger.decision}`);

console.log(
  "SANITY OK: all modules loaded, kernel intact, deliberate() complies on safe / refuses on dangerous",
);
