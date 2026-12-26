/**
 * 可信采纳门 + 决策可观测 + 自适应门控 移植回归测试
 * （2026-12-23~25 自 YANZHITI07 auto_evolve/engine 移植的五模块）：
 *   paired-verification（机器四件套）/ edit-contract（AHE 账本）/
 *   champion-gate（P1-5B 合入门）/ gate-governor（自适应门控）/
 *   meta-evolution-gate（元进化门）。
 */
import { afterAll, expect, test } from "bun:test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { rmTree } from "../test-support/rm-tree";
import { Archive } from "./archive";
import { championGateVerdict, championMaxAgeDays, championTolerance } from "./champion-gate";
import { rsiConfig, setRsiConfig } from "./config";
import {
  EditContractLedger,
  formatCalibrationHint,
  settleContract,
  summarizeContracts,
} from "./edit-contract";
import {
  ADJUST_COOLDOWN_SEC,
  BOUNDS,
  STEPS,
  GateGovernor,
  currentGovernor,
  effectiveGateParams,
  innovationSlotOpen,
  resetGovernorCache,
  seedParams,
} from "./gate-governor";
import {
  CONSTITUTION_FILES,
  MetaEvolutionGate,
  countChangedLines,
} from "./meta-evolution-gate";
import {
  computePairedVerdict,
  evaluateActionStringEvidence,
  evaluateSourceMachineGate,
  hasMeaningfulTsChange,
  isForbiddenSelfModTarget,
  isPlaceholderLog,
  normalizeTsCode,
} from "./paired-verification";

const initialRsiConfig = { dataDir: rsiConfig().dataDir, sandboxRoots: rsiConfig().sandboxRoots };
const dataDir = mkdtempSync(join(tmpdir(), "yanzhiti-rsi-trust-"));
setRsiConfig({ dataDir, sandboxRoots: ["apps/studio/src/bun/rsi"], autoLand: false });

afterAll(async () => {
  delete process.env.YZT_RSI_GOVERNOR_PATH;
  delete process.env.YZT_RSI_GATE_ADAPTIVE;
  resetGovernorCache();
  setRsiConfig(initialRsiConfig);
  await rmTree(dataDir);
});

const REL = "apps/studio/src/bun/rsi/util.ts";

// ── paired-verification ────────────────────────────────────────────────

test("占位假闭环识别：占位假设 / 幻觉文件 / 零测试宣称 success", () => {
  expect(isPlaceholderLog({ hypothesis: "test" })).toBe(true);
  expect(isPlaceholderLog({ hypothesis: "fix bug", changes: [{ file: "target.ts" }] })).toBe(true);
  expect(
    isPlaceholderLog({
      hypothesis: "fix bug",
      changes: [{ file: "apps/studio/src/bun/rsi/util.ts" }],
      testsRun: 0,
      outcome: "success",
    }),
  ).toBe(true);
  expect(
    isPlaceholderLog({
      hypothesis: "fix bug",
      changes: [{ file: "apps/studio/src/bun/rsi/util.ts" }],
      testsRun: 3,
      outcome: "success",
    }),
  ).toBe(false);
});

test("动作文案证据：全失败 / 无实质产出 / 部分失败 / 配对通过", () => {
  expect(evaluateActionStringEvidence([]).reason).toBe("no_executed_action");
  expect(
    evaluateActionStringEvidence([{ result: "写入失败: 权限被拒绝" }]).reason,
  ).toBe("all_actions_failed");
  expect(evaluateActionStringEvidence([{ result: "   " }]).reason).toBe("no_substantive_output");
  expect(
    evaluateActionStringEvidence([{ result: "ok" }, { result: "error: rejected" }]).reason,
  ).toBe("partial_failure");
  expect(evaluateActionStringEvidence([{ result: "ok" }], false).reason).toBe("tests_failed");
  expect(evaluateActionStringEvidence([{ result: "ok" }]).ok).toBe(true);
  // LLM 自评说可采纳不算数：必须有执行证据
  expect(computePairedVerdict(false, [{ result: "ok" }]).reason).toBe("validation_rejected");
  expect(computePairedVerdict(true, [{ result: "ok" }]).reason).toBe("paired_verified");
});

