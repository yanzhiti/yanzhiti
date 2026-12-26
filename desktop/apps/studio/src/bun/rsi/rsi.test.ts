/** RSI 引擎单元测试：JSON 提取、不变量、12 门静态子集、存档、L3、APEX。 */
import { afterAll, expect, test } from "bun:test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { rmTree } from "../test-support/rm-tree";
import { Archive } from "./archive";
import { ArchitectureFitnessChecker } from "./architecture-fitness";
import {
  ArchitectureMutator,
  ArchitectureVerifier,
  type ArchitectureCandidate,
} from "./architecture-search";
import { EvolutionPermissionTable } from "./apex-layer";
import { setRsiConfig } from "./config";
import { GateRunner } from "./gates";
import { checkWritable, isRedLine } from "./invariants";
import {
  buildProposalPrompt,
  buildRetryPrompt,
  proposeWithRetry,
  type ProposalGenerateFn,
} from "./proposer";
import { extractJson, topLevelExports } from "./util";
import type { Weakness } from "./types";

const dataDir = mkdtempSync(join(tmpdir(), "yanzhiti-rsi-test-"));
setRsiConfig({ dataDir, sandboxRoots: ["apps/studio/src/bun/rsi"], autoLand: false });
afterAll(async () => {
  await rmTree(dataDir);
});

test("extractJson 能处理围栏与前后解释文字", () => {
  expect(extractJson('```json\n{"action":"modify_source_diff"}\n```')).toEqual({
    action: "modify_source_diff",
  });
  expect(extractJson('这是说明\n[{"a":1},{"b":2}]\n后面还有字')).toEqual([{ a: 1 }, { b: 2 }]);
  expect(extractJson("不是 JSON")).toBeUndefined();
});

test("不变量：沙箱外、红线、越界路径都被拒绝", () => {
  expect(checkWritable("apps/studio/src/bun/rsi/foo.ts").ok).toBe(true);
  expect(checkWritable("apps/studio/src/bun/agent.ts").ok).toBe(false);
  expect(checkWritable("apps/studio/src/bun/rsi/config.ts").ok).toBe(false);
  expect(checkWritable("apps/studio/src/bun/rsi/gates.ts").ok).toBe(false);
  expect(checkWritable("../../etc/passwd").ok).toBe(false);
  expect(isRedLine("apps/studio/src/bun/rsi/executor.ts")).toBe(true);
});

test("顶层导出符号提取", () => {
  const names = topLevelExports("export function a() {}\nexport class B {}\nexport const c = 1;\n");
  expect(names.has("a")).toBe(true);
  expect(names.has("B")).toBe(true);
  expect(names.has("c")).toBe(true);
});

test("12 门静态子集：丢导出 / 截断 / 未授权改动均被拒", () => {
  const before = "export function keep() { return 1; }\nconst helper = () => 2;\n";
  const rel = "apps/studio/src/bun/rsi/candidate.ts";
  const base = { rel, abs: join(dataDir, "candidate.ts"), before };

  const lostExport = GateRunner.run({
    ...base,
    after: "const only = 1;\n",
    oldText: "export function keep() { return 1; }",
    newText: "const only = 1;",
  });
  expect(lostExport.find((g) => g.name === "G3-export-preservation")?.ok).toBe(false);
  // 短文件（<15 有效行）按设计跳过行比判断，避免误伤
  expect(lostExport.find((g) => g.name === "G5-volume-preservation")?.ok).toBe(true);

  const longBefore = Array.from({ length: 20 }, (_, i) => `export const v${i} = ${i};`).join("\n");
  const truncated = GateRunner.run({
    ...base,
    before: longBefore,
    after: "export const v0 = 0;\n",
  });
  expect(truncated.find((g) => g.name === "G5-volume-preservation")?.ok).toBe(false);

  const exact = GateRunner.run({
    ...base,
    after: "export function keep() { return 2; }\nconst helper = () => 2;\n",
    oldText: "export function keep() { return 1; }",
    newText: "export function keep() { return 2; }",
  });
  expect(exact.every((g) => g.ok)).toBe(true);

  const unauthorized = GateRunner.run({
    ...base,
    after: "export function keep() { return 2; }\nconst helper = () => 99;\n",
    oldText: "export function keep() { return 1; }",
    newText: "export function keep() { return 2; }",
  });
  expect(unauthorized.find((g) => g.name === "G9-exact-replacement")?.ok).toBe(false);
});

