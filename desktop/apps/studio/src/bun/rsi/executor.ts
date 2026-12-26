/**
 * L1 执行器：检查点 → 原子写入 → 命令门 → fitness 裁决 → 采纳/回滚。
 * 对应 YANZHITI07 SourceCodeEvolutionExecutor 的 12 门渐进式管线。
 */
import { Archive } from "./archive";
import { Checkpoint } from "./checkpoint";
import { championGateVerdict } from "./champion-gate";
import { rsiConfig } from "./config";
import { FitnessJudge } from "./fitness";
import { GateRunner } from "./gates";
import { EvolutionAnchors } from "./evolution-anchors";
import { currentGovernor, effectiveGateParams } from "./gate-governor";
import { checkWritable } from "./invariants";
import { chatJson } from "./local-llm";
import { MetaEvolutionGate } from "./meta-evolution-gate";
import { runProductionSmoke } from "./smoke-probes";
import { VetoGate } from "./veto-gate";
import { evaluateSourceMachineGate } from "./paired-verification";
import { buildStructureIndex, renderStructureIndex, replaceBySymbol } from "./structure-index";
import { topLevelExports } from "./util";
import { rsiLog } from "./log";
import { detectRegression } from "./regression";
import { checkIntegrity } from "./source-integrity";
import { dataPath, loadJson, readText, writeAtomic } from "./store";
import { diffStats, isRecord, runCommand, uid } from "./util";
import type {
  EvolutionResult,
  Experience,
  GateResult,
  ModelEndpoint,
  Proposal,
} from "./types";

export interface ExecutorDeps {
  archive?: Archive;
  checkpoint?: Checkpoint;
  fitness?: FitnessJudge;
  /** APEX 预算与谱系（可选注入）。 */
  apex?: {
    budget: { canSpend(compiles?: number, tokens?: number): boolean; spend(compiles: number, tokens: number): void };
    lineage: { record(node: { id: string; parent?: string; adopted: boolean; score: number; timestamp: string }): void };
  };
}

/** 按名外科编辑：给模型结构索引，输出 target + 完整新函数体，用行号区间替换。 */
async function resolveBySymbol(
  proposal: Proposal,
  before: string,
  endpoint?: ModelEndpoint,
): Promise<{ oldText: string; newText: string; reason: string } | { reason: string }> {
  const target = typeof proposal.params.target === "string" ? proposal.params.target : "";
  const newCode = typeof proposal.params.code === "string" ? proposal.params.code : "";
  if (target && newCode) {
    const replaced = replaceBySymbol(before, target, newCode);
    if (!replaced) return { reason: `按名定位失败或歧义: ${target}` };
    // 自检：TS 行号区间替换容易因类型注解/对象字面量截断，坏代码必须在回退前拦住
    if (!structurallySound(before, replaced)) {
      return { reason: "按名编辑自检失败（语法或导出符号破坏），回退精确 diff 通道" };
    }
    const spans = buildStructureIndex(before);
    const span = spans.find((s) => s.name === target || `${s.owner ?? ""}.${s.name}` === target);
    const oldText = span
      ? before.split(/\r?\n/).slice(span.start - 1, span.end).join("\n")
      : "";
    return { oldText, newText: newCode, reason: "提案自带按名外科编辑" };
  }
  // 无现成 diff 时，用结构索引让模型补一份（弱模型/推理模型更稳）
  const hint = typeof params_hint(proposal) === "string" ? params_hint(proposal) : proposal.reason;
  const index = renderStructureIndex(buildStructureIndex(before));
  if (!index.trim()) return { reason: "文件无可用结构索引" };
  const result = await chatJson(
    `下面是 TypeScript 文件的结构索引（不是全文），请针对改进意图输出**按名外科编辑**：
${index}

改进意图：${hint}

规则：target 必须是索引里真实存在的函数名/类名/类名.方法名；code 是该函数/方法的完整新代码体（≤60 行）；
不要重写未列出的部分；严禁把查表/映射改回 switch/if 分支链；保持公开签名不变。
只输出 JSON：{"target":"...","code":"..."}`,
    { system: "你是严谨的工程师，只输出严格 JSON。", endpoint, maxTokens: 8192 },
  );
  if (!result.ok) return { reason: `按名编辑生成失败: ${result.reason}` };
  const parsed: unknown = result.data;
  if (!isRecord(parsed) || typeof parsed.target !== "string" || typeof parsed.code !== "string") {
    return { reason: "按名编辑 JSON 结构不合法" };
  }
  const replaced = replaceBySymbol(before, parsed.target, parsed.code);
  if (!replaced) return { reason: `模型给出的 target 定位失败: ${parsed.target}` };
  if (!structurallySound(before, replaced)) {
    return { reason: "模型按名编辑自检失败，回退精确 diff 通道" };
  }
  const spans = buildStructureIndex(before);
  const span = spans.find((s) => s.name === parsed.target || `${s.owner ?? ""}.${s.name}` === parsed.target);
  const oldText = span ? before.split(/\r?\n/).slice(span.start - 1, span.end).join("\n") : "";
  return { oldText, newText: parsed.code, reason: "模型基于结构索引生成按名编辑" };
}