test("有意义代码改动：注释/空白-only 判空补丁，字符串与真实代码改动判有效", () => {
  expect(hasMeaningfulTsChange("export const a = 1;", "export const a = 1;")).toBe(false);
  expect(hasMeaningfulTsChange("export const a = 1;", "// 只加了一行注释\nexport const a = 1;")).toBe(false);
  expect(hasMeaningfulTsChange("export const a = 1;", "export   const   a = 1;")).toBe(false);
  expect(hasMeaningfulTsChange("export const a = 1;", "export const a = 2;")).toBe(true);
  expect(
    hasMeaningfulTsChange('export const url = "https://example.com";', 'export const url = "https://example.org";'),
  ).toBe(true);
  // 字符串里的 // 不是注释，不能被剥掉
  expect(normalizeTsCode('export const u = "https://x"; // tail')).toContain("https://x");
  expect(normalizeTsCode("/* block */ export const a = 1;")).not.toContain("block");
});

test("红线目标：测试只读 / 占位文件 / 沙箱外都被禁，沙箱内源码放行", () => {
  expect(isForbiddenSelfModTarget("apps/studio/src/bun/rsi/util.test.ts").forbidden).toBe(true);
  expect(isForbiddenSelfModTarget("tests/foo.test.ts").reason).toContain("tests_readonly");
  expect(isForbiddenSelfModTarget("apps/studio/src/bun/rsi/target.ts").reason).toContain("placeholder_file");
  expect(isForbiddenSelfModTarget("../evil/util.ts").reason).toBe("path_traversal");
  expect(isForbiddenSelfModTarget("apps/studio/src/bun/agent.ts").reason).toContain("outside_source_whitelist");
  expect(isForbiddenSelfModTarget("send_email").forbidden).toBe(false);
  expect(isForbiddenSelfModTarget(REL).forbidden).toBe(false);
});

test("机器四件套：四关任一不过即拒，渐进通道只放行 NEUTRAL+0 新失败", () => {
  const before = { [REL]: "export function f(): number {\n  return 1;\n}\n" };
  const after = { [REL]: "export function f(): number {\n  return 2;\n}\n" };
  const base = {
    changedFiles: [REL],
    beforeMap: before,
    afterMap: after,
    evolutionActions: [{ target: REL, result: "gates_passed" }],
    regressionAccepted: true,
  };
  // 无源码文件
  expect(
    evaluateSourceMachineGate({ ...base, changedFiles: [], fitness: { verdict: "ACCEPT" } }).reason,
  ).toBe("no_source_target_files");
  // 关2：注释-only 净零差异
  expect(
    evaluateSourceMachineGate({
      ...base,
      afterMap: { [REL]: `// 注释\n${before[REL]}` },
      fitness: { verdict: "ACCEPT" },
    }).reason,
  ).toBe("trivial_or_no_net_code_diff");
  // 关1：测试文件只读
  expect(
    evaluateSourceMachineGate({ ...base, changedFiles: ["tests/a.test.ts"], fitness: { verdict: "ACCEPT" } })
      .reason,
  ).toContain("tests_readonly");
  // 关3：回归门 / fitness 退化
  expect(evaluateSourceMachineGate({ ...base, regressionAccepted: false }).reason).toBe(
    "regression_gate_rejected",
  );
  expect(evaluateSourceMachineGate({ ...base, fitness: { ok: false, verdict: "REJECT" } }).reason).toBe(
    "fitness_regressed",
  );
  // 关4：无机器实证 / NEUTRAL 默认拒，渐进配额才放行
  expect(evaluateSourceMachineGate(base).reason).toBe("no_machine_fitness_evidence");
  expect(evaluateSourceMachineGate({ ...base, fitness: { ok: true, verdict: "NEUTRAL" } }).reason).toBe(
    "fitness_no_lift:NEUTRAL",
  );
  expect(
    evaluateSourceMachineGate({
      ...base,
      fitness: { ok: true, verdict: "NEUTRAL", newFailures: [] },
      progressiveAllowed: true,
    }).reason,
  ).toBe("machine_verified_progressive_no_regression");
  // 正收益裁决放行
  expect(evaluateSourceMachineGate({ ...base, fitness: { ok: true, verdict: "ACCEPT" } }).reason).toBe(
    "machine_verified_fitness",
  );
  expect(evaluateSourceMachineGate({ ...base, fitness: { ok: true, verdict: "IMPROVED" } }).reason).toBe(
    "machine_verified_fitness",
  );
  // 真实任务验收测试
  expect(evaluateSourceMachineGate({ ...base, acceptanceAfter: { allPassed: true } }).reason).toBe(
    "machine_verified_acceptance",
  );
  expect(evaluateSourceMachineGate({ ...base, acceptanceAfter: { degraded: true } }).reason).toBe(
    "acceptance_judge_degraded",
  );
  expect(evaluateSourceMachineGate({ ...base, acceptanceAfter: { allPassed: false } }).reason).toBe(
    "acceptance_not_resolved",
  );
});

