/**
 * 执行器端到端接线回归（无 LLM）：
 * 元进化门 → 12 门（含 G13-no-op）→ 真 fitness（NEUTRAL）→ 机器四件套（受控渐进
 * 通道）→ champion 合入门 → 采纳落盘 → 元进化配额延迟消耗（第二次同文件修改
 * 被 M-RATE-LIMIT 拦住，源码不被改动）。
 */
import { afterAll, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { rmTree } from "../test-support/rm-tree";
import { Archive } from "./archive";
import { rsiConfig, setRsiConfig } from "./config";
import { Executor } from "./executor";
import { resetGovernorCache } from "./gate-governor";
import { dataPath, saveJson } from "./store";
import type { Proposal } from "./types";

const initialRepoRoot = rsiConfig().repoRoot;
const initialDataDir = rsiConfig().dataDir;
const repoRoot = mkdtempSync(join(tmpdir(), "yanzhiti-rsi-exec-"));
const rel = "apps/studio/src/bun/rsi/sample.ts";
const abs = join(repoRoot, rel);
const dataDir = join(repoRoot, ".rsi");

mkdirSync(join(repoRoot, "apps/studio/src/bun/rsi"), { recursive: true });
writeFileSync(
  abs,
  "export function calc(x: number): number {\n  return x + 1;\n}\n",
  "utf8",
);

setRsiConfig({
  repoRoot,
  dataDir,
  sandboxRoots: ["apps/studio/src/bun/rsi"],
  autoLand: true,
  // 假验证命令：输出一条「基线失败」行，让真 fitness 有覆盖、基线与本轮一致 → NEUTRAL
  verify: {
    typecheck: [],
    test: [process.execPath, "-e", "console.log('FAIL baseline1')"],
    lint: [],
  },
});
resetGovernorCache();
saveJson("verify-baseline.json", ["FAIL baseline1"]);

afterAll(async () => {
  resetGovernorCache();
  setRsiConfig({ repoRoot: initialRepoRoot, dataDir: initialDataDir });
  await rmTree(repoRoot);
});

function makeProposal(id: string, newBody: string): Proposal {
  return {
    id,
    action: "modify_source_diff",
    target: rel,
    params: {
      file_path: rel,
      target: "calc",
      code: `export function calc(x: number): number {\n  ${newBody}\n}`,
    },
    reason: "按名外科编辑：调整 calc 返回",
    confidence: 0.8,
    shouldAdopt: true,
  };
}

test("执行器：机器四件套 + champion 门 + 元进化门全链路（无 LLM）", async () => {
  const archive = new Archive();
  const executor = new Executor({ archive });
  const res = await executor.apply(makeProposal("p-1", "return x + 2;"), 1);
  expect(res.ok).toBe(true);
  expect(res.machineShouldAdopt).toBe(true);
  // 基线有失败未修且 0 新失败 → NEUTRAL → 受控渐进通道（默认配额 2）放行
  expect(res.machineReason).toBe("machine_verified_progressive_no_regression");
  expect(res.gates.some((g) => g.name === "G13-no-op" && g.ok)).toBe(true);
  expect(res.gates.some((g) => g.name === "G11-test")).toBe(true);
  expect(res.benchmarkScore ?? 0).toBeGreaterThan(0);
  expect(res.benchmarkTotal).toBe(res.gates.length);
  // 源码确实落盘
  expect(await Bun.file(abs).text()).toContain("return x + 2;");
  // champion 合入门基准已登记（带机器验收证据）
  const champion = archive.championEntry();
  expect(champion?.id).toBeTruthy();
  expect(champion?.machineShouldAdopt).toBe(true);
  // 归档字段完整（编辑契约/AHE 可观测性依赖这些字段）
  const last = archive.recent(1)[0];
  expect(last?.llmShouldAdopt).toBe(true);
  expect(last?.confidence).toBe(0.8);
  expect(last?.machineReason).toBe("machine_verified_progressive_no_regression");

  // 第二次同文件修改：元进化配额延迟消耗 → M-RATE-LIMIT 拦住且不写源码
  const res2 = await executor.apply(makeProposal("p-2", "return x + 3;"), 2);
  expect(res2.ok).toBe(false);
  expect(res2.ruleId).toBe("M-RATE-LIMIT");
  expect(await Bun.file(abs).text()).toContain("return x + 2;");
  expect(await Bun.file(dataPath("meta-evolution-history.jsonl")).text()).toContain("evaluated");
});

test("执行器：注释-only 补丁被元进化门 M-NO-OP 拒绝", async () => {
  // 清空元进化历史，避免上一条测试的 M-RATE-LIMIT 先触发
  writeFileSync(dataPath("meta-evolution-history.jsonl"), "", "utf8");
  resetGovernorCache();
  const archive = new Archive();
  const executor = new Executor({ archive });
  const before = await Bun.file(abs).text();
  const res = await executor.apply(
    {
      id: "p-3",
      action: "modify_source_diff",
      target: rel,
      params: {
        file_path: rel,
        target: "calc",
        code: "export function calc(x: number): number {\n  // 只加一行注释，不算真实改动\n  return x + 2;\n}",
      },
      reason: "纯注释改动",
      confidence: 0.5,
    },
    3,
  );
  expect(res.ok).toBe(false);
  expect(res.ruleId).toBe("M-NO-OP");
  expect(await Bun.file(abs).text()).toBe(before);
});