test("G9b 悬空符号门：拒绝凭空引用不存在的函数/类型，不误杀合法符号", () => {
  const rel = "apps/studio/src/bun/rsi/candidate.ts";
  const base = { rel, abs: join(dataDir, "candidate.ts") };

  // 反例：newText 调用源码里根本没有的 computeMissing
  const before = "export function calc(x: number): number {\n  return x + 1;\n}\n";
  const after = "export function calc(x: number): number {\n  return computeMissing(x);\n}\n";
  const bad = GateRunner.run({
    ...base,
    before,
    after,
    oldText: "export function calc(x: number): number {\n  return x + 1;",
    newText: "export function calc(x: number): number {\n  return computeMissing(x);",
  });
  const danglingGate = bad.find((g) => g.name === "G9b-dangling-symbol");
  expect(danglingGate).toBeDefined();
  expect(danglingGate?.ok).toBe(false);
  expect(danglingGate?.reason).toContain("computeMissing");

  // 正例：只用内置符号（Promise/Map）与文件里已定义的 helper，不应误杀
  const goodBefore =
    "const helper = (x: number) => x * 2;\nexport function calc(x: number): Map<string, number> {\n  return new Map([[\"k\", helper(x)]]);\n}\n";
  const good = GateRunner.run({
    ...base,
    before: goodBefore,
    after: goodBefore,
    oldText: "return new Map([[\"k\", helper(x)]]);",
    newText: "return new Map([[\"k\", helper(x)]]);",
  });
  expect(good.find((g) => g.name === "G9b-dangling-symbol")?.ok).toBe(true);

  // 字符串字面量里的高值（如 severity: "HIGH"）不是悬空符号，不能误杀
  const strCode =
    'export const x = () => ({ severity: "HIGH", note: "Candidate Endpoint" });';
  const strGate = GateRunner.run({
    ...base,
    before: strCode,
    after: strCode,
    oldText: 'severity: "HIGH"',
    newText: 'severity: "HIGH"',
  });
  expect(strGate.find((g) => g.name === "G9b-dangling-symbol")?.ok).toBe(true);

  // 正则字面量里的 \b / \d 转义不是悬空符号（误杀过纯注释提案）
  const reCode = String.raw`const CRITICAL_RE = /\b(TODO|FIXME|CRITICAL)\b|关键/i;`;
  const reGate = GateRunner.run({
    ...base,
    before: reCode,
    after: reCode,
    oldText: "const CRITICAL_RE",
    newText: "const CRITICAL_RE",
  });
  expect(reGate.find((g) => g.name === "G9b-dangling-symbol")?.ok).toBe(true);

  // 可关闭：YZT_RSI_DANGLING_GATE=0 等价配置下不出门
  setRsiConfig({ danglingSymbolGate: false });
  const off = GateRunner.run({
    ...base,
    before,
    after,
    oldText: "export function calc(x: number): number {\n  return x + 1;",
    newText: "export function calc(x: number): number {\n  return computeMissing(x);",
  });
  expect(off.find((g) => g.name === "G9b-dangling-symbol")).toBeUndefined();
  setRsiConfig({ danglingSymbolGate: true });
});

test("存档记录采纳/拒绝与经验", () => {
  const archive = new Archive();
  archive.record({
    id: "t1",
    round: 1,
    file: "apps/studio/src/bun/rsi/foo.ts",
    action: "modify_source_diff",
    reason: "修复空返回",
    adopted: true,
    score: 0.9,
    gates: [],
    experience: { pattern: "补空返回", applicableWhen: "foo", evidence: "门全过", failureBoundary: "不删导出" },
    timestamp: new Date().toISOString(),
  });
  expect(archive.summary().accepted).toBeGreaterThanOrEqual(1);
  expect(archive.experiences().length).toBeGreaterThanOrEqual(1);
});

test("L3 架构变异 / 验证 / 适应度", () => {
  const candidate: ArchitectureCandidate = {
    id: "c0",
    version: 0,
    modules: [
      { name: "core", layer: "core", file: "core.ts", responsibility: "领域逻辑" },
      { name: "service", layer: "service", file: "service.ts", responsibility: "编排" },
    ],
    connections: [{ from: "service", to: "core", kind: "import" }],
  };
  expect(new ArchitectureVerifier().verify(candidate).ok).toBe(true);
  const mutated = new ArchitectureMutator().mutate(candidate, "ADD_MODULE");
  expect(mutated.modules.length).toBe(candidate.modules.length + 1);
  const checked = new ArchitectureFitnessChecker().check(mutated);
  expect(checked.score).toBeGreaterThanOrEqual(0);
});

test("APEX 权限表：L0 永不可进化，L4 只可调参", () => {
  const perms = new EvolutionPermissionTable();
  expect(perms.check("L0", "add")).toBe(false);
  expect(perms.check("L4", "tune")).toBe(true);
  expect(perms.check("L4", "delete")).toBe(false);
});