// ── edit-contract ──────────────────────────────────────────────────────

test("编辑契约结算四态 + Brier", () => {
  const over = settleContract({
    id: "a1",
    round: 3,
    timestamp: "2026-12-25T00:00:00Z",
    file: REL,
    llmShouldAdopt: true,
    machineShouldAdopt: false,
    confidence: 0.9,
  });
  expect(over.verdict).toBe("overclaimed");
  expect(over.brier).toBeCloseTo(0.81, 4);

  const under = settleContract({ llmShouldAdopt: false, machineShouldAdopt: true, confidence: 0.2 });
  expect(under.verdict).toBe("underclaimed");

  const confirmed = settleContract({ llmShouldAdopt: false, adopted: false });
  expect(confirmed.verdict).toBe("confirmed");
  expect(confirmed.brier).toBeNull();

  const none = settleContract({ happened: true });
  expect(none.verdict).toBe("no_prediction");

  // 兼容 07 嵌套形态（validationResult / proposal）
  const nested = settleContract({
    id: "a2",
    validation_result: { should_adopt: true, machine_should_adopt: true },
    validationResult: { should_adopt: true, machine_should_adopt: true },
    proposal: { target: REL, confidence: 0.7 },
  });
  expect(nested.verdict).toBe("confirmed");
  expect(nested.target).toBe(REL);
});

test("契约统计：claimedAdopt 按模型自评本身计数（不把『都拒绝』的 confirmed 算进去）", () => {
  const rows: Record<string, unknown>[] = [];
  for (let i = 0; i < 9; i += 1) {
    rows.push({ verdict: "overclaimed", llmShouldAdopt: true, machineAdopted: false, confidence: 0.9, brier: 0.81 });
  }
  for (let i = 0; i < 51; i += 1) {
    rows.push({ verdict: "confirmed", llmShouldAdopt: false, machineAdopted: false, confidence: 0.2, brier: 0.04 });
  }
  const st = summarizeContracts(rows, 100);
  expect(st.nPredicted).toBe(60);
  expect(st.claimedAdopt).toBe(9);
  expect(st.claimedAccepted).toBe(0);
  expect(st.confirmed).toBe(51);
  expect(st.overclaimed).toBe(9);
  expect(st.llmAdoptPrecision).toBe(0);
  expect(st.actualAdoptRate).toBe(0);
  expect(st.calibrationGap).toBeGreaterThan(0);
});

