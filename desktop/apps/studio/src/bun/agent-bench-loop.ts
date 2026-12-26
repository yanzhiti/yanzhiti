/**
 * 模块 E：基准评测闭环（Bench-Loop，对齐 AutoAgent eval-driven optimization）。
 *
 * 做什么：自进化产生实际变更（adopted > 0）后，跑轻量基准评测，
 * 与上次基线对比，客观判断进化是变好还是变差。
 *
 * 评测套件（抽样，总 ≤ 110 题）：
 * · gsm8k（30 题）—— 推理能力（纯文本，最快）
 * · ifeval（30 题）—— 指令遵循
 * · humaneval（20 题）—— 代码能力（需 python3，缺环境自动跳过）
 *
 * 判定规则：
 * · 总分变化 ≥ +2% → improvement（进化有效）
 * · 总分变化 ≤ -2% → degradation（进化退化）→ 连续 2 次 → 自动暂停进化
 * · 中间 → stable（无显著变化）
 *
 * 安全规矩：
 * 1. 只用本地模型（云端跑评测太贵）
 * 2. AGENT_EVOLVE_BENCH_ENABLED 默认关闭
 * 3. 单轮异常隔离（no_raise）—— 评测失败返回 null，不阻断进化流程
 * 4. 成本控制：总 ≤ 110 题 / 次
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { getDataDir } from "./paths";
import { getSetting, updateSettings } from "./db/settings";
import { logEvent } from "./app-log";
import { computeFailureDiff, judgeVerdict } from "./bench-verdict";
import { computeOutcomeConsistency } from "./bench-consistency";
import { completeWithLocalModel, localModelReady } from "./agent-evolve-llm";
import {
  type EvalRunOutcome,
  type EvalSuiteId,
  ensureEvalData,
  evalDataReady,
  loadEvalSuite,
  runEvalQuestions,
} from "./eval";
import { getBenchDegradationParams } from "./bench-degradation-params-detector";

/** 各套件抽样题数（总 ≤ 110，控制在 10 分钟内）。 */
const SUITE_SAMPLES: Array<{ suite: EvalSuiteId; sample: number }> = [
  { suite: "gsm8k", sample: 30 },
  { suite: "ifeval", sample: 30 },
  { suite: "humaneval", sample: 20 },
];

// ---------------------------------------------------------------------------
// 优化集 / 评估集分离（Phase 2.5）
// ---------------------------------------------------------------------------

/** 评估集分桶数（按 id 哈希取模）。 */
const EVAL_SET_BUCKETS = 10;
/** 落在 [0, 该阈值) 桶的题目留作评估集（约 30%）。 */
const EVAL_SET_BUCKET_THRESHOLD = 3;

/**
 * 判断一道题是否属于评估集（约 30%）。
 *
 * 只依赖 id 的确定性哈希：同一题永远分到同一侧，避免"用训练题评估自己"。
 */
export function isEvalSetItem(id: string): boolean {
  let hash = 5381;
  for (let i = 0; i < id.length; i++) {
    hash = ((hash << 5) + hash) ^ id.charCodeAt(i);
  }
  return (hash >>> 0) % EVAL_SET_BUCKETS < EVAL_SET_BUCKET_THRESHOLD;
}

/**
 * 把题目按 id 哈希分成评估集（约 30%）与优化集（其余）。
 */
export function splitEvalOptimizationSet<T extends { id: string }>(
  items: T[],
): { evalSet: T[]; optimizationSet: T[] } {
  const evalSet: T[] = [];
  const optimizationSet: T[] = [];
  for (const item of items) {
    if (isEvalSetItem(item.id)) {
      evalSet.push(item);
    } else {
      optimizationSet.push(item);
    }
  }
  return { evalSet, optimizationSet };
}

/** 评测并发数（本地模型，低并发避免 OOM）。 */
const CONCURRENCY = 2;

