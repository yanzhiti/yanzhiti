/**
 * L1 RSI 状态机：OBSERVE → REFLECT → PROPOSE → VALIDATE → ADOPT → SLEEP。
 * 每轮都把 L2（元学习/世界模型/冷却/反馈）与 APEX（预算/谱系/权限）接进闭环。
 */
import { Archive } from "./archive";
import { rsiConfig } from "./config";
import { EditContractLedger } from "./edit-contract";
import { FailureLedger } from "./failure-ledger";
import { foundryEnabled, foundryEvery, runOnce as runFeatureFoundry } from "./feature-foundry";
import { Executor } from "./executor";
import { FeedbackLoop } from "./feedback";
import { currentGovernor, innovationSlotOpen } from "./gate-governor";
import { rsiLog } from "./log";
import { CostTracker } from "./cost-tracker";
import { discoverEndpoint, type ChatOptions } from "./local-llm";
import { MetaLearningLoop } from "./meta-learning";
import { Observation } from "./observation";
import { propose } from "./proposer";
import { explore as exploreWeaknesses } from "./questioner";
import { SaturationDetector } from "./saturation";
import { SelfKnowledge } from "./self-knowledge";
import { RealTaskQueue } from "./real-task-queue";
import { WeaknessCooldown } from "./weakness-cooldown";
import { WorldModel } from "./world-model";
import { runCommand, uid } from "./util";
import type { RealTask } from "./real-task-queue";
import type { CycleResult, EvolutionResult, ModelEndpoint, Proposal, RsiPhase, Weakness } from "./types";

export interface LoopDeps {
  observation?: Observation;
  archive?: Archive;
  executor?: Executor;
  feedback?: FeedbackLoop;
  cooldown?: WeaknessCooldown;
  meta?: MetaLearningLoop;
  world?: WorldModel;
  cost?: CostTracker;
  saturation?: SaturationDetector;
  knowledge?: SelfKnowledge;
  contracts?: EditContractLedger;
  failures?: FailureLedger;
  tasks?: RealTaskQueue;
}

export class RsiLoop {
  private phaseValue: RsiPhase = "idle";
  private running = false;
  private halted = false;
  private round = 0;
  private totalCycles = 0;
  private timer: ReturnType<typeof setInterval> | undefined;
  private endpoint: ModelEndpoint | undefined;

  private readonly observation: Observation;
  private readonly archive: Archive;
  private readonly executor: Executor;
  private readonly feedback: FeedbackLoop;
  private readonly cooldown: WeaknessCooldown;
  private readonly meta: MetaLearningLoop;
  private readonly world: WorldModel;
  private readonly cost: CostTracker;
  private readonly saturation: SaturationDetector;
  private readonly knowledge: SelfKnowledge;
  private readonly contracts: EditContractLedger;
  private readonly failures: FailureLedger;
  private readonly tasks: RealTaskQueue;

  constructor(deps: LoopDeps = {}) {
    this.observation = deps.observation ?? new Observation();
    this.archive = deps.archive ?? new Archive();
    this.executor = deps.executor ?? new Executor({ archive: this.archive });
    this.feedback = deps.feedback ?? new FeedbackLoop();
    this.cooldown = deps.cooldown ?? new WeaknessCooldown();
    this.meta = deps.meta ?? new MetaLearningLoop();
    this.world = deps.world ?? new WorldModel();
    this.cost = deps.cost ?? new CostTracker();
    this.saturation = deps.saturation ?? new SaturationDetector();
    this.knowledge = deps.knowledge ?? new SelfKnowledge();
    this.contracts = deps.contracts ?? new EditContractLedger();
    this.failures = deps.failures ?? new FailureLedger();
    this.tasks = deps.tasks ?? new RealTaskQueue();
  }

  get phase(): RsiPhase {
    return this.phaseValue;
  }

  get currentRound(): number {
    return this.round;
  }

  setEndpoint(endpoint: ModelEndpoint | undefined): void {
    this.endpoint = endpoint;
  }

  private setPhase(next: RsiPhase): void {
    this.phaseValue = next;
    rsiLog("debug", "phase", `RSI 阶段 → ${next}`, { round: this.round });
  }