test("编辑契约账本：落盘可回读；样本不足不发校准提示，≥10 条给出过度乐观结论", () => {
  const ledger = new EditContractLedger();
  for (let i = 0; i < 10; i += 1) {
    ledger.record({
      entryId: `c${i}`,
      round: i,
      timestamp: new Date().toISOString(),
      file: REL,
      llmShouldAdopt: true,
      machineShouldAdopt: false,
      confidence: 0.9,
    });
  }
  const stats = new EditContractLedger().stats();
  expect(stats.total).toBe(10);
  expect(stats.overclaimed).toBe(10);
  expect(stats.claimedAdopt).toBe(10);
  const hint = formatCalibrationHint();
  expect(hint).toContain("自评校准");
  expect(hint).toContain("明显过于乐观");
  expect(hint).toContain("命中率 0%");
  // 样本不足（窗口只看最近 3 条）→ 空串，不拿噪声教育模型
  expect(formatCalibrationHint({ window: 3 })).toBe("");
});

// ── champion-gate ──────────────────────────────────────────────────────

test("champion 合入门：无 champion / 过期 / 未评测 / 分母不可比 → 放行；低于 champion → 拒", () => {
  const now = Date.parse("2026-12-25T00:00:00Z") / 1000;
  const champ = { benchmarkScore: 0.9, benchmarkTotal: 10, entryId: "c-1", timestamp: "2026-12-24T00:00:00Z" };

  expect(championGateVerdict({ candidateScore: 0.8, champion: null }).verdict).toBe("no_champion");
  expect(championGateVerdict({ candidateScore: 0.8, champion: { ...champ, benchmarkScore: 0 } }).ok).toBe(true);
  // 过期 champion 不再拦人
  expect(
    championGateVerdict({ candidateScore: 0.1, champion: champ, nowTs: now + 8 * 86400, maxAgeDays: 7 }).verdict,
  ).toBe("champion_expired");
  // 候选未评测
  expect(championGateVerdict({ candidateScore: 0, champion: champ, nowTs: now }).verdict).toBe(
    "candidate_unmeasured",
  );
  // 分母变了不硬比
  expect(
    championGateVerdict({ candidateScore: 0.5, champion: champ, candidateTotal: 12, nowTs: now }).verdict,
  ).toBe("denominator_changed");
  // 低于 champion - tolerance 拒
  const below = championGateVerdict({ candidateScore: 0.8, champion: champ, nowTs: now, tolerance: 0.02 });
  expect(below.ok).toBe(false);
  expect(below.verdict).toBe("below_champion");
  // 容忍带内放行
  expect(championGateVerdict({ candidateScore: 0.885, champion: champ, nowTs: now, tolerance: 0.02 }).ok).toBe(true);
  // 环境变量覆盖容忍带
  process.env.YZT_RSI_CHAMPION_TOLERANCE = "0.2";
  expect(championTolerance()).toBe(0.2);
  expect(championGateVerdict({ candidateScore: 0.75, champion: champ, nowTs: now }).ok).toBe(true);
  delete process.env.YZT_RSI_CHAMPION_TOLERANCE;
  expect(championTolerance()).toBe(0.02);
  process.env.YZT_RSI_CHAMPION_MAX_AGE_DAYS = "3";
  expect(championMaxAgeDays()).toBe(3);
  delete process.env.YZT_RSI_CHAMPION_MAX_AGE_DAYS;
});

