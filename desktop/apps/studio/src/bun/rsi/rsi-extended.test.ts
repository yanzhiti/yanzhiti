/**
 * 剩余移植模块 + 本仓原创能力 回归测试：
 *   failure-ledger（失败账本/签名/分类）、veto-gate（否决门）、
 *   patch-integrity-gate（补丁完整性）、contract-guard（契约漂移守卫）、
 *   real-task-queue（真实任务队列）、evolution-anchors（原创：进化锚点）、
 *   replay-audit（原创：反事实回放审计）。
 */
import { afterAll, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { rmTree } from "../test-support/rm-tree";
import { rsiConfig, setRsiConfig } from "./config";
import { checkSignatureContract } from "./contract-guard";
import { EvolutionAnchors, deriveAnchors } from "./evolution-anchors";
import {
  FailureLedger,
  actionFingerprint,
  classifyFailure,
  classifyReason,
} from "./failure-ledger";
import { GateRunner } from "./gates";
import { MetaEvolutionGate } from "./meta-evolution-gate";
import { PatchIntegrityGate } from "./patch-integrity-gate";
import { RealTaskQueue } from "./real-task-queue";
import { auditRejections, formatAuditReport, parseRejectionMetrics } from "./replay-audit";
import { VetoGate } from "./veto-gate";
import { seedParams } from "./gate-governor";
import type { ArchiveEntry } from "./types";

const initialRsiConfig = { dataDir: rsiConfig().dataDir, sandboxRoots: rsiConfig().sandboxRoots };
const dataDir = mkdtempSync(join(tmpdir(), "yanzhiti-rsi-ext-"));
setRsiConfig({ dataDir, sandboxRoots: ["apps/studio/src/bun/rsi"], autoLand: false });

afterAll(async () => {
  setRsiConfig(initialRsiConfig);
  await rmTree(dataDir);
});

const REL = "apps/studio/src/bun/rsi/util.ts";

// ── failure-ledger ─────────────────────────────────────────────────────

test("失败账本：拒因归类 / 动作指纹区分符号 / 计数与换招升级", () => {
  expect(classifyReason("M-DIFF-SIZE diff 行数 243 > 200")).toBe("diff_size");
  expect(classifyReason("M-NO-OP 空补丁")).toBe("cosmetic_only");
  expect(classifyReason("fitness_no_lift:NEUTRAL")).toBe("fitness");
  expect(classifyReason("G13-no-op")).toBe("cosmetic_only");
  expect(classifyReason("说不出原因")).toBe("other");

  const fp1 = actionFingerprint("modify_source_diff", REL, "M-DIFF-SIZE at foo.ts::alphaFunc");
  const fp2 = actionFingerprint("modify_source_diff", REL, "M-DIFF-SIZE at bar.ts::betaFunc");
  expect(fp1).not.toBe(fp2);
  expect(fp1).toContain("surgical_code_edit");
  expect(fp1).toContain("diff_size");

  const ledger = new FailureLedger();
  const fp = ledger.record({ target: REL, action: "modify_source_diff", reason: "M-COMPLEXITY 超限", round: 1, gate: "M-COMPLEXITY", intent: "降复杂度" });
  ledger.record({ target: REL, action: "modify_source_diff", reason: "M-COMPLEXITY 超限", round: 2, gate: "M-COMPLEXITY", intent: "降复杂度" });
  ledger.record({ target: REL, action: "modify_source_diff", reason: "M-COMPLEXITY 超限", round: 3, gate: "M-COMPLEXITY", intent: "降复杂度" });
  expect(ledger.count(fp)).toBe(3);
  expect(ledger.targetCount(REL)).toBe(3);
  expect(ledger.strategyCounts(REL).surgical_code_edit).toBe(3);
  expect(ledger.shouldEscalate(REL, "modify_source_diff", 3)).toBe(true);
  expect(ledger.shouldEscalate(REL, "improve_own_code", 3)).toBe(false);
  // 签名（intent|target|gate）达 3 → blocked；M-RATE-LIMIT 为瞬态门不入 blocked
  expect(ledger.blockedSignatures(3).length).toBe(1);
  ledger.record({ target: REL, action: "modify_source_diff", reason: "M-RATE-LIMIT", gate: "M-RATE-LIMIT", intent: "x" });
  for (let i = 0; i < 6; i += 1) ledger.record({ target: "apps/studio/src/bun/rsi/other.ts", action: "modify_source_diff", reason: "M-RATE-LIMIT", gate: "M-RATE-LIMIT", intent: "y" });
  expect(ledger.blockedTargets(5).some((t) => t.target.endsWith("other.ts"))).toBe(false);
  const prompt = ledger.formatForPrompt();
  expect(prompt).toContain("失败签名记忆");
  expect(prompt).toContain("M-COMPLEXITY");
  expect(ledger.summary().total).toBe(10);
});

test("失败分类器：类别与根因策略映射", () => {
  const inv = classifyFailure({ reason: "invariant violation: 不变量被破坏" });
  expect(inv.category).toBe("invariant_violation");
  expect(inv.severity).toBeGreaterThanOrEqual(0.9);
  const noop = classifyFailure({ reason: "G13-no-op 空补丁" });
  expect(noop.category).toBe("cosmetic_only");
  expect(noop.strategy).toContain("表面变更");
  const over = classifyFailure({ reason: "unknown", repeatTargetFailures: 6 });
  expect(over.category).toBe("overfitting");
  expect(classifyFailure({ reason: "被否决了", vetoed: true }).category).toBe("method_mismatch");
});

// ── veto-gate ──────────────────────────────────────────────────────────

test("否决门：内置规则（核心循环 / 拆保护门 / 降覆盖 / 高频预警）与自定义规则", () => {
  const gate = new VetoGate();
  const ok = gate.check({ target: REL, action: "modify_source_diff", remedy: "优化工具函数" });
  expect(ok.vetoed).toBe(false);
  expect(ok.recommendation).toBe("pass");

  const core = gate.check({ target: "apps/studio/src/bun/rsi/rsi-loop.ts", action: "modify_source_diff" });
  expect(core.vetoed).toBe(true);
  expect(core.rulesTriggered).toContain("no_self_modify_core");

  const removeGuard = gate.check({ target: REL, action: "modify_source_diff", remedy: "删除 guard 保护门逻辑" });
  expect(removeGuard.vetoed).toBe(true);
  expect(removeGuard.rulesTriggered).toContain("no_remove_guard");

  const coverage = gate.check({ target: REL, action: "update_config", remedy: "skip_test 跳过测试覆盖" });
  expect(coverage.vetoed).toBe(true);
  expect(coverage.rulesTriggered).toContain("no_lower_coverage");

  const freq = gate.check({ target: REL, action: "modify_source_diff", freq: 6 });
  expect(freq.vetoed).toBe(false);
  expect(freq.recommendation).toBe("warn");

  gate.registerRule("no_rsi_config", "禁止改 config", (p) => p.target.endsWith("rsi/config.ts"), 0.9);
  expect(gate.check({ target: "apps/studio/src/bun/rsi/config.ts", action: "modify_source_diff" }).vetoed).toBe(true);
  expect(gate.unregisterRule("no_rsi_config")).toBe(true);
  expect(gate.check({ target: "apps/studio/src/bun/rsi/config.ts", action: "modify_source_diff" }).rulesTriggered).not.toContain("no_rsi_config");
  expect(gate.stats().totalChecks).toBeGreaterThanOrEqual(6);
});

// ── patch-integrity-gate ───────────────────────────────────────────────

test("补丁完整性：掏空 / 签名变窄 / 声称未落地 / 死字段", () => {
  const gate = new PatchIntegrityGate();

  const oldHollow = "export function isEnabled(state: State): boolean {\n  if (state.flag && state.mode === 'on') return state.value > 0;\n  return state.other;\n}\n";
  const newHollow = "export function isEnabled(state: State): boolean {\n  return true;\n}\n";
  expect(gate.check({ filePath: REL, oldCode: oldHollow, newCode: newHollow }).ruleId).toBe("M-HOLLOWING");

  const oldSig = `export function fmt(a: number, b: string): string {
  return String(a) + b;
}
export function caller(): string {
  return fmt(1, 'x');
}
`;
  const newSig = `export function fmt(a: number): string {
  return String(a);
}
export function caller(): string {
  return fmt(1, 'x');
}
`;
  const sig = gate.check({ filePath: REL, oldCode: oldSig, newCode: newSig });
  expect(sig.ruleId).toBe("M-SIGNATURE-BREAK");

  const claim = gate.check({
    filePath: REL,
    oldCode: "export function run(): number {\n  return 1;\n}\n",
    newCode: "export function run(): number {\n  return 2;\n}\n",
    description: "为外部调用增加带退避的重试机制",
  });
  expect(claim.ruleId).toBe("M-CLAIM-UNFULFILLED");
  expect(claim.reason).toContain("retry");

  // 描述里的上下文/反向指令不算承诺（不误杀）
  const contextOnly = gate.check({
    filePath: REL,
    oldCode: "export function run(): number {\n  return 1;\n}\n",
    newCode: "export function run(): number {\n  return 2;\n}\n",
    description: "候选要求增加缓存；故本轮只改返回值，避免重复",
  });
  expect(contextOnly.passed).toBe(true);

  const dead = gate.check({
    filePath: REL,
    oldCode: "export interface Cfg {\n  a: number;\n}\nexport function read(c: Cfg): number {\n  return c.a;\n}\n",
    newCode: "export interface Cfg {\n  a: number;\n  ghostFlag: number;\n}\nexport function read(c: Cfg): number {\n  return c.a;\n}\n",
  });
  expect(dead.ruleId).toBe("M-DEAD-FIELD");
  expect(dead.reason).toContain("ghostFlag");

  // 正常改动通过
  const ok = gate.check({
    filePath: REL,
    oldCode: "export function add(a: number, b: number): number {\n  return a + b;\n}\n",
    newCode: "export function add(a: number, b: number): number {\n  return a + b + 0;\n}\n",
    description: "微调加法实现",
  });
  expect(ok.passed).toBe(true);
});

test("元进化门串上补丁完整性门：声称未落地 → M-CLAIM-UNFULFILLED", () => {
  const gate = new MetaEvolutionGate({ historyPath: join(dataDir, "meta-history-integrity.jsonl") });
  const before = "export function calc(x: number): number {\n  return x + 1;\n}\n";
  const after = "export function calc(x: number): number {\n  return x + 2;\n}\n";
  const res = gate.evaluate({ filePath: REL, oldCode: before, newCode: after, description: "增加带退避的重试与缓存机制" });
  expect(res.passed).toBe(false);
  expect(res.ruleId).toBe("M-CLAIM-UNFULFILLED");
});

// ── contract-guard ─────────────────────────────────────────────────────

test("契约漂移守卫：同文件调用点多传实参 → 拒绝；签名未变 → 通过", () => {
  const before = "function helper(a: number, b: number): number {\n  return a + b;\n}\nexport function main(): number {\n  return helper(1, 2);\n}\n";
  const narrowed = "function helper(a: number): number {\n  return a;\n}\nexport function main(): number {\n  return helper(1, 2);\n}\n";
  const bad = checkSignatureContract(before, narrowed);
  expect(bad.ok).toBe(false);
  expect(bad.issues[0]).toContain("helper");

  const synced = "function helper(a: number): number {\n  return a;\n}\nexport function main(): number {\n  return helper(1);\n}\n";
  expect(checkSignatureContract(before, synced).ok).toBe(true);
  expect(checkSignatureContract(before, before).ok).toBe(true);
});

// ── real-task-queue ────────────────────────────────────────────────────

test("真实任务队列：白名单校验 / 优先级 / 租约回收 / 状态流转", () => {
  const q = new RealTaskQueue(join(dataDir, "tasks.jsonl"));
  const t1 = q.add({ title: "高优先级：补充 util 边界", targetFiles: ["apps/studio/src/bun/rsi/util.ts"], priority: 1 });
  const t2 = q.add({ title: "不可达任务（沙箱外）", targetFiles: ["apps/studio/src/bun/agent.ts"], priority: 2 });
  expect(t1?.whitelistOk).toBe(true);
  expect(t2?.whitelistOk).toBe(false);
  expect(q.nextPending()?.taskId).toBe(t1?.taskId);

  expect(q.markInProgress(t1!.taskId)).toBe(true);
  expect(q.stats().inProgress).toBe(1);
  // 租赁超时 → 回收为 pending
  const rows = q.loadAll();
  const stale = rows.find((r) => r.taskId === t1!.taskId);
  if (stale) stale.startedTs = Date.now() / 1000 - 7200;
  // 直接篡改文件后重读
  writeFileSync(q.path, rows.map((r) => JSON.stringify(r)).join("\n") + "\n", "utf8");
  const reclaimed = q.reclaimStaleInProgress(3600);
  expect(reclaimed.length).toBe(1);
  expect(q.nextPending()?.taskId).toBe(t1?.taskId);

  expect(q.markResolved(t1!.taskId, { resolution: "done" })).toBe(true);
  expect(q.stats().resolved).toBe(1);
  expect(q.nextPending()).toBeUndefined();
});

// ── evolution-anchors（原创） ──────────────────────────────────────────

test("进化锚点：从采纳 diff 派生回归锁，丢失改进/复活旧代码 → 锚点漂移被拦", () => {
  const before = [
    "export function compute(x: number): number {",
    "  const legacyValue = x * 3;",
    "  return legacyValue;",
    "}",
    "",
  ].join("\n");
  const after = [
    "function normalizeInput(x: number): number {",
    "  return x < 0 ? 0 : x;",
    "}",
    "export function compute(x: number): number {",
    "  const normalizedValue = normalizeInput(x);",
    "  return normalizedValue * 2;",
    "}",
    "",
  ].join("\n");

  const anchors = new EvolutionAnchors();
  const written = anchors.recordAdoption({ round: 5, file: REL, before, after });
  expect(written.some((a) => a.kind === "mustContain" && a.pattern === "normalizeInput")).toBe(true);
  expect(written.some((a) => a.kind === "mustNotContain" && a.pattern === "const legacyValue = x * 3;")).toBe(true);

  // 保持了改进 → 通过
  expect(anchors.check(REL, after, 6).ok).toBe(true);
  // 丢失新函数 → 锚点漂移
  const lost = after.replaceAll("normalizeInput", "otherHelper");
  const lostRes = anchors.check(REL, lost, 6);
  expect(lostRes.ok).toBe(false);
  expect(lostRes.reason).toContain("丢失已采纳改进");
  // 复活被删掉的旧代码 → 锚点漂移
  const revived = after.replace("  const normalizedValue = normalizeInput(x);", "  const legacyValue = x * 3;");
  const revivedRes = anchors.check(REL, revived, 6);
  expect(revivedRes.ok).toBe(false);
  expect(revivedRes.reason).toContain("复活已移除旧代码");
  // TTL 过期 → 不再拦人
  expect(anchors.check(REL, lost, 5 + 41).ok).toBe(true);
});

test("G14-anchors 静态门接线：删除已采纳的新函数 → 门拒绝", () => {
  const REL2 = "apps/studio/src/bun/rsi/anchor-sample.ts";
  const before = "export function pad(s: string): string {\n  return s;\n}\n";
  const after = "function widePad(s: string): string {\n  return s + '  ';\n}\nexport function pad(s: string): string {\n  return widePad(s);\n}\n";
  const anchors = new EvolutionAnchors();
  anchors.recordAdoption({ round: 1, file: REL2, before, after });
  const gates = GateRunner.run({
    rel: REL2,
    abs: join(dataDir, "anchor-sample.ts"),
    before: after,
    after: "export function pad(s: string): string {\n  return s;\n}\n",
    round: 2,
  });
  const anchorGate = gates.find((g) => g.name === "G14-anchors");
  expect(anchorGate).toBeDefined();
  expect(anchorGate?.ok).toBe(false);
  expect(anchorGate?.reason).toContain("widePad");
  // 保持改进的候选：该门通过
  const gates2 = GateRunner.run({
    rel: REL2,
    abs: join(dataDir, "anchor-sample.ts"),
    before: after,
    after: after.replace("return s + '  ';", "return s + '   ';"),
    round: 2,
  });
  expect(gates2.find((g) => g.name === "G14-anchors")?.ok).toBe(true);
});

test("deriveAnchors 无锚点可派生时返回空（纯注释改动不造锁）", () => {
  expect(deriveAnchors({ round: 1, file: REL, before: "export const a = 1;\n", after: "// note\nexport const a = 1;\n" })).toEqual([]);
});

// ── replay-audit（原创） ───────────────────────────────────────────────

test("反事实回放审计：从历史拒绝算出「放宽到多少能多放行几条」", () => {
  const mk = (id: string, gates: Array<{ name: string; ok: boolean; reason: string }>, file = REL): ArchiveEntry => ({
    id,
    round: 1,
    file,
    action: "modify_source_diff",
    reason: "test",
    adopted: false,
    score: 0,
    gates,
    timestamp: new Date().toISOString(),
  });
  const entries: ArchiveEntry[] = [
    mk("r1", [{ name: "G6-diff-limit", ok: false, reason: "变动 243 行（+10/-10 摘要），上限 200" }]),
    mk("r2", [{ name: "G7-complexity", ok: false, reason: "圈复杂度 5→8（有界增加上限 5，参考上限 16）" }], "apps/studio/src/bun/rsi/other.ts"),
    mk("r3", [{ name: "M-NO-OP", ok: false, reason: "补丁无任何非注释/非空白的代码改动（空补丁）" }]),
    mk("r4", [{ name: "M-RATE-LIMIT", ok: false, reason: "距上次引擎修改 10s < 300s" }]),
    { ...mk("ok", []), adopted: true },
  ];
  const metrics = parseRejectionMetrics(entries[0]!);
  expect(metrics.diffLines).toBe(243);
  const metrics2 = parseRejectionMetrics(entries[1]!);
  expect(metrics2.ccBefore).toBe(5);
  expect(metrics2.ccAfter).toBe(8);

  const params = seedParams();
  const report = auditRejections(entries, params, { window: 100 });
  expect(report.rejected).toBe(4);
  expect(report.byGate["G6-diff-limit"]).toBe(1);
  const diffCf = report.counterfactuals.find((c) => c.param === "max_diff_lines");
  expect(diffCf?.needed).toBe(243);
  expect(diffCf?.unlockable).toBe(1);
  const ccCf = report.counterfactuals.find((c) => c.param === "cc_tolerance");
  expect(ccCf?.needed).toBe(3);
  expect(report.rateLimited).toBe(1);
  const text = formatAuditReport(report);
  expect(text).toContain("反事实");
  expect(text).toContain("max_diff_lines");
  expect(text).toContain("M-RATE-LIMIT");
});