/** 单次评测结果。 */
export type BenchSuiteResult = {
  suite: EvalSuiteId;
  accuracy: number;
  correctCount: number;
  totalQuestions: number;
  skipped: boolean;
  /** 判分口径：daily = 日常评分（优化集），heldout = ACCEPT 后评估集复核（铁律 2）。 */
  phase?: "daily" | "heldout";
};

/** 真裁判差分摘要（审计用）。 */
export type BenchFailureDiffSummary = {
  newFailures: number;
  fixed: number;
  stillFailing: number;
  isComparable: boolean;
};

/** 基准评测闭环结果。 */
export type BenchLoopResult = {
  round: number;
  overallScore: number;
  suites: BenchSuiteResult[];
  trend: "improvement" | "stable" | "degradation" | "baseline";
  scoreDelta: number;
  consecutiveDegradations: number;
  autoPaused: boolean;
  /** 真裁判判定（bench-verdict.ts 三铁律）。undefined = 首轮基线或历史无可比题目明细。 */
  verdict?: "ACCEPT" | "REJECT" | "NEUTRAL";
  verdictReason?: string;
  failureDiff?: BenchFailureDiffSummary;
};

/** 历史记录条目。 */
type BenchHistoryEntry = {
  round: number;
  overallScore: number;
  suites: BenchSuiteResult[];
  timestamp: number;
  /** 日常评分（优化集）单题成败 —— 下一轮失败集合差分的 before。
   *  id 已带套件前缀（`gsm8k:7`），跨套件全局唯一，可直接 flat 差分。 */
  optOutcomes?: QuestionOutcomeRow[];
  /** 评估集复核单题成败 —— 只在 ACCEPT 后复核时产生，供后续轮 held-out 复核差分。 */
  evalOutcomes?: QuestionOutcomeRow[];
};

/** 历史记录里的单题成败行。 */
type QuestionOutcomeRow = { id: string; ok: boolean };

/** 历史记录文件路径。 */
function historyPath(): string {
  return join(getDataDir(), "bench-history.json");
}

/** 读取历史记录。 */
function readHistory(): BenchHistoryEntry[] {
  try {
    const p = historyPath();
    if (!existsSync(p)) return [];
    const raw = JSON.parse(readFileSync(p, "utf-8"));
    return Array.isArray(raw) ? raw : [];
  } catch {
    return [];
  }
}

/** 追加历史记录。 */
function appendHistory(entry: BenchHistoryEntry): void {
  try {
    const history = readHistory();
    history.push(entry);
    // 只保留最近 50 条
    const trimmed = history.slice(-50);
    const dir = getDataDir();
    mkdirSync(dir, { recursive: true });
    writeFileSync(historyPath(), JSON.stringify(trimmed, null, 2));
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.bench.history_write_error",
      message: `基准历史写入失败：${e instanceof Error ? e.message : String(e)}`,
    });
  }
}

/**
 * 跑一轮基准评测闭环。
 *
 * 调用方：agent-evolve.ts finish() → adopted > 0 时触发。
 * 模型不可用 / 开关关闭 / 数据未就绪时返回 null（不阻断进化流程）。
 */