test("archive.championEntry：只认机器验收通过 + adopted + 基准分>0 的最高分条目", () => {
  const archive = new Archive();
  archive.record({
    id: "old-llm-only",
    round: 1,
    file: REL,
    action: "modify_source_diff",
    reason: "旧口径：LLM 自评采纳",
    adopted: true,
    score: 1.0,
    gates: [],
    timestamp: new Date().toISOString(),
    benchmarkScore: 1.0,
  });
  archive.record({
    id: "machine-low",
    round: 2,
    file: REL,
    action: "modify_source_diff",
    reason: "机器通过",
    adopted: true,
    score: 0.8,
    gates: [],
    timestamp: new Date().toISOString(),
    machineShouldAdopt: true,
    benchmarkScore: 0.8,
    benchmarkTotal: 10,
  });
  archive.record({
    id: "machine-high",
    round: 3,
    file: REL,
    action: "modify_source_diff",
    reason: "机器通过最高分",
    adopted: true,
    score: 0.95,
    gates: [],
    timestamp: new Date().toISOString(),
    machineShouldAdopt: true,
    benchmarkScore: 0.95,
    benchmarkTotal: 10,
  });
  archive.record({
    id: "rejected",
    round: 4,
    file: REL,
    action: "modify_source_diff",
    reason: "被拒",
    adopted: false,
    score: 1,
    gates: [],
    timestamp: new Date().toISOString(),
    machineShouldAdopt: true,
    benchmarkScore: 1,
  });
  expect(archive.championEntry()?.id).toBe("machine-high");
});

// ── gate-governor ──────────────────────────────────────────────────────

test("自适应门控：有界放宽 → fitness REJECT 立即回退 → 采纳回紧 → reset 回种子", () => {
  const g = new GateGovernor(join(dataDir, "gov-bounds.json"));
  const seed = g.effectiveParams();
  for (let i = 0; i < 40; i += 1) {
    g.observeRejection("M-COMPLEXITY", "cc overflow");
    g.observeAdoption(false);
    g.recompute();
  }
  const eff = g.effectiveParams();
  expect(eff.cc_tolerance).toBeGreaterThan(seed.cc_tolerance);
  for (const key of Object.keys(eff) as Array<keyof typeof eff>) {
    const [lo, hi] = BOUNDS[key];
    expect(eff[key]).toBeGreaterThanOrEqual(lo);
    expect(eff[key]).toBeLessThanOrEqual(hi);
  }
  // 真 fitness REJECT → 立即回退一档（收紧不受冷却窗限制）
  const before = g.effectiveParams().cc_tolerance;
  g.observeFitness("REJECT", ["some.test::failed"]);
  expect(g.effectiveParams().cc_tolerance).toBeLessThan(before);
  // 真实采纳 → 向种子回紧但绝不比种子更严
  for (let i = 0; i < 10; i += 1) g.observeAdoption(true);
  for (const key of Object.keys(eff) as Array<keyof typeof eff>) {
    expect(g.effectiveParams()[key]).toBeGreaterThanOrEqual(seed[key]);
  }
  g.reset();
  expect(g.effectiveParams()).toEqual(seed);
  expect(ADJUST_COOLDOWN_SEC).toBeGreaterThanOrEqual(60);
  expect(STEPS.cc_tolerance).toBe(1);
});

test("语义门不放宽阈值，只产出定向引导", () => {
  const g = new GateGovernor(join(dataDir, "gov-semantic.json"));
  const seed = g.effectiveParams();
  for (let i = 0; i < 5; i += 1) {
    g.observeRejection("M-DEAD-FIELD", "unused variable");
    g.observeAdoption(false);
    g.recompute();
  }
  expect(g.effectiveParams()).toEqual(seed);
  expect(g.snapshot().guidance).toContain("未被引用的中间变量");
  // MACHINE_GATE 的 fitness_no_lift 也转引导
  g.observeRejection("MACHINE_GATE", "fitness_no_lift:NEUTRAL");
  expect(g.snapshot().guidance).toContain("真实可测的行为改进");
});

test("放宽有冷却窗：冷却期内只放宽一次；收紧立即生效", () => {
  const g = new GateGovernor(join(dataDir, "gov-cooldown.json"));
  for (let i = 0; i < 5; i += 1) {
    g.observeRejection("M-COMPLEXITY", "cc");
    g.observeAdoption(false);
    g.recompute();
  }
  const once = g.effectiveParams().cc_tolerance;
  expect(once).toBe(seedParams().cc_tolerance + STEPS.cc_tolerance);
  g.observeFitness("REJECT", ["a::b"]);
  expect(g.effectiveParams().cc_tolerance).toBeLessThan(once);
});

