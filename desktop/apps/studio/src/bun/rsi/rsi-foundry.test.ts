/**
 * Feature Foundry（能力工坊）+ Feature Registry + 生产冒烟探针 + 谱系 worktree 回归。
 * 全部零网络：工坊的模型生成用注入桩函数替代。
 */
import { afterAll, expect, test } from "bun:test";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { rmTree } from "../test-support/rm-tree";
import { rsiConfig, setRsiConfig } from "./config";
import {
  checkWiring,
  runOnce,
  staticCheckFeature,
  sweepOrphans,
} from "./feature-foundry";
import { describeFeatures, discoverFeatures, featureDir } from "./feature-registry";
import {
  buildFoundryContext,
  buildFeaturePrompt,
  parseFeatureSpec,
} from "./feature-proposal";
import {
  createCandidateWorktree,
  mergeWorktreeChangesToMain,
  removeWorktree,
} from "./lineage-worktree";
import { RealTaskQueue } from "./real-task-queue";
import { PROBE_REGISTRY, runProductionSmoke } from "./smoke-probes";
import { JsonlStore } from "./store";
import { runCommand } from "./util";
import type { RsiResult } from "./types";

const originalRepoRoot = rsiConfig().repoRoot;
const workRoot = mkdtempSync(join(tmpdir(), "yanzhiti-rsi-foundry-"));
const dataDir = join(workRoot, ".rsi");
mkdirSync(join(workRoot, "apps/studio/src/bun/rsi"), { recursive: true });
setRsiConfig({ repoRoot: workRoot, dataDir, sandboxRoots: ["apps/studio/src/bun/rsi"], autoLand: false });

afterAll(async () => {
  setRsiConfig({ repoRoot: originalRepoRoot });
  await rmTree(workRoot);
});

const GOOD_CODE = `export const NAME = "sum_pair";
export const CAPABILITY = "把两个数字相加（能力工坊验收样本）";
export function run(input: unknown): number {
  const v = input as { a: number; b: number };
  return v.a + v.b;
}
`;

function specFor(name: string) {
  return {
    name,
    capability: "把两个数字相加（能力工坊验收样本）",
    description: "演示能力工坊的验收闭环",
    api: "run({a:number,b:number}) => number",
    cases: [{ input: { a: 1, b: 2 }, expected: 3 }],
  };
}

const totalCalls: string[] = [];

function stub(prompt: string, payloads: unknown[]): (p: string) => Promise<RsiResult<unknown>> {
  return async (p: string) => {
    totalCalls.push(p);
    const next = payloads[Math.min(totalCalls.length - 1, payloads.length - 1)];
    return { ok: true, data: next };
  };
}

test("生产冒烟探针：已登记文件在子进程真跑断言，未登记直接放行", async () => {
  // 探针针对真实仓库的引擎模块 → 临时把 repoRoot 指回原仓库
  setRsiConfig({ repoRoot: originalRepoRoot });
  try {
    const ok = await runProductionSmoke("apps/studio/src/bun/rsi/util.ts");
    expect(ok.ok).toBe(true);
    expect(ok.reason).toContain("PROBE-OK");
    const skip = await runProductionSmoke("apps/studio/src/bun/rsi/no-such-probe-target.ts");
    expect(skip.ok).toBe(true);
    expect(skip.skipped).toBe(true);
    // 注册表里每一条探针都必须真的通过（防止探针自身被改坏）
    for (const key of Object.keys(PROBE_REGISTRY)) {
      const r = await runProductionSmoke(key);
      expect(r.ok).toBe(true);
    }
  } finally {
    setRsiConfig({ repoRoot: workRoot });
  }
});

test("工坊静态检查：禁 import / 禁危险调用 / 必须导出 CAPABILITY 与 run", () => {
  expect(staticCheckFeature(GOOD_CODE, "sum_pair").ok).toBe(true);
  expect(staticCheckFeature(`import fs from "node:fs";\n${GOOD_CODE}`, "sum_pair").ok).toBe(false);
  expect(staticCheckFeature(`${GOOD_CODE}\nexport const x = eval("1");`, "sum_pair").ok).toBe(false);
  expect(staticCheckFeature("export function run() { return 1; }", "sum_pair").ok).toBe(false);
  expect(staticCheckFeature(`export const CAPABILITY="x";export function run(){return 1;}`, "sum_pair").ok).toBe(true);
  // 语法错误
  expect(staticCheckFeature("export const CAPABILITY=\"x\";\nexport function run( {", "sum_pair").ok).toBe(false);
  // NAME 与 spec.name 不一致
  expect(staticCheckFeature(GOOD_CODE.replace("sum_pair", "other_name"), "sum_pair").ok).toBe(false);
});

