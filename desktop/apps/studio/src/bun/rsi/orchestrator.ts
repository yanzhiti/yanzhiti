/**
 * RSI 引擎总线：把 L1 闭环、L2 策略层、L3 架构层、APEX 资产层接成单一入口。
 * 与 YANZHITI07 `orchestrator.py::get_engine()` 对应。
 */
import { ArchitectureFitnessChecker } from "./architecture-fitness";
import { ArchitectureSearchLoop } from "./architecture-search";
import { getApexSingletons } from "./apex-layer";
import { Archive } from "./archive";
import { CausalAnalyzer } from "./causal-analyzer";
import { CompactionGuard } from "./compaction-guard";
import { reloadRsiConfig, rsiConfig } from "./config";
import { CostTracker } from "./cost-tracker";
import { EditContractLedger } from "./edit-contract";
import { EvolutionAnchors } from "./evolution-anchors";
import { FailureLedger } from "./failure-ledger";
import { Executor } from "./executor";
import { currentGovernor } from "./gate-governor";
import { FeedbackLoop } from "./feedback";
import { HybridRouter } from "./hybrid-router";
import { IntentGuard } from "./intent-guard";
import { IntrinsicMotivation } from "./intrinsic-motivation";
import { chatText, discoverEndpoint, type ChatOptions } from "./local-llm";
import { MetaLearningLoop } from "./meta-learning";
import { ModelPool } from "./model-pool";
import { FOUNDRY_LEDGER } from "./feature-foundry";
import { RealTaskQueue } from "./real-task-queue";
import { Observation } from "./observation";
import { ProposalBudget } from "./proposal-budget";
import { PseudoImprovementDetector } from "./pseudo-improvement";
import { RsiLoop } from "./rsi-loop";
import { SaturationDetector } from "./saturation";
import { SelfHeal } from "./self-heal";
import { SelfKnowledge } from "./self-knowledge";
import { SkillFactory } from "./skill-extract";
import { JsonlStore } from "./store";
import { WeaknessCooldown } from "./weakness-cooldown";
import { WorldModel } from "./world-model";
import type { CycleResult, FlywheelSnapshot, ModelEndpoint, RsiResult } from "./types";

export class RsiEngine {
  readonly observation = new Observation();
  readonly archive = new Archive();
  readonly feedback = new FeedbackLoop();
  readonly cooldown = new WeaknessCooldown();
  readonly meta = new MetaLearningLoop();
  readonly world = new WorldModel();
  readonly cost = new CostTracker();
  readonly saturation = new SaturationDetector();
  readonly knowledge = new SelfKnowledge();

  // L2 补充能力
  readonly selfHeal = new SelfHeal(this.feedback);
  readonly skills = new SkillFactory();
  readonly compaction = new CompactionGuard();
  readonly intent = new IntentGuard();
  readonly router = new HybridRouter();
  readonly modelPool = new ModelPool();
  readonly intrinsic = new IntrinsicMotivation();
  readonly causal = new CausalAnalyzer();
  readonly pseudo = new PseudoImprovementDetector();
  readonly proposalBudget = new ProposalBudget();

  // APEX 资产层
  readonly apex = getApexSingletons();

  readonly executor: Executor;
  readonly loop: RsiLoop;

  constructor() {
    this.executor = new Executor({
      archive: this.archive,
      apex: { budget: this.apex.budget, lineage: this.apex.lineage },
    });
    this.loop = new RsiLoop({
      observation: this.observation,
      archive: this.archive,
      executor: this.executor,
      feedback: this.feedback,
      cooldown: this.cooldown,
      meta: this.meta,
      world: this.world,
      cost: this.cost,
      saturation: this.saturation,
      knowledge: this.knowledge,
    });
  }

  /** 探测本地模型端点（CLI `rsi probe` / 自动发现共用）。 */
  async probe(): Promise<RsiResult<ModelEndpoint>> {
    const found = await discoverEndpoint();
    if (found.ok) {
      this.modelPool.register(found.data.model);
      this.modelPool.reportOk(found.data.model);
      this.loop.setEndpoint(found.data);
    }
    return found;
  }