  /** 跑一轮完整循环；任何异常都转成 CycleResult，不抛出。 */
  async runCycle(): Promise<CycleResult> {
    if (this.halted) {
      return this.emptyResult(false, "RSI 已暂停（halt）");
    }
    const started = Date.now();
    const cfg = rsiConfig();
    this.round += 1;
    const round = this.round;

    try {
      // 每轮准备：例如重新加载本地模型（上一轮验证前可能被卸载）
      if (cfg.cyclePrepareCommand.length > 0) {
        const prep = await runCommand(cfg.cyclePrepareCommand, cfg.repoRoot, 120_000);
        rsiLog("info", "cycle-prepare", `轮前准备命令 exit ${prep.code}`, {
          command: cfg.cyclePrepareCommand.join(" "),
          output: prep.output.slice(0, 300),
        });
      }

      // OBSERVE
      this.setPhase("observing");
      // 被动弱点（源码启发式）+ 主动探针（依赖缺口 / 存量验证失败）
      let observations = [...this.observation.scan(), ...exploreWeaknesses()];
      // 真实任务队列（人工确认过的真实任务源）：回收僵尸租约 → 取最高优先级一条作为弱点
      let activeTask: RealTask | undefined;
      try {
        this.tasks.reclaimStaleInProgress();
        activeTask = this.tasks.nextPending();
        if (activeTask && activeTask.targetFiles[0]) {
          observations = [
            {
              id: `task-${activeTask.taskId}`,
              source: "real-task",
              target: activeTask.targetFiles[0],
              description: activeTask.title,
              severity: "high",
              evidence: activeTask.evidence ?? `task ${activeTask.taskId}`,
              createdAt: activeTask.createdAt,
            },
            ...observations,
          ];
          this.tasks.markInProgress(activeTask.taskId);
        }
      } catch {
        // no_raise：任务队列故障不影响循环
      }
      if (observations.length === 0) {
        return this.finish({
          ok: true,
          round,
          observations: [],
          proposals: [],
          adopted: [],
          candidates: [],
          rejected: [],
          reason: "未发现可改进的弱点",
          elapsedMs: Date.now() - started,
          metrics: this.metrics(),
        });
      }

      // REFLECT（L2：冷却 / 世界模型预筛 / 元学习策略）
      this.setPhase("reflecting");
      // 创新探索槽：每 8 轮 + 连续零采纳 ≥4 时，放行 1 个冷却中的弱点换招重试
      // （仍须过全部 12 门 + 真 fitness，只是给「换招重试」留一扇窗）
      const cooled = observations.filter((w) => this.cooldown.isCooling(`${w.source}:${w.target}`));
      let active = observations.filter((w) => !this.cooldown.isCooling(`${w.source}:${w.target}`));
      const slotOpen = innovationSlotOpen(round, currentGovernor().snapshot().zeroAdoptStreak);
      if (slotOpen && cooled.length > 0 && cooled[0]) {
        active = [cooled[0], ...active];
        rsiLog("info", "innovation-slot", `创新探索槽开启：放行 1 个冷却弱点 ${cooled[0].target}`, { round });
      }
      observations = active;
      const strategy = this.meta.recommend(observations.map((w) => w.description).join("; "));
      observations = observations.filter((w) => {
        const sim = this.world.simulate({ action: "modify_source_diff", target: w.target, reason: w.description });
        return sim.plausible;
      });
      if (observations.length === 0) {
        return this.finish({
          ok: true,
          round,
          observations: [],
          proposals: [],
          adopted: [],
          candidates: [],
          rejected: [],
          reason: `所有弱点被冷却/世界模型过滤，策略建议=${strategy.strategy}`,
          elapsedMs: Date.now() - started,
          metrics: this.metrics(),
        });
      }

      // PROPOSE
      this.setPhase("proposing");
      const endpoint = await this.ensureEndpoint();
      if (!endpoint.ok) {
        return this.finish({
          ok: false,
          round,
          observations,
          proposals: [],
          adopted: [],
          candidates: [],
          rejected: [],
          reason: endpoint.reason,
          elapsedMs: Date.now() - started,
          metrics: this.metrics(),
        });
      }
      const proposalsResult = await propose(this.rotateTargets(observations), {
        observation: this.observation,
        endpoint: endpoint.data,
        round,
        ineffective: this.archive.ineffectivePairs(),
        experiences: this.archive.experiences(),
        preserveNotes: this.archive
          .accepted()
          .slice(-8)
          .map((e) => `${e.file}: ${e.reason}`),
        recentFailures: this.archive
          .recent(12)
          .filter((e) => !e.adopted)
          .map((e) => {
            const failed = e.gates.filter((g) => !g.ok).map((g) => `${g.name}: ${g.reason}`);
            return `${e.file}: ${failed.join("; ") || e.reason}`;
          }),
        failureMemory: this.failures.formatForPrompt(),
        maxProposals: 3,
      } as ChatOptions & { observation: Observation });
      if (!proposalsResult.ok) {
        return this.finish({
          ok: false,
          round,
          observations,
          proposals: [],
          adopted: [],
          candidates: [],
          rejected: [],
          reason: proposalsResult.reason,
          elapsedMs: Date.now() - started,
          metrics: this.metrics(),
        });
      }
      const proposals = proposalsResult.data;
      if (proposals.length === 0) {
        return this.finish({
          ok: true,
          round,
          observations,
          proposals: [],
          adopted: [],
          candidates: [],
          rejected: [],
          reason: "模型未产出可靠提案（安全空转）",
          elapsedMs: Date.now() - started,
          metrics: this.metrics(),
        });
      }

      // VALIDATE + ADOPT（每提案独立走 12 门 + 回滚）
      this.setPhase("validating");
      const adopted: EvolutionResult[] = [];
      const candidates: EvolutionResult[] = [];
      const rejected: EvolutionResult[] = [];
      for (const proposal of proposals) {
        const result = await this.executor.apply(proposal, round, endpoint.data);
        if (result.ok) {
          // 诚实性：autoLand=0 只产补丁，不能算「采纳」。分流到 candidates。
          if (result.candidateOnly) {
            candidates.push(result);
            this.feedback.record({
              id: uid("f-"),
              kind: "candidate",
              target: result.file ?? proposal.target,
              detail: result.reason,
              timestamp: new Date().toISOString(),
            });
          } else {
            adopted.push(result);
            this.feedback.record({
              id: uid("f-"),
              kind: "adoption",
              target: result.file ?? proposal.target,
              detail: result.reason,
              timestamp: new Date().toISOString(),
            });
          }
        } else {
          rejected.push(result);
          this.cooldown.cooldown(`${proposal.action}:${proposal.target}`);
          this.feedback.record({
            id: uid("f-"),
            kind: "rejection",
            target: proposal.target,
            detail: result.reason,
            timestamp: new Date().toISOString(),
          });
          // 失败账本 + 失败签名（intent|target|gate）：同一路被拒 N 次 → blocked 注入 prompt
          try {
            this.failures.record({
              target: result.file ?? proposal.target,
              action: proposal.action,
              reason: result.reason,
              round,
              gate: result.ruleId,
              intent: proposal.reason.slice(0, 120),
            });
          } catch {
            // no_raise
          }
        }
        // AHE 编辑契约结算：模型自评（shouldAdopt/confidence）vs 机器裁决（machineShouldAdopt）
        // 仅观测层记账，不参与任何采纳裁决；autoLand=0 的纯候选不计。
        if (!result.candidateOnly) {
          this.contracts.record({
            entryId: proposal.id,
            round,
            timestamp: new Date().toISOString(),
            target: result.file ?? proposal.target,
            llmShouldAdopt: proposal.shouldAdopt,
            machineShouldAdopt: result.machineShouldAdopt ?? result.ok,
            confidence: proposal.confidence,
          });
        }
        this.cost.record(Math.max(1, result.score * 1000), result.ok);
      }

      // 自适应门控治理器：拒因统计（语义门转引导，预算门进自适应）/ 采纳回紧
      try {
        const governor = currentGovernor();
        for (const r of rejected) {
          governor.observeRejection(r.ruleId ?? "GATE", r.reason);
        }
        governor.observeAdoption(adopted.length > 0);
        governor.recompute();
      } catch {
        // no_raise：治理器异常不影响循环结果
      }

      this.setPhase("adopting");
      // 真实任务闭环：本轮采纳命中了任务目标文件 → 标记 resolved
      if (activeTask && adopted.some((a) => a.file && activeTask.targetFiles.includes(a.file))) {
        try {
          this.tasks.markResolved(activeTask.taskId, { resolution: `adopted_round_${round}` });
        } catch {
          // no_raise
        }
      }
      // 能力工坊（Feature Foundry）：每 N 轮尝试自造一项新能力（契约+静态+验收+差分门，失败回滚）
      if (foundryEnabled() && round % foundryEvery() === 0) {
        try {
          const foundry = await runFeatureFoundry({ round });
          rsiLog(foundry.ok ? "info" : "warn", "feature-foundry",
            `能力工坊: ${foundry.status}${foundry.name ? ` ${foundry.name}` : ""} — ${foundry.reason}`,
            { round, attempts: foundry.attempts });
        } catch {
          // no_raise：工坊异常不影响循环结果
        }
      }
      const archiveRows = this.archive.all().filter((e) => e.round === round);
      this.knowledge.observe(
        archiveRows.map((e) => ({ adopted: e.adopted, score: e.score, file: e.file })),
      );
      const speed = adopted.length / Math.max(1, proposals.length);
      this.saturation.record(speed);
      for (const proposal of proposals) {
        this.meta.recordStep({
          action: proposal.action,
          adopted: adopted.some((a) => a.file === proposal.target),
          score: adopted.find((a) => a.file === proposal.target)?.score ?? 0,
        });
      }
      if ((adopted.length > 0 || candidates.length > 0) && round % cfg.loop.humanReviewEvery === 0) {
        rsiLog("warn", "review", `已到人工复核周期（第 ${round} 轮）`, {
          adopted: adopted.length,
          candidates: candidates.length,
        });
      }

      const produced = adopted.length + candidates.length;
      const reason =
        produced > 0
          ? candidates.length > 0 && adopted.length === 0
            ? `候选补丁 ${candidates.length}/${proposals.length}（未落地）`
            : `采纳 ${adopted.length}/${proposals.length}${candidates.length > 0 ? ` + 候选 ${candidates.length}` : ""}`
          : "全部提案被验证门拒绝（已回滚）";
      return this.finish({
        ok: produced > 0,
        round,
        observations,
        proposals,
        adopted,
        candidates,
        rejected,
        reason,
        elapsedMs: Date.now() - started,
        metrics: this.metrics(),
      });
    } catch (error) {
      rsiLog("error", "cycle", `RSI 循环异常: ${String(error)}`, { round });
      return this.finish({
        ok: false,
        round,
        observations: [],
        proposals: [],
        adopted: [],
        candidates: [],
        rejected: [],
        reason: `异常: ${String(error)}`,
        elapsedMs: Date.now() - started,
        metrics: this.metrics(),
      });
    }
  }

