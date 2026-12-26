#!/usr/bin/env bun
/**
 * RSI 自进化引擎冒烟测试（不需要本地模型，只验证闭环骨架与门管线）。
 * 跑法：bun run --cwd apps/studio test:smoke 中的最后一环，或
 *       bun run --cwd apps/studio smoke scripts/rsi-smoke.ts
 */
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { cleanupDataDir } from "./cleanup-data-dir";

const dataDir = process.env.YANZHITI_DATA_DIR ?? mkdtempSync(join(tmpdir(), "yanzhiti-desk-rsi-smoke-"));
process.env.YANZHITI_DATA_DIR = dataDir;
process.env.YZT_RSI_DATA = join(dataDir, ".rsi");

const assert = (cond: boolean, message: string): void => {
  if (!cond) throw new Error(`[rsi-smoke] ${message}`);
};

try {
  const { getEngine } = await import("../src/bun/rsi/orchestrator");
  const { GateRunner } = await import("../src/bun/rsi/gates");
  const { checkWritable } = await import("../src/bun/rsi/invariants");
  const { Observation } = await import("../src/bun/rsi/observation");

  const engine = getEngine();
  const flywheel = engine.flywheel();
  assert(flywheel.sandboxRoots.length > 0, "沙箱根目录为空");
  assert(flywheel.levels.L0 === 0, "L0 竟允许进化");

  const fileList = new Observation().writableFiles();
  assert(fileList.length > 0, "观测器没有发现任何可写文件");
  assert(fileList.every((f) => checkWritable(f).ok), "可写清单里混入了不可写文件");

  const rel = fileList[0] ?? "";
  const gates = GateRunner.run({
    rel,
    abs: join(dataDir, "fake.ts"),
    before: "export const keep = 1;\n",
    after: "export const keep = 2;\n",
    oldText: "export const keep = 1;",
    newText: "export const keep = 2;",
  });
  assert(gates.every((g) => g.ok), `静态门异常: ${gates.filter((g) => !g.ok).map((g) => g.name).join(",")}`);

  const arch = engine.architectureCycle();
  assert(arch.candidate.modules.length > 0, "L3 架构搜索未产出候选");

  const intent = engine.auditIntent("delete_file", "apps/studio/src/bun/rsi/foo.ts");
  assert(intent.requireConfirm, "危险动作未触发意图契约确认");

  console.log(
    `[rsi-smoke] OK: 文件 ${fileList.length} 个，门 ${gates.length} 道，架构模块 ${arch.candidate.modules.length} 个`,
  );
} finally {
  await cleanupDataDir();
}