  async cycle(): Promise<CycleResult> {
    const result = await this.loop.runCycle();
    this.afterCycle(result);
    return result;
  }

  start(intervalMs?: number): void {
    this.loop.start(intervalMs);
  }

  stop(): void {
    this.loop.stop();
  }

  halt(): void {
    this.loop.halt();
  }

  resume(): void {
    this.loop.resume();
  }

  /** 每轮后的 L2/APEX 反馈消费（观测层异常不影响循环结果）。 */
  private afterCycle(result: CycleResult): void {
    try {
      for (const rejected of result.rejected) {
        this.selfHeal.recordFailure(rejected.file ?? "unknown", rejected.reason);
        this.cooldown.cooldown(rejected.file ?? "unknown");
      }
      for (const adopted of result.adopted) {
        const rating = Math.max(1, Math.min(5, Math.round(adopted.score * 5)));
        this.skills.extract({
          intent: adopted.reason,
          steps: adopted.gates.map((g) => g.name),
          rating,
        });
        this.modelPool.reportOk(this.loop.status().endpoint?.model ?? "local");
        // APEX：把成功的改进登记为可复用程序资产
        const programId = `rsi-${adopted.file ?? "unknown"}-${result.round}`;
        this.apex.library.register({
          id: programId,
          name: `改进 ${adopted.file ?? "unknown"}`,
          description: adopted.reason,
          steps: adopted.gates.map((g) => `${g.name}: ${g.reason}`),
          health: adopted.score,
          score: adopted.score,
          mounts: 0,
          createdAt: new Date().toISOString(),
        });
      }
      const speed = result.adopted.length / Math.max(1, result.proposals.length);
      const bonus = this.intrinsic.reward(1 - speed, speed);
      this.causal.analyze(`round-${result.round}`, [
        { source: "adoption", weight: speed + bonus },
        { source: "rejection", weight: result.rejected.length },
      ]);
      if (result.rejected.length > 0) {
        this.router.reportHeavyFailure();
        this.modelPool.reportFailure(this.loop.status().endpoint?.model ?? "local");
      } else {
        this.router.reportHeavySuccess();
      }
      if (result.proposals.length > 0) {
        const last = result.proposals[result.proposals.length - 1];
        const first = result.proposals[0];
        if (last && first && result.adopted.length > 0) {
          this.proposalBudget.spend(Math.max(1, Math.round(result.adopted[0]?.score ?? 0.5) * 1000));
        }
      }
    } catch {
      // no_raise：反馈消费失败不能影响已完成的循环结果
    }
  }