  private async ensureEndpoint(): Promise<{ ok: true; data: ModelEndpoint } | { ok: false; reason: string }> {
    if (this.endpoint) return { ok: true, data: this.endpoint };
    const found = await discoverEndpoint();
    if (found.ok) this.endpoint = found.data;
    return found;
  }

  private finish(result: Omit<CycleResult, "phase">): CycleResult {
    this.totalCycles += 1;
    this.setPhase(this.running ? "sleeping" : "idle");
    rsiLog(result.ok ? "info" : "warn", "cycle", result.reason, {
      round: result.round,
      adopted: result.adopted.length,
      candidates: result.candidates.length,
      rejected: result.rejected.length,
    });
    return { ...result, phase: this.phaseValue };
  }

  private emptyResult(ok: boolean, reason: string): CycleResult {
    return {
      ok,
      round: this.round,
      phase: this.phaseValue,
      observations: [],
      proposals: [],
      adopted: [],
      candidates: [],
      rejected: [],
      reason,
      elapsedMs: 0,
      metrics: this.metrics(),
    };
  }

  private metrics(): Record<string, number> {
    return {
      ...this.cost.summary(),
      ...this.cooldown.summary(),
      ...this.saturation.summary(),
      ...this.knowledge.profile(),
      totalCycles: this.totalCycles,
    };
  }