function params_hint(proposal: Proposal): unknown {
  return proposal.params.hint;
}

/** 按名编辑自检：语法可解析 + 顶层导出符号不丢。 */
function structurallySound(before: string, after: string): boolean {
  try {
    new Bun.Transpiler({ loader: "ts" }).transformSync(after);
  } catch {
    return false;
  }
  const beforeExports = topLevelExports(before);
  const afterExports = topLevelExports(after);
  for (const name of beforeExports) if (!afterExports.has(name)) return false;
  return true;
}

/** 从提案参数中解析精确替换；缺失时用本地模型基于真实摘录补一份。 */
async function resolveDiff(
  proposal: Proposal,
  before: string,
  endpoint?: ModelEndpoint,
): Promise<{ oldText: string; newText: string; reason: string } | { reason: string }> {
  const params = proposal.params;
  const directOld = typeof params.old_text === "string" ? params.old_text : "";
  const directNew = typeof params.new_text === "string" ? params.new_text : "";
  if (directOld.length > 0 && directNew.length > 0) {
    return { oldText: directOld, newText: directNew, reason: "提案自带精确 diff" };
  }

  const hint = typeof params.hint === "string" ? params.hint : proposal.reason;
  if (!hint) return { reason: "缺少 old_text/new_text，且无改进方向 hint" };

  const prompt = `请为下面这个 TypeScript 文件生成**一处**外科式修改，解决目标：${hint}

要求：
- old_text 必须从下面源码摘录中逐字复制（含缩进/换行），且只出现一次；
- new_text 只替换这一段，其它内容必须保持不变；
- 不要删除或改名任何 export；新增函数必须有调用；
- 不要输出 markdown 围栏，只输出 JSON：{"old_text":"...","new_text":"..."}

源码：
\`\`\`ts
${before.slice(0, 12000)}
\`\`\``;
  const result = await chatJson(prompt, {
    system: "你是严谨的工程师，只输出严格 JSON。",
    endpoint,
  });
  if (!result.ok) return { reason: `补全 diff 失败: ${result.reason}` };
  const parsed: unknown = result.data;
  if (!isRecord(parsed) || typeof parsed.old_text !== "string" || typeof parsed.new_text !== "string") {
    return { reason: "补全 diff 的 JSON 结构不合法" };
  }
  return { oldText: parsed.old_text, newText: parsed.new_text, reason: "模型基于真实源码补全 diff" };
}

export class Executor {
  private readonly archive: Archive;
  private readonly checkpoint: Checkpoint;
  private readonly fitness: FitnessJudge;
  private readonly deps: ExecutorDeps;

  constructor(deps: ExecutorDeps = {}) {
    this.deps = deps;
    this.archive = deps.archive ?? new Archive();
    this.checkpoint = deps.checkpoint ?? new Checkpoint();
    this.fitness = deps.fitness ?? new FitnessJudge();
  }