  /** 飞轮健康度快照（CLI / RPC / 仪表盘共用）。 */
  flywheel(): FlywheelSnapshot {
    const status = this.loop.status();
    const archive = this.archive.summary();
    const counts = {
      ...this.cost.summary(),
      ...this.cooldown.summary(),
      ...this.saturation.summary(),
      ...this.apex.budget.summary(),
      ...this.apex.lineage.summary(),
    };
    const cfg = rsiConfig();
    const governance = currentGovernor().snapshot();
    const contractStats = new EditContractLedger().stats();
    const champion = this.archive.championEntry();
    const anchors = new EvolutionAnchors().all().length;
    const failureLedger = new FailureLedger();
    const failureSummary = failureLedger.summary();
    const tasks = new RealTaskQueue().stats();
    let foundry = { adopted: 0, rejected: 0 };
    try {
      const rows = new JsonlStore<Record<string, unknown>>(FOUNDRY_LEDGER).all();
      foundry = {
        adopted: rows.filter((r) => r.status === "adopted").length,
        rejected: rows.filter((r) => r.status === "rejected").length,
      };
    } catch {
      // no_raise
    }
    return {
      running: status.running,
      phase: status.phase,
      round: status.round,
      totalCycles: status.cycles,
      adopted: archive.accepted ?? 0,
      rejected: archive.rejected ?? 0,
      rollbackCount: archive.rejected ?? 0,
      skillsExtracted: this.skills.list().length,
      openCandidates: this.selfHeal.candidates().length,
      model: {
        available: Boolean(status.endpoint),
        source: status.endpoint?.source ?? "none",
        model: status.endpoint?.model ?? "",
      },
      levels: {
        L0: this.apex.permissions.check("L0", "add") ? 1 : 0,
        L1: this.apex.permissions.check("L1", "add") ? 1 : 0,
        L2: this.apex.permissions.check("L2", "add") ? 1 : 0,
        L3: this.apex.permissions.check("L3", "add") ? 1 : 0,
        L4: this.apex.permissions.check("L4", "tune") ? 1 : 0,
      },
      budget: counts,
      sandboxRoots: cfg.sandboxRoots,
      // AHE 编辑契约账本（自评 vs 机器裁决校准）
      editContract: {
        total: contractStats.total,
        nPredicted: contractStats.nPredicted,
        confirmed: contractStats.confirmed,
        overclaimed: contractStats.overclaimed,
        underclaimed: contractStats.underclaimed,
        claimedAdopt: contractStats.claimedAdopt,
        claimedAccepted: contractStats.claimedAccepted,
        agreementRate: contractStats.agreementRate,
        overclaimRate: contractStats.overclaimRate,
        llmAdoptPrecision: contractStats.llmAdoptPrecision,
        meanConfidence: contractStats.meanConfidence,
        actualAdoptRate: contractStats.actualAdoptRate,
        brierMean: contractStats.brierMean,
        nBrier: contractStats.nBrier,
        calibrationGap: contractStats.calibrationGap,
      },
      // 自适应门控治理器快照
      governor: {
        params: governance.params,
        zeroAdoptStreak: governance.zeroAdoptStreak,
        guidance: governance.guidance,
        enabled: governance.enabled,
        lastAdjustments: governance.lastAdjustments.map((a) => ({
          why: a.why,
          direction: a.direction,
          changed: a.changed,
        })),
      },
      // champion 合入门基准
      champion: champion
        ? {
            entryId: champion.id,
            file: champion.file,
            benchmarkScore: champion.benchmarkScore ?? 0,
            benchmarkTotal: champion.benchmarkTotal ?? 0,
            timestamp: champion.timestamp,
          }
        : null,
      anchors,
      failures: {
        total: failureSummary.total,
        blockedSignatures: failureLedger.blockedSignatures().length,
        blockedTargets: failureLedger.blockedTargets().length,
      },
      taskQueue: tasks,
      foundry,
    };
  }

  /** L3 架构搜索：一轮变异 → 验证 → 评估 → 存档。 */
  architectureCycle() {
    const search = new ArchitectureSearchLoop();
    const candidate = search.runCycle();
    const fitness = new ArchitectureFitnessChecker().check(candidate);
    return { candidate, fitness };
  }

  /** 意图契约护栏：危险动作需确认。 */
  auditIntent(action: string, target: string) {
    return this.intent.evaluate(action, target);
  }

  /** 上下文压缩防护。 */
  checkCompaction(before: string, after: string) {
    return this.compaction.check(before, after);
  }

  /** 路由决策（规则 / 轻 / 重 / 本地）。 */
  route(task: string) {
    return this.router.decide(task);
  }

  /** 调用本地模型一次（供 CLI / RPC 复用）。 */
  chat(prompt: string, options: ChatOptions = {}) {
    return chatText(prompt, options);
  }
}

let engine: RsiEngine | undefined;

/** 全局单例（与 YANZHITI07 get_engine() 对齐）。 */
export function getEngine(): RsiEngine {
  // 前端触发的命令跑在主进程里，配置文件可能在进程启动后才写入；
  // 每次取引擎时重载一次，让后台循环拿到最新的模型加载/卸载命令。
  reloadRsiConfig();
  if (!engine) engine = new RsiEngine();
  return engine;
}