test("FeatureSpec 解析：name 规则 / cases 必填", () => {
  expect(parseFeatureSpec(specFor("sum_pair")).spec?.name).toBe("sum_pair");
  expect(parseFeatureSpec({ ...specFor("BadName"), name: "BadName" }).reason).toContain("name");
  expect(parseFeatureSpec({ name: "ok_name", capability: "x" }).reason).toContain("cases");
  expect(parseFeatureSpec({ name: "ok_name", capability: "x", cases: [{ input: 1 }] }).reason).toContain("expected");
});

test("能力工坊端到端（零网络）：契约+实现 → 静态 → 验收 → 差分门 → 采纳 → 能力注册 → 未接线任务", async () => {
  const prompt = buildFeaturePrompt(await buildFoundryContext({ round: 1 }));
  expect(prompt).toContain("能力工坊");
  expect(prompt).toContain("cases");

  totalCalls.length = 0;
  const res = await runOnce({
    round: 1,
    generate: stub("", [{ spec: specFor("sum_pair"), code: GOOD_CODE }]),
  });
  expect(res.ok).toBe(true);
  expect(res.status).toBe("adopted");
  expect(res.name).toBe("sum_pair");
  expect(res.attempts).toBe(1);
  expect(res.wiring).toBe(false);
  const modulePath = join(featureDir(), "feat_sum_pair.ts");
  expect(existsSync(modulePath)).toBe(true);
  // 余额：能力进入注册表、可被调用
  const features = await discoverFeatures();
  expect(features.some((f) => f.name === "sum_pair")).toBe(true);
  const entry = features.find((f) => f.name === "sum_pair");
  expect(entry?.run({ a: 2, b: 5 })).toBe(7);
  expect(await describeFeatures()).toContain("sum_pair");
  expect(checkWiring("sum_pair")).toBe(false);
  // 未接线 → 投递 wiring 任务进真实任务队列
  const queue = new RealTaskQueue();
  expect(queue.loadAll().some((t) => t.taskId === "wiring_sum_pair" && t.kind === "wiring")).toBe(true);
  // 账本记录了 adopted
  const ledger = new JsonlStore<Record<string, unknown>>("feature-foundry.jsonl").all();
  expect(ledger.some((r) => r.status === "adopted" && r.name === "sum_pair")).toBe(true);

  // 同名能力不覆盖
  const dup = await runOnce({ round: 2, generate: stub("", [{ spec: specFor("sum_pair"), code: GOOD_CODE }]) });
  expect(dup.ok).toBe(false);
  expect(dup.reason).toContain("同名能力已存在");
});

test("工坊验收失败：断言不一致 → 回滚删模块 + 反馈原因重试 → 用尽预算记 rejected", async () => {
  const badSpec = { ...specFor("broken_feature"), cases: [{ input: { a: 1, b: 2 }, expected: 999 }] };
  const badCode = GOOD_CODE.replace(/sum_pair/g, "broken_feature");
  totalCalls.length = 0;
  const res = await runOnce({
    round: 3,
    maxAttempts: 2,
    generate: stub("", [{ spec: badSpec, code: badCode }]),
  });
  expect(res.ok).toBe(false);
  expect(res.status).toBe("rejected");
  expect(res.attempts).toBe(2);
  // 失败后不留半成品模块
  expect(existsSync(join(featureDir(), "feat_broken_feature.ts"))).toBe(false);
  // 第二次的 prompt 里回灌了第一次失败的原因（反馈重试闭环）
  expect(totalCalls.length).toBe(2);
  expect(totalCalls[1]).toContain("上一次输出未通过");
  expect(totalCalls[1]).toContain("契约验收未通过");
});