export async function runBenchLoop(round: number): Promise<BenchLoopResult | null> {
  try {
    // 开关检查
    if (getSetting("AGENT_EVOLVE_BENCH_ENABLED") !== "1") return null;

    // 本地模型检查
    if (!(await localModelReady())) {
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.bench.skipped",
        message: "基准评测跳过：本地模型未运行",
      });
      return null;
    }

    const askLocal = async (prompt: string, maxTokens: number) => {
      const completion = await completeWithLocalModel(prompt, { maxTokens });
      return completion.ok ? completion.text : null;
    };
    const suiteResults: BenchSuiteResult[] = [];
    const cancel = new AbortController().signal;
    /** 每套件的评估集（铁律 2：日常评分不跑，ACCEPT 后才复核）。 */
    const heldoutBySuite = new Map<
      EvalSuiteId,
      {
        items: ReturnType<typeof loadEvalSuite>["items"];
        fewShot: ReturnType<typeof loadEvalSuite>["fewShot"];
        datasetTotal: number;
      }
    >();
    /** 优化集单题成败 —— 下一轮失败集合差分的 before。 */
    const optOutcomes: QuestionOutcomeRow[] = [];

    for (const { suite, sample } of SUITE_SAMPLES) {
      // humaneval 需要 python3，提前检查数据就绪即可跳过
      if (!evalDataReady(suite)) {
        // 尝试下载题库（静默失败则跳过该套件）
        try {
          await ensureEvalData(suite, () => {}, undefined);
        } catch {
          suiteResults.push({
            suite,
            accuracy: 0,
            correctCount: 0,
            totalQuestions: 0,
            skipped: true,
            phase: "daily",
          });
          continue;
        }
      }

      if (!evalDataReady(suite)) {
        suiteResults.push({
          suite,
          accuracy: 0,
          correctCount: 0,
          totalQuestions: 0,
          skipped: true,
          phase: "daily",
        });
        continue;
      }

      try {
        const { items, fewShot, datasetTotal } = loadEvalSuite(suite, sample);
        if (items.length === 0) {
          suiteResults.push({
            suite,
            accuracy: 0,
            correctCount: 0,
            totalQuestions: 0,
            skipped: true,
            phase: "daily",
          });
          continue;
        }

        // 铁律 2：确定性分桶把题库切成优化集（日常评分）与评估集（held-out 复核）。
        // 进化系统日常看不到自己的"考题"，讨好评测无利可图。
        // EvalItem 自身无 id，这里按套件内稳定下标打 id（与 eval.ts 的
        // questionOutcomes id 口径一致），分桶哈希跨轮确定 → 差分可比。
        const tagged = items.map((it, i) => ({ ...it, id: `${suite}:${i}` }));
        const { optimizationSet, evalSet } = splitEvalOptimizationSet(tagged);
        if (evalSet.length > 0) {
          heldoutBySuite.set(suite, { items: evalSet, fewShot, datasetTotal });
        }

        const outcome: EvalRunOutcome = await runEvalQuestions({
          ask: askLocal,
          suite,
          items: optimizationSet,
          fewShot,
          datasetTotal,
          concurrency: CONCURRENCY,
          cancel,
          onProgress: () => {}, // 后台静默运行，不向前端推送进度
        });

        if (outcome.questionOutcomes) {
          optOutcomes.push(...outcome.questionOutcomes);
        }

        suiteResults.push({
          suite,
          accuracy: outcome.accuracy,
          correctCount: outcome.correctCount,
          totalQuestions: outcome.totalQuestions,
          skipped: false,
          phase: "daily",
        });
      } catch (e) {
        logEvent({
          level: "warn",
          source: "agent",
          event: "agent.bench.suite_error",
          message: `基准套件 ${suite} 执行异常：${e instanceof Error ? e.message : String(e)}`,
        });
        suiteResults.push({
          suite,
          accuracy: 0,
          correctCount: 0,
          totalQuestions: 0,
          skipped: true,
          phase: "daily",
        });
      }
    }

    // 计算总分（跳过的套件不计入）
    const activeSuites = suiteResults.filter((s) => !s.skipped);
    if (activeSuites.length === 0) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.bench.no_active_suites",
        message: "基准评测无可用套件（题库未就绪或执行全部失败）",
      });
      return null;
    }

    const overallScore = Number(
      (activeSuites.reduce((sum, s) => sum + s.accuracy, 0) / activeSuites.length).toFixed(1),
    );

    // 与上次对比
    const history = readHistory();
    const lastEntry = history[history.length - 1];

    let trend: BenchLoopResult["trend"] = "baseline";
    let scoreDelta = 0;
    let consecutiveDegradations = 0;
    let autoPaused = false;

    // ── 真裁判（bench-verdict.ts 三铁律）：失败集合差分 ──
    // before 取上轮优化集明细；抽样固定种子保证同下标 = 同题，差分可比。
    let verdict: BenchLoopResult["verdict"];
    let verdictReason: string | undefined;
    let failureDiff: BenchFailureDiffSummary | undefined;
    let benchParams: ReturnType<typeof getBenchDegradationParams> | undefined;

    if (lastEntry) {
      const scoreRange =
        history.length > 0
          ? Math.max(...history.map((h) => h.overallScore)) -
            Math.min(...history.map((h) => h.overallScore))
          : 0;
      benchParams = getBenchDegradationParams(scoreRange);
      scoreDelta = Number((overallScore - lastEntry.overallScore).toFixed(1));

      if (lastEntry.optOutcomes?.length && optOutcomes.length > 0) {
        const diff = computeFailureDiff(lastEntry.optOutcomes, optOutcomes);
        failureDiff = {
          newFailures: diff.newFailures.length,
          fixed: diff.fixed.length,
          stillFailing: diff.stillFailing.length,
          isComparable: diff.isComparable,
        };
        const judged = judgeVerdict({
          diff,
          scoreDelta,
          improvementThreshold: benchParams.degradationThreshold,
        });
        verdict = judged.verdict;
        verdictReason = judged.reason;
        if (judged.verdict === "REJECT") {
          // no_raise 之外的显性否决必须可诊断（logEvent 铁律）
          logEvent({
            level: "warn",
            source: "agent",
            event: "agent.bench.rejected",
            message: `基准裁判否决本轮进化收益：${judged.reason}`,
            detail: { round, failureDiff },
          });
        }
      }

      if (scoreDelta >= benchParams.degradationThreshold) {
        trend = "improvement";
      } else if (scoreDelta <= -benchParams.degradationThreshold) {
        trend = "degradation";
      } else {
        trend = "stable";
      }

      // 连续退化检测
      if (trend === "degradation") {
        const prevDegradations = countTrailingDegradations(
          history,
          benchParams.degradationThreshold,
        );
        consecutiveDegradations = prevDegradations + 1;
        if (consecutiveDegradations >= benchParams.maxConsecutiveDegradations) {
          // 自动暂停进化（安全规矩 #7：客观退化自动暂停）
          autoPaused = true;
          updateSettings({ AGENT_EVOLVE_MODE: "off" });
          logEvent({
            level: "warn",
            source: "agent",
            event: "agent.bench.auto_paused",
            message: `基准连续 ${consecutiveDegradations} 次退化（${scoreDelta}%），已自动暂停进化`,
            detail: { round, overallScore, scoreDelta, consecutiveDegradations },
          });
        }
      }
    }

    // ── 铁律 2：ACCEPT 后评估集复核 ──
    // 评估集日常不跑（进化系统不可见），复核差分的 before 取最近一次评估集存档。
    // 复核发现新失败题 → 推翻 ACCEPT 判 REJECT，拦住"优化集上的假象改进"。
    let evalOutcomes: QuestionOutcomeRow[] | undefined;
    if (verdict === "ACCEPT" && heldoutBySuite.size > 0) {
      const lastEvalArchive = [...history]
        .reverse()
        .find((h) => h.evalOutcomes && h.evalOutcomes.length > 0);
      evalOutcomes = [];
      for (const [suite, ho] of heldoutBySuite) {
        try {
          const hoOutcome: EvalRunOutcome = await runEvalQuestions({
            ask: askLocal,
            suite,
            items: ho.items,
            fewShot: ho.fewShot,
            datasetTotal: ho.datasetTotal,
            concurrency: CONCURRENCY,
            cancel,
            onProgress: () => {},
          });
          if (hoOutcome.questionOutcomes) {
            evalOutcomes.push(...hoOutcome.questionOutcomes);
          }
          suiteResults.push({
            suite,
            accuracy: hoOutcome.accuracy,
            correctCount: hoOutcome.correctCount,
            totalQuestions: hoOutcome.totalQuestions,
            skipped: false,
            phase: "heldout",
          });
        } catch (e) {
          logEvent({
            level: "warn",
            source: "agent",
            event: "agent.bench.heldout_error",
            message: `评估集复核 ${suite} 执行异常（不影响已通过的日常判定）：${e instanceof Error ? e.message : String(e)}`,
          });
        }
      }

      if (
        lastEvalArchive?.evalOutcomes &&
        lastEvalArchive.evalOutcomes.length > 0 &&
        evalOutcomes.length > 0
      ) {
        const hoDiff = computeFailureDiff(lastEvalArchive.evalOutcomes, evalOutcomes);
        if (hoDiff.isComparable && hoDiff.newFailures.length > 0) {
          verdict = "REJECT";
          verdictReason = `held-out 复核否决：评估集出现 ${hoDiff.newFailures.length} 道新失败题（上次评估存档 round=${lastEvalArchive.round}）`;
          logEvent({
            level: "warn",
            source: "agent",
            event: "agent.bench.heldout_rejected",
            message: `基准裁判 held-out 复核否决：${verdictReason}`,
            detail: { round, newFailures: hoDiff.newFailures.slice(0, 10) },
          });
        }
      }
    }

    // 记录历史（含单题成败明细，供下一轮失败集合差分作 before）
    appendHistory({
      round,
      overallScore,
      suites: suiteResults,
      timestamp: Date.now(),
      optOutcomes: optOutcomes.length > 0 ? optOutcomes : undefined,
      evalOutcomes: evalOutcomes && evalOutcomes.length > 0 ? evalOutcomes : undefined,
    });

    logEvent({
      level: trend === "degradation" ? "warn" : "info",
      source: "agent",
      event: "agent.bench.completed",
      message: `基准评测完成：总分 ${overallScore}%（${trend}，Δ${scoreDelta >= 0 ? "+" : ""}${scoreDelta}%）`,
      detail: { round, overallScore, scoreDelta, trend, suites: suiteResults },
    });

    return {
      round,
      overallScore,
      suites: suiteResults,
      trend,
      scoreDelta,
      consecutiveDegradations,
      autoPaused,
      verdict,
      verdictReason,
      failureDiff,
    };
  } catch (e) {
    // 整体异常不阻断进化流程（no_raise）
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.bench.error",
      message: `基准评测异常：${e instanceof Error ? e.message : String(e)}`,
    });
    return null;
  }
}