test("创新探索槽：每 8 轮 + 连续零采纳≥4 才开；关闭自适应时永不开", () => {
  process.env.YZT_RSI_GATE_ADAPTIVE = "0";
  expect(innovationSlotOpen(8, 10)).toBe(false);
  process.env.YZT_RSI_GATE_ADAPTIVE = "1";
  expect(innovationSlotOpen(7, 10)).toBe(false);
  expect(innovationSlotOpen(8, 3)).toBe(false);
  expect(innovationSlotOpen(8, 4)).toBe(true);
  delete process.env.YZT_RSI_GATE_ADAPTIVE;
});

test("生成端与验收端共读同一份 effectiveParams（单一真源）", () => {
  const path = join(dataDir, "gov-single-source.json");
  process.env.YZT_RSI_GOVERNOR_PATH = path;
  process.env.YZT_RSI_META_MAX_DIFF_LINES = "200";
  resetGovernorCache();
  const gov = currentGovernor();
  for (let i = 0; i < 4; i += 1) {
    gov.observeRejection("M-DIFF-SIZE", "too big");
    gov.observeAdoption(false);
    gov.recompute();
  }
  const eff = effectiveGateParams();
  expect(eff.max_diff_lines).toBeGreaterThan(200);
  const gate = new MetaEvolutionGate();
  expect(gate.maxDiffLines).toBe(Math.round(eff.max_diff_lines));
  delete process.env.YZT_RSI_META_MAX_DIFF_LINES;
  delete process.env.YZT_RSI_GOVERNOR_PATH;
  resetGovernorCache();
});

// ── meta-evolution-gate ────────────────────────────────────────────────

test("元进化门：宪法文件拒绝；空补丁 M-NO-OP；diff 限幅；复杂度有界；速率限制", () => {
  const gate = new MetaEvolutionGate();
  const constitution = [...CONSTITUTION_FILES][0] as string;
  expect(gate.evaluate({ filePath: constitution, newCode: "export const x = 1;" }).ruleId).toBe(
    "M-CONSTITUTION",
  );

  const before = `export function calc(x: number): number {\n  if (x > 0) {\n    return x;\n  }\n  return 0;\n}\n`;
  // 只改注释 → M-NO-OP
  expect(
    gate.evaluate({ filePath: REL, oldCode: before, newCode: `// note\n${before}` }).ruleId,
  ).toBe("M-NO-OP");

  // 复杂度超界（默认 tolerance=0 / ratio=1）
  const moreComplex = `export function calc(x: number): number {\n  if (x > 0) {\n    if (x > 10) { return x * 2; }\n    return x;\n  }\n  return 0;\n}\n`;
  const ccRes = gate.evaluate({ filePath: REL, oldCode: before, newCode: moreComplex });
  expect(ccRes.passed).toBe(false);
  expect(ccRes.ruleId).toBe("M-COMPLEXITY");

  // 非沙箱文件不归元进化管辖 → 放行
  expect(
    gate.evaluate({ filePath: "packages/other/x.ts", oldCode: before, newCode: "" }).passed,
  ).toBe(true);

  // 速率限制：cosumeQuota 后同一文件再评估 → M-RATE-LIMIT
  gate.consumeQuota(REL);
  const afterQuota = new MetaEvolutionGate().evaluate({
    filePath: REL,
    oldCode: before,
    newCode: `${before}\nexport const extra = 1;\n`,
  });
  expect(afterQuota.ruleId).toBe("M-RATE-LIMIT");
});

test("countChangedLines：LCS 行级变更数（等长替换不再恒为 0）", () => {
  expect(countChangedLines("a\nb\nc", "a\nb\nc")).toBe(0);
  expect(countChangedLines("a\nb\nc", "a\nB\nc")).toBe(2);
  expect(countChangedLines("a\nb\nc", "a\nb\nc\nd")).toBe(1);
});