test("提议 prompt 注入真实文件清单、红线与门禁阈值", () => {
  const observation = {
    writableFiles: () => ["apps/studio/src/bun/rsi/foo.ts"],
    excerpts: () => "### apps/studio/src/bun/rsi/foo.ts\n```ts\nexport const x = 1;\n```",
  } as unknown as import("./observation").Observation;
  const weakness: Weakness = {
    id: "w1",
    source: "test",
    target: "apps/studio/src/bun/rsi/foo.ts",
    description: "需要小改进",
    severity: "low",
    evidence: "unit test",
    createdAt: new Date().toISOString(),
  };
  const prompt = buildProposalPrompt([weakness], { observation });
  expect(prompt).toContain("apps/studio/src/bun/rsi/foo.ts");
  expect(prompt).toContain("红线文件");
  expect(prompt).toContain("门禁硬约束");
  expect(prompt).toContain("old_text 必须在上面的摘录中逐字存在");
});

const retryObservation = {
  writableFiles: () => [
    "apps/studio/src/bun/rsi/foo.ts",
    "apps/studio/src/bun/rsi/bar.ts",
  ],
  excerpts: () => "",
} as unknown as import("./observation").Observation;

test("提案反馈重试：不合规→回灌原因→下一轮救回，温度递增", async () => {
  setRsiConfig({ proposalRetryAttempts: 3 });
  const calls: Array<{ prompt: string; temp: number }> = [];
  let n = 0;
  const generate: ProposalGenerateFn = async (prompt, temp) => {
    calls.push({ prompt, temp });
    n += 1;
    if (n === 1) {
      return { ok: true, data: [{ action: "bad_action", target: "x", params: {}, reason: "r" }] };
    }
    return {
      ok: true,
      data: [
        {
          action: "update_config",
          target: "apps/studio/src/bun/rsi/foo.ts",
          params: {},
          reason: "r",
        },
      ],
    };
  };
  const res = await proposeWithRetry("BASE_PROMPT", generate, { observation: retryObservation });
  expect(res.ok).toBe(true);
  if (!res.ok) return;
  expect(res.data.length).toBe(1);
  expect(res.data[0]?.action).toBe("update_config");
  expect(calls.length).toBe(2);
  expect(calls[0]?.temp).toBeCloseTo(0.2);
  expect(calls[1]?.temp).toBeCloseTo(0.35);
  // 关键：第二轮 prompt 里回灌了上一轮的具体失败原因 + 真实可写清单
  expect(calls[1]?.prompt).toContain("上一次输出未通过校验");
  expect(calls[1]?.prompt).toContain("bad_action");
  expect(calls[1]?.prompt).toContain("apps/studio/src/bun/rsi/foo.ts");
  setRsiConfig({ proposalRetryAttempts: 3 });
});

test("反馈重试可关闭：attempts=1 时只生成一次，不重试", async () => {
  setRsiConfig({ proposalRetryAttempts: 1 });
  let n = 0;
  const generate: ProposalGenerateFn = async () => {
    n += 1;
    return { ok: true, data: [{ action: "bad_action", target: "x", params: {}, reason: "r" }] };
  };
  const res = await proposeWithRetry("BASE", generate, { observation: retryObservation });
  expect(res.ok).toBe(true);
  if (!res.ok) return;
  expect(res.data.length).toBe(0);
  expect(n).toBe(1);
  setRsiConfig({ proposalRetryAttempts: 3 });
});

test("模型主动输出空数组时不重试（无错可回灌，省 token）", async () => {
  setRsiConfig({ proposalRetryAttempts: 3 });
  let n = 0;
  const generate: ProposalGenerateFn = async () => {
    n += 1;
    return { ok: true, data: [] };
  };
  const res = await proposeWithRetry("BASE", generate, { observation: retryObservation });
  expect(res.ok).toBe(true);
  if (!res.ok) return;
  expect(res.data.length).toBe(0);
  expect(n).toBe(1);
  setRsiConfig({ proposalRetryAttempts: 3 });
});

test("合法提案首轮即采纳不重试；buildRetryPrompt 含原因与清单", async () => {
  setRsiConfig({ proposalRetryAttempts: 3 });
  let n = 0;
  const generate: ProposalGenerateFn = async () => {
    n += 1;
    return {
      ok: true,
      data: [{ action: "update_config", target: "apps/studio/src/bun/rsi/bar.ts", params: {}, reason: "ok" }],
    };
  };
  const res = await proposeWithRetry("BASE", generate, { observation: retryObservation });
  expect(res.ok).toBe(true);
  expect(n).toBe(1);
  const retry = buildRetryPrompt("P", ['action="nope" 不在允许清单'], ["apps/studio/src/bun/rsi/foo.ts"]);
  expect(retry).toContain("action=\"nope\"");
  expect(retry).toContain("apps/studio/src/bun/rsi/foo.ts");
  setRsiConfig({ proposalRetryAttempts: 3 });
});