/** 统计历史记录末尾连续退化的次数。 */
function countTrailingDegradations(history: BenchHistoryEntry[], threshold: number): number {
  let count = 0;
  for (let i = history.length - 1; i >= 0; i--) {
    const entry = history[i]!;
    const prev = history[i - 1];
    if (!prev) break;
    const delta = entry.overallScore - prev.overallScore;
    if (delta <= -threshold) {
      count += 1;
    } else {
      break;
    }
  }
  return count;
}

/** 基准评测统计（仪表盘用）。 */
export function benchStats(): {
  lastScore: number | null;
  history: Array<{ round: number; overallScore: number; timestamp: number }>;
  /**
   * 单题跨轮一致性（纯观测，KI「重复运行一致性」对应物）。
   * 只汇总历史里带 optOutcomes 的轮次；不改任何判定逻辑。可选字段，缺省不影响既有消费方。
   */
  consistency?: {
    measured: number;
    stable: number;
    flaky: number;
    flakyRate: number | null;
    flakyIds: string[];
  };
} {
  const history = readHistory();
  const last = history[history.length - 1];
  const consistency = computeOutcomeConsistency(history.map((h) => h.optOutcomes));
  return {
    lastScore: last ? last.overallScore : null,
    history: history.map((h) => ({
      round: h.round,
      overallScore: h.overallScore,
      timestamp: h.timestamp,
    })),
    consistency,
  };
}