  private inFlight = false;

  /**
   * 目标轮换：观测器总是把同一批高复杂度文件排在前面，模型会反复死磕它们。
   * 按轮次把弱点列表轮转一位，让不同目标轮流成为首选。
   */
  private rotateTargets(items: Weakness[]): Weakness[] {
    if (items.length <= 1) return items;
    const offset = this.round % items.length;
    return [...items.slice(offset), ...items.slice(0, offset)];
  }

  /** 后台循环（间隔由参数或配置决定），严格串行：上一轮结束才排下一轮。 */
  start(intervalMs?: number): void {
    if (this.running) return;
    this.running = true;
    this.halted = false;
    const interval = Math.max(1000, intervalMs ?? rsiConfig().loop.sleepMs);
    const tick = async (): Promise<void> => {
      if (!this.running || this.halted || this.inFlight) return;
      this.inFlight = true;
      try {
        await this.runCycle();
      } catch {
        // no_raise
      } finally {
        this.inFlight = false;
      }
      if (this.running && !this.halted) {
        this.timer = setTimeout(() => void tick(), interval);
      }
    };
    void tick(); // 立刻跑一轮，之后串行排下一轮
    rsiLog("info", "start", `RSI 后台循环启动（串行），间隔 ${interval}ms`);
  }

  stop(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = undefined;
    this.running = false;
    this.setPhase("idle");
    rsiLog("info", "stop", "RSI 后台循环已停止");
  }

  halt(): void {
    this.halted = true;
    this.stop();
    this.setPhase("halted");
  }

  resume(): void {
    this.halted = false;
    this.setPhase("idle");
  }

  status(): {
    running: boolean;
    phase: RsiPhase;
    round: number;
    cycles: number;
    endpoint?: ModelEndpoint;
    archive: Record<string, number>;
  } {
    return {
      running: this.running,
      phase: this.phaseValue,
      round: this.round,
      cycles: this.totalCycles,
      endpoint: this.endpoint,
      archive: this.archive.summary(),
    };
  }
}

/** 保留类型引用，避免 tree-shaking 时的隐式依赖。 */
export type { Weakness, Proposal };