  /** 执行一次提案；无论成功失败都返回 EvolutionResult，不抛错。 */
  async apply(
    proposal: Proposal,
    round: number,
    endpoint?: ModelEndpoint,
  ): Promise<EvolutionResult> {
    const started = Date.now();
    const empty = (reason: string, gates: GateResult[] = [], ruleId?: string): EvolutionResult => ({
      ok: false,
      round,
      file: proposal.target,
      gates,
      reason,
      rollbackPerformed: false,
      testsPassed: 0,
      testsTotal: 0,
      elapsedMs: Date.now() - started,
      score: 0,
      machineShouldAdopt: false,
      ruleId,
    });

    const cfg = rsiConfig();
    const relRaw =
      typeof proposal.params.file_path === "string" && proposal.params.file_path.length > 0
        ? proposal.params.file_path
        : proposal.target;
    const writable = checkWritable(relRaw);
    if (!writable.ok || !writable.rel || !writable.abs) return empty(writable.reason);

    const before = readText(writable.abs);
    if (before === undefined) return empty(`目标文件不存在或不可读: ${writable.rel}`);

    // 优先按名外科编辑（YANZHITI07 agent_dev 通道），失败再回退 old_text/new_text 精确替换
    const diff = await resolveBySymbol(proposal, before, endpoint).then((r) =>
      "oldText" in r ? r : resolveDiff(proposal, before, endpoint),
    );
    if (!("oldText" in diff)) return empty(diff.reason);
    const after = before.replace(diff.oldText, diff.newText);
    if (after === before) return empty("new_text 与 old_text 相同，无实际改动");

    const cost = Math.max(1, diffStats(diff.oldText, diff.newText).changed * 4);
    if (this.deps.apex && !this.deps.apex.budget.canSpend(1, cost)) {
      return empty("APEX 进化预算不足，本轮跳过");
    }

    // 源码完整性：引擎关键 API 签名被改坏会让整个系统停摆，先于其他门拒绝
    const integrity = checkIntegrity(writable.rel, after);
    if (!integrity.ok) {
      const gate: GateResult = { name: "G0-integrity", ok: false, reason: integrity.reason };
      this.recordRejected(proposal, round, writable.rel, [gate], 0, integrity.reason);
      return empty(integrity.reason, [gate]);
    }

    // 去退化：拦「查表改回 switch」这类倒退式提案（YANZHITI07 archive.detect_regression）
    const regression = detectRegression(before, after);
    if (regression.regression) {
      const gate: GateResult = { name: "G0-regression", ok: false, reason: regression.reason };
      this.recordRejected(proposal, round, writable.rel, [gate], 0, regression.reason);
      return empty(regression.reason, [gate], "G0-regression");
    }

    // 主动否决门（VetoGate）：规则级廉价否决（自改核心循环 / 拆保护门 / 降覆盖 / 高频过拟合）
    const veto = new VetoGate().check({
      target: writable.rel,
      action: proposal.action,
      remedy: proposal.reason,
      freq: this.archive.all().filter((e) => e.file === writable.rel).length,
    });
    if (veto.vetoed) {
      const gate: GateResult = { name: "V-veto", ok: false, reason: veto.reasons.join("; ") };
      this.recordRejected(proposal, round, writable.rel, [gate], 0, veto.reasons.join("; "));
      return empty(`否决门拒绝: ${veto.rulesTriggered.join(", ")} (${veto.reasons.join("; ")})`, [gate], "VETO");
    }

    // 元进化门（M-CONSTITUTION / M-DIFF-SIZE / M-COMPLEXITY / M-NO-OP / M-RATE-LIMIT）：
    // 引擎自修改的宪法闸 —— 裁判故障 fail-closed，不得放行。
    const metaGate = new MetaEvolutionGate();
    const meta = metaGate.evaluate({
      filePath: writable.rel,
      newCode: after,
      oldCode: before,
      description: proposal.reason,
    });
    if (!meta.passed) {
      const gate: GateResult = { name: meta.ruleId || "M-META", ok: false, reason: meta.reason };
      this.recordRejected(proposal, round, writable.rel, [gate], 0, meta.reason);
      return empty(`元进化门拒绝: ${meta.ruleId} ${meta.reason}`, [gate], meta.ruleId);
    }

    // G1-G9 静态门（写入前）
    const staticGates = GateRunner.run({
      rel: writable.rel,
      abs: writable.abs,
      before,
      after,
      oldText: diff.oldText,
      newText: diff.newText,
      round,
    });
    const staticFailures = staticGates.filter((g) => !g.ok);
    if (staticFailures.length > 0) {
      const firstFail = staticFailures[0];
      const ruleId = ruleIdFromGate(firstFail?.name ?? "");
      this.recordRejected(proposal, round, writable.rel, staticGates, 0, staticFailures.map((g) => g.reason).join("; "));
      return {
        ...empty(`静态门失败: ${staticFailures.map((g) => g.name).join(", ")}`, staticGates, ruleId),
      };
    }

    // 未开启自动落地：只产出候选补丁，不碰源码
    if (!cfg.autoLand) {
      const patch = `--- a/${writable.rel}\n+++ b/${writable.rel}\n@@\n-${diff.oldText}\n+${diff.newText}\n`;
      const patchPath = dataPath("patches", `${round}-${uid("p")}.patch`);
      writeAtomic(patchPath, patch);
      rsiLog("info", "candidate", "候选补丁已保存，未自动落地", { target: writable.rel, path: patchPath });
      return {
        ...empty(`autoLand=false，候选补丁: ${patchPath}`, staticGates),
        ok: true,
        candidateOnly: true,
        reason: `候选补丁（未落地）: ${patchPath}`,
      };
    }

    // 检查点 + 原子写入
    const snapshot = this.checkpoint.create(round, [writable.rel]);
    if (!snapshot) return empty("创建检查点失败，拒绝写入");
    if (!writeAtomic(writable.abs, after)) return empty("原子写入失败");
    rsiLog("info", "apply", "源码改动已写入，等待命令门验证", { target: writable.rel, round });

    // G10-G12 命令门（真实项目工具链）
    // 若仓库已有基线失败（yanzhiti rsi baseline），判据为「不引入新失败」。
    if (cfg.verifyPrepareCommand.length > 0) {
      const prep = await runCommand(cfg.verifyPrepareCommand, cfg.repoRoot, 60_000);
      rsiLog("info", "verify-prepare", `验证前准备命令 exit ${prep.code}`, {
        command: cfg.verifyPrepareCommand.join(" "),
      });
    }
    const storedBaseline = loadJson<string[]>("verify-baseline.json");
    const baselineFailures = Array.isArray(storedBaseline) ? storedBaseline : undefined;
    this.fitness.setBaseline(baselineFailures ?? []);
    const outputs: string[] = [];
    const commandGates = await GateRunner.runCommands(
      (output) => outputs.push(output),
      baselineFailures,
    );
    // G16 生产路径冒烟探针（门 6.5）：登记过的引擎核心文件在真实调用路径上撞一次
    const smoke = await runProductionSmoke(writable.rel);
    commandGates.push({ name: "G16-smoke-probe", ok: smoke.ok, reason: smoke.reason });
    const allGates = [...staticGates, ...commandGates];
    const verdict = this.fitness.evaluate({ before, after, gates: allGates, commandOutputs: outputs });
    // 真 fitness 裁决回灌自适应治理器：出现新失败 / REJECT 时立即收紧一档护栏
    currentGovernor().observeFitness(verdict.verdict, verdict.newFailures);

    if (!verdict.ok) {
      const restored = this.checkpoint.restore(snapshot);
      const reason = `${verdict.reason}${restored ? "（已回滚）" : "（回滚失败，请人工检查）"}`;
      const failedGate = allGates.find((g) => !g.ok && !g.name.startsWith("G12-"));
      const ruleId = failedGate ? ruleIdFromGate(failedGate.name) : "FITNESS_REJECT";
      this.recordRejected(proposal, round, writable.rel, allGates, verdict.score, reason);
      rsiLog("error", "rollback", reason, { target: writable.rel, round });
      return {
        ok: false,
        round,
        file: writable.rel,
        gates: allGates,
        reason,
        rollbackPerformed: restored,
        testsPassed: allGates.filter((g) => g.ok && g.name === "G11-test").length,
        testsTotal: 1,
        elapsedMs: Date.now() - started,
        score: 0,
        machineShouldAdopt: false,
        ruleId,
      };
    }

    // 机器四件套（P0）：LLM 自评不再决定采纳 —— 真实净 diff / 红线 / 回归 / 机器实证
    // 全过才允许 adopted=true。受控渐进通道（NEUTRAL + 0 新失败，每日限额）才放行。
    const gateParams = effectiveGateParams();
    const progressiveQuota = Math.max(0, Math.round(gateParams.progressive_max_per_day));
    const progressiveUsed = this.archive.progressiveAdoptionsToday();
    const progressiveAllowed = progressiveQuota > 0 && progressiveUsed < progressiveQuota;
    const machine = evaluateSourceMachineGate({
      evolutionActions: [{ target: writable.rel, result: "gates_passed" }],
      changedFiles: [writable.rel],
      beforeMap: { [writable.rel]: before },
      afterMap: { [writable.rel]: after },
      fitness: { ok: verdict.ok, verdict: verdict.verdict, newFailures: verdict.newFailures },
      regressionAccepted: true,
      progressiveAllowed,
    });
    if (!machine.ok) {
      const restored = this.checkpoint.restore(snapshot);
      const gate: GateResult = { name: "M-machine-gate", ok: false, reason: machine.reason };
      const reason = `机器四件套拒绝: ${machine.reason}${restored ? "（已回滚）" : "（回滚失败，请人工检查）"}`;
      this.recordRejected(proposal, round, writable.rel, [...allGates, gate], 0, reason);
      rsiLog("warn", "rollback", reason, { target: writable.rel, round });
      return {
        ok: false,
        round,
        file: writable.rel,
        gates: [...allGates, gate],
        reason,
        rollbackPerformed: restored,
        testsPassed: 0,
        testsTotal: 1,
        elapsedMs: Date.now() - started,
        score: 0,
        machineShouldAdopt: false,
        machineReason: machine.reason,
        ruleId: "MACHINE_GATE",
      };
    }

    // champion 合入门（P1-5B）：机器验收通过只是必要条件，还要不差于当前 champion
    const championEntry = this.archive.championEntry();
    const champion = championGateVerdict({
      candidateScore: verdict.score,
      candidateTotal: allGates.length,
      champion: championEntry
        ? {
            entryId: championEntry.id,
            benchmarkScore: championEntry.benchmarkScore,
            benchmarkTotal: championEntry.benchmarkTotal,
            timestamp: championEntry.timestamp,
          }
        : null,
    });
    if (!champion.ok) {
      const restored = this.checkpoint.restore(snapshot);
      const gate: GateResult = { name: "M-champion-gate", ok: false, reason: champion.reason };
      const reason = `champion 合入门拒绝: 候选 ${champion.candidateScore} < champion ${champion.championScore}（容差 ${champion.tolerance}）${restored ? "（已回滚）" : "（回滚失败，请人工检查）"}`;
      this.recordRejected(proposal, round, writable.rel, [...allGates, gate], 0, reason);
      rsiLog("warn", "rollback", reason, { target: writable.rel, round });
      return {
        ok: false,
        round,
        file: writable.rel,
        gates: [...allGates, gate],
        reason,
        rollbackPerformed: restored,
        testsPassed: 0,
        testsTotal: 1,
        elapsedMs: Date.now() - started,
        score: 0,
        machineShouldAdopt: false,
        machineReason: champion.reason,
        ruleId: "M-CHAMPION-GATE",
      };
    }

    // 采纳：记录存档 / 谱系 / 预算
    const experience: Experience = {
      pattern: proposal.reason.slice(0, 240),
      applicableWhen: writable.rel,
      evidence: `${allGates.length}/${allGates.length} 门通过；${diff.reason}`,
      failureBoundary: "仅在静态门 + typecheck/test/lint 全绿时采纳",
    };
    const id = uid("a-");
    const benchmarkTotal = allGates.length;
    this.archive.record({
      id,
      round,
      file: writable.rel,
      action: proposal.action,
      reason: proposal.reason,
      adopted: true,
      score: verdict.score,
      gates: allGates,
      experience,
      timestamp: new Date().toISOString(),
      llmShouldAdopt: proposal.shouldAdopt,
      machineShouldAdopt: true,
      machineReason: machine.reason,
      confidence: proposal.confidence,
      benchmarkScore: verdict.score,
      benchmarkTotal,
    });
    // 元进化配额延迟消耗：采纳落地后才计入日配额
    metaGate.consumeQuota(writable.rel);
    // 进化锚点（本仓原创）：从本次采纳的 diff 派生回归锁，后续该文件的改动必须保持
    new EvolutionAnchors().recordAdoption({ round, file: writable.rel, before, after });
    this.deps.apex?.budget.spend(1, cost);
    this.deps.apex?.lineage.record({
      id,
      adopted: true,
      score: verdict.score,
      timestamp: new Date().toISOString(),
    });
    rsiLog("info", "adopt", "源码改动通过全部验证门并采纳", {
      target: writable.rel,
      round,
      score: verdict.score,
      machineReason: machine.reason,
    });
    return {
      ok: true,
      round,
      file: writable.rel,
      gates: allGates,
      reason: verdict.reason,
      rollbackPerformed: false,
      testsPassed: 1,
      testsTotal: 1,
      elapsedMs: Date.now() - started,
      score: verdict.score,
      machineShouldAdopt: true,
      machineReason: machine.reason,
      benchmarkScore: verdict.score,
      benchmarkTotal,
    };
  }

  private recordRejected(
    proposal: Proposal,
    round: number,
    file: string,
    gates: GateResult[],
    score: number,
    reason: string,
  ): void {
    this.archive.record({
      id: uid("a-"),
      round,
      file,
      action: proposal.action,
      reason: `${proposal.reason} | 拒绝: ${reason}`.slice(0, 800),
      adopted: false,
      score,
      gates,
      timestamp: new Date().toISOString(),
      llmShouldAdopt: proposal.shouldAdopt,
      machineShouldAdopt: false,
      confidence: proposal.confidence,
    });
  }
}

/** 门名 → 自适应门控/元进化规则 ID（只映射预算/节流类；语义门原样保留）。 */
function ruleIdFromGate(gateName: string): string {
  if (gateName === "G6-diff-limit") return "M-DIFF-SIZE";
  if (gateName === "G7-complexity") return "M-COMPLEXITY";
  if (gateName === "G13-no-op") return "M-NO-OP";
  return gateName;
}