test("工坊静态检查失败也走反馈重试；孤儿模块被隔离清理", async () => {
  const badStaticCode = `import fs from "node:fs";\n${GOOD_CODE.replace(/sum_pair/g, "evil_feature")}`;
  totalCalls.length = 0;
  const res = await runOnce({
    round: 4,
    maxAttempts: 2,
    generate: stub("", [{ spec: specFor("evil_feature"), code: badStaticCode }]),
  });
  expect(res.ok).toBe(false);
  expect(res.reason).toContain("静态安全检查失败");
  expect(totalCalls[1]).toContain("静态安全检查失败");

  // 孤儿：features 目录里存在但账本未 adopted 的模块
  mkdirSync(featureDir(), { recursive: true });
  writeFileSync(join(featureDir(), "feat_orphan_one.ts"), GOOD_CODE.replace(/sum_pair/g, "orphan_one"), "utf8");
  const moved = sweepOrphans();
  expect(moved).toContain("orphan_one");
  expect(existsSync(join(featureDir(), "feat_orphan_one.ts"))).toBe(false);
  // 已采纳的 sum_pair 不能被动
  expect(existsSync(join(featureDir(), "feat_sum_pair.ts"))).toBe(true);
});

// ── lineage worktree ────────────────────────────────────────────────────

async function gitInit(dir: string): Promise<string> {
  await runCommand(["git", "init"], dir, 60_000);
  await runCommand(["git", "config", "user.email", "rsi@test.local"], dir, 60_000);
  await runCommand(["git", "config", "user.name", "rsi-test"], dir, 60_000);
  await runCommand(["git", "config", "core.fsmonitor", "false"], dir, 60_000);
  await runCommand(["git", "config", "gc.auto", "0"], dir, 60_000);
  writeFileSync(join(dir, "hello.txt"), "v1\n", "utf8");
  await runCommand(["git", "add", "hello.txt"], dir, 60_000);
  await runCommand(["git", "commit", "-m", "c1"], dir, 60_000);
  const sha = await runCommand(["git", "rev-parse", "HEAD"], dir, 60_000);
  return sha.output.trim().split(/\r?\n/).pop() ?? "";
}

test("谱系 worktree：父代隔离检出 → 改动合回主树；主树分叉时拒绝合并", async () => {
  const repo = join(workRoot, "git-repo");
  mkdirSync(repo, { recursive: true });
  const sha = await gitInit(repo);
  expect(sha.length).toBeGreaterThanOrEqual(7);

  const wt = await createCandidateWorktree(repo, sha);
  expect(wt).toBeDefined();
  if (!wt) return;
  // worktree 是父代代码状态：文件在，且改动不碰主树
  expect(existsSync(join(wt.path, "hello.txt"))).toBe(true);
  expect(existsSync(join(wt.path, ".git"))).toBe(true);
  writeFileSync(join(wt.path, "hello.txt"), "v2-from-worktree\n", "utf8");
  expect(await Bun.file(join(repo, "hello.txt")).text()).toBe("v1\n");

  const merged = await mergeWorktreeChangesToMain(repo, wt.path);
  expect(merged.ok).toBe(true);
  expect(merged.files).toContain("hello.txt");
  expect(await Bun.file(join(repo, "hello.txt")).text()).toBe("v2-from-worktree\n");
  expect(await removeWorktree(repo, wt.path)).toBe(true);

  // 冲突场景：worktree 开后主树又改同一文件 → 拒绝合并（不静默覆盖）
  const wt2 = await createCandidateWorktree(repo, sha);
  expect(wt2).toBeDefined();
  if (!wt2) return;
  writeFileSync(join(wt2.path, "hello.txt"), "v3-from-worktree\n", "utf8");
  writeFileSync(join(repo, "hello.txt"), "v2-main-advanced\n", "utf8");
  const conflict = await mergeWorktreeChangesToMain(repo, wt2.path);
  expect(conflict.ok).toBe(false);
  expect(conflict.reason).toContain("main_diverged");
  expect(await Bun.file(join(repo, "hello.txt")).text()).toBe("v2-main-advanced\n");
  await removeWorktree(repo, wt2.path);

  // 非法 sha 不创建 worktree（不抛）
  expect(await createCandidateWorktree(repo, "deadbeefdeadbeef")).toBeUndefined();
  expect(createHash("sha1").update("x").digest("hex").length).toBe(40);
  expect(readdirSync(repo).length).toBeGreaterThan(0);
});