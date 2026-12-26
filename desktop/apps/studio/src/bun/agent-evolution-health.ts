/**
 * 进化健康监控与自适应调参（对齐 YANZHITI-EVO 的自愈能力）。
 *
 * 做什么：监控进化系统是否正常运转，检测停滞，自动调整参数。
 * 这是数据飞轮的最后一环：不只是执行策略，还要评估策略是否有效，
 * 并根据效果反馈调整进化参数。
 *
 * 核心指标：
 * - **进化健康分**：综合能力趋势、策略执行率、技能采纳率、宪章合规率
 * - **停滞检测**：连续 N 轮无改进 → 触发参数调整
 * - **自适应调参**：根据效果自动调整置信度阈值、进化间隔等
 * - **进化报告**：结构化摘要，供人工审核
 */
import { desc } from "drizzle-orm";

import { db } from "./db";
import { agentAlignmentChecks } from "./db/schema";
import { getPersistentState, setPersistentState } from "./agent-persistent-state";
import { getCompetenceTrend, getCompetenceHistory } from "./agent-competence";
import { getAdaptiveSwitchState, CONFIDENCE_THRESHOLD } from "./agent-adaptive-switch";
import { strategyEffectSummary } from "./agent-evolution-executor";
import { miningSummary, listMinedSkills } from "./agent-skill-mining";
import { recentRuns } from "./agent-evolve";
import { logEvent } from "./app-log";
import { predictHealthLevel } from "./health-level-detector";
import { pauseEvolution, isEvolutionPaused } from "./agent-evolution-governance";

// ── 类型定义 ──────────────────────────────────────────────────────

/** 进化健康评分。 */
export interface EvolutionHealthScore {
  /** 综合健康分 0-100。 */
  score: number;
  /** 健康等级：healthy / degraded / stagnant / critical。 */
  level: "healthy" | "degraded" | "stagnant" | "critical";
  /** 能力趋势分量。 */
  competenceTrend: "improving" | "stable" | "declining";
  /** 策略执行率（已执行/已生成）。 */
  strategyExecutionRate: number;
  /** 技能采纳率（已采纳/已提炼）。 */
  skillAdoptionRate: number;
  /** 宪章合规率（合规/总检查）。 */
  charterComplianceRate: number;
  /** 最近进化轮次。 */
  recentRounds: number;
  /** 连续无改进轮次。 */
  stagnantRounds: number;
  /** 建议操作。 */
  recommendations: string[];
  /** 评估时间。 */
  evaluatedAt: number;
}

/** 进化报告。 */
export interface EvolutionReport {
  /** 报告生成时间。 */
  generatedAt: number;
  /** 报告周期（小时）。 */
  periodHours: number;
  /** 健康评分。 */
  health: EvolutionHealthScore;
  /** 能力评分变化。 */
  competenceDelta: {
    before: number;
    after: number;
    delta: number;
  };
  /** 策略统计。 */
  strategyStats: {
    generated: number;
    executed: number;
    byType: Record<string, { count: number; executed: number }>;
  };
  /** 技能统计。 */
  skillStats: {
    mined: number;
    adopted: number;
    pending: number;
  };
  /** 自适应切换统计。 */
  adaptiveStats: {
    enabled: boolean;
    confidence: number;
    fallbackPairs: number;
  };
  /** 宪章统计。 */
  charterStats: {
    checks: number;
    violations: number;
    complianceRate: number;
  };
  /** 参数调整建议。 */
  tuningSuggestions: Array<{
    parameter: string;
    currentValue: string;
    suggestedValue: string;
    reason: string;
  }>;
}

// ── 持久化键名 ──────────────────────────────────────────────────────

const KEY_STAGNANT_SINCE = "health:stagnant_since";
const KEY_STAGNANT_ROUNDS = "health:stagnant_rounds";
const KEY_LAST_HEALTH_CHECK = "health:last_check_at";
const KEY_TUNING_ADJUSTMENTS = "health:tuning_adjustments";

// ── 健康评分 ──────────────────────────────────────────────────────

/**
 * 计算进化系统健康评分。
 *
 * 综合指标：
 * 1. 能力趋势（30%）：improving=100, stable=60, declining=20
 * 2. 策略执行率（25%）：已执行/已生成
 * 3. 技能采纳率（25%）：已采纳/已提炼
 * 4. 宪章合规率（20%）：合规/总检查
 *
 * 健康等级：
 * - healthy: ≥70
 * - degraded: 50-69
 * - stagnant: 30-49
 * - critical: <30
 */
export function evaluateEvolutionHealth(
  opts: { advanceRound?: boolean } = {},
): EvolutionHealthScore {
  const evaluatedAt = Date.now();
  const recommendations: string[] = [];

  // ── 能力趋势 ──
  let competenceTrend: "improving" | "stable" | "declining" = "stable";
  let trendScore = 60;
  try {
    const trend = getCompetenceTrend();
    if (trend.declining) {
      competenceTrend = "declining";
      trendScore = 20;
    } else {
      // 检查是否 improving：最近 3 条评分严格递增（history[0] 最新）
      const history = getCompetenceHistory(3);
      if (
        history.length >= 3 &&
        history[0]!.overall > history[1]!.overall &&
        history[1]!.overall > history[2]!.overall
      ) {
        competenceTrend = "improving";
        trendScore = 100;
      }
    }
  } catch {
    /* no_raise */
  }

  // ── 策略执行率 ──
  let strategyExecutionRate = 0;
  let strategyScore = 0;
  try {
    const effect = strategyEffectSummary(50);
    strategyExecutionRate =
      effect.totalStrategies > 0 ? effect.executedStrategies / effect.totalStrategies : 0;
    strategyScore = strategyExecutionRate * 100;
  } catch {
    /* no_raise */
  }

  // ── 技能采纳率 ──
  let skillAdoptionRate = 0;
  let skillScore = 0;
  try {
    const summary = miningSummary();
    const allSkills = listMinedSkills();
    const adoptedCount = allSkills.filter((s) => s.adopted).length;
    skillAdoptionRate = summary.skills > 0 ? adoptedCount / summary.skills : 0;
    skillScore = skillAdoptionRate * 100;
  } catch {
    /* no_raise */
  }

  // ── 宪章合规率 ──
  let charterComplianceRate = 1;
  let charterScore = 100;
  try {
    const recentChecks = db
      .select({ compliant: agentAlignmentChecks.compliant })
      .from(agentAlignmentChecks)
      .orderBy(desc(agentAlignmentChecks.createdAt))
      .limit(50)
      .all();
    if (recentChecks.length > 0) {
      const compliant = recentChecks.filter((c) => c.compliant === 1).length;
      charterComplianceRate = compliant / recentChecks.length;
      charterScore = charterComplianceRate * 100;
    }
  } catch {
    /* no_raise */
  }

  // ── 综合评分 + 健康等级（ML 模型替代固定权重+阈值）──
  const { score, level } = predictHealthLevel(trendScore, strategyScore, skillScore, charterScore);

  // ── 停滞检测 ──
  // 只有「真的跑完一轮」才算一轮：本函数还被启动自检、看板查询、RPC 轮询调用，
  // 那些调用不是新一轮。此前它们也走 detectStagnation → 计数随「看了几次」上涨
  // （实测停滞 414 轮 > 实际进化轮次），白屏级的假警报就是这么来的。
  const stagnantRounds = opts.advanceRound
    ? detectStagnation(score, level)
    : getPersistentState(KEY_STAGNANT_ROUNDS, 0);

  // ── 建议 ──
  if (competenceTrend === "declining") {
    recommendations.push("能力评分持续下降，建议检查近期策略执行效果，考虑回滚有问题的技能");
  }
  if (strategyExecutionRate < 0.3) {
    recommendations.push("策略执行率低于 30%，多数策略未被执行，建议检查审批队列或降低审批门槛");
  }
  if (skillAdoptionRate < 0.2 && miningSummary().skills > 5) {
    recommendations.push("技能采纳率低于 20%，候选技能积压，建议检查置信度阈值是否过高");
  }
  if (charterComplianceRate < 0.8) {
    recommendations.push("宪章合规率低于 80%，频繁违规，建议审查宪章规则是否过于严格");
  }
  if (stagnantRounds >= 5) {
    recommendations.push(
      `连续 ${stagnantRounds} 轮无改进，系统可能停滞，建议调整进化参数或手动触发策略`,
    );
  }

  // 记录健康检查时间
  setPersistentState(KEY_LAST_HEALTH_CHECK, evaluatedAt);

  return {
    score,
    level,
    competenceTrend,
    strategyExecutionRate: Math.round(strategyExecutionRate * 100) / 100,
    skillAdoptionRate: Math.round(skillAdoptionRate * 100) / 100,
    charterComplianceRate: Math.round(charterComplianceRate * 100) / 100,
    recentRounds: recentRuns(10).length,
    stagnantRounds,
    recommendations,
    evaluatedAt,
  };
}

// ── 停滞检测 ──────────────────────────────────────────────────────

/**
 * 自动暂停阈值：critical 且连续停滞达到该轮数时，自动暂停自主进化。
 *
 * 背景（2026-11 客户现场）：健康 26-40(critical)、停滞 35 轮、暂停=false ——
 * 检测到了却没有执行动作，进化循环（默认 5 分钟一轮）带着 critical 健康度
 * 持续空转烧本地模型推理。治理模块的 pauseEvolution 此前只有手动入口。
 * 自动暂停只停闲时巡检（runEvolutionCycle 受 checkEvolutionRateLimit 管控），
 * 手动触发的进化不受影响；恢复走设置里的 resumeEvolution（RPC 已暴露）。
 *
 * 2026-11-27 对齐（选项 A）：「critical」以 ML 分类器的 level 为准，不再用
 * 硬编码 score < 30 —— 实测 40 分也会被判 critical，旧条件下这类机器
 * 「展示 critical 却永远够不到暂停线」，空转一直烧下去。score < 30 保留为
 * 兜底（万一 level 缺省 / 语义回退）。
 */
const AUTO_PAUSE_CRITICAL_STAGNANT_ROUNDS = 20;

/**
 * 检测进化停滞。
 *
 * 规则：如果健康分 < 50 且连续 5 轮无改进，标记为停滞。
 * 返回连续无改进轮次。
 *
 * `level` 由调用方（evaluateEvolutionHealth）透传 ML 分类结果；
 * 缺省按 unknown 处理（只看分数），保持旧调用兼容。
 *
 * 导出供单测直接覆盖（自动暂停的边界都在这里）。
 */
export function detectStagnation(
  currentScore: number,
  level: "healthy" | "degraded" | "stagnant" | "critical" | "unknown" = "unknown",
): number {
  const stagnantRounds = getPersistentState(KEY_STAGNANT_ROUNDS, 0);

  if (currentScore < 50) {
    // 健康分低于 50，增加停滞计数
    const newRounds = stagnantRounds + 1;
    setPersistentState(KEY_STAGNANT_ROUNDS, newRounds);

    // 首次进入停滞时记录开始时间，便于诊断停滞起因
    if (stagnantRounds === 0) {
      setPersistentState(KEY_STAGNANT_SINCE, Date.now());
    }

    if (newRounds >= 5 && stagnantRounds < 5) {
      const stagnantSince = getPersistentState(KEY_STAGNANT_SINCE, 0);
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.evolution.stagnation_detected",
        message: `进化停滞检测：连续 ${newRounds} 轮健康分低于 50`,
        detail: { score: currentScore, stagnantRounds: newRounds, stagnantSince },
      });
    }

    // 自愈：长期停滞且健康度 critical（以 ML level 为准，score < 30 兜底）→
    // 自动暂停闲时进化，不再空转烧资源。
    // 手动触发的进化不受暂停影响（见 governance.pauseEvolution 注释），
    // 用户在设置里恢复即可继续（resumeEvolution）。
    // 暂停时重置停滞计数：从暂停点重新观察 —— 用户手动恢复后若健康度依旧
    // critical，也要再积累满阈值才会再次自动暂停，不会「刚恢复就被摁回去」；
    // 停滞时长信息在 pause 事件里完整保留。
    if (
      (level === "critical" || currentScore < 30) &&
      newRounds >= AUTO_PAUSE_CRITICAL_STAGNANT_ROUNDS &&
      !isEvolutionPaused()
    ) {
      pauseEvolution(
        `健康分 ${Math.round(currentScore)}（critical）且连续 ${newRounds} 轮停滞，自动暂停闲时进化；手动恢复请到设置里的进化治理。`,
      );
      setPersistentState(KEY_STAGNANT_ROUNDS, 0);
      setPersistentState(KEY_STAGNANT_SINCE, 0);
      return 0;
    }

    return newRounds;
  } else {
    // 健康分恢复，重置停滞计数
    if (stagnantRounds > 0) {
      const stagnantSince = getPersistentState(KEY_STAGNANT_SINCE, 0);
      setPersistentState(KEY_STAGNANT_ROUNDS, 0);
      setPersistentState(KEY_STAGNANT_SINCE, 0);
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.evolution.stagnation_recovered",
        message: `进化停滞恢复：健康分回升到 ${currentScore}`,
        detail: { stagnantSince, durationMs: stagnantSince ? Date.now() - stagnantSince : 0 },
      });
    }
    return 0;
  }
}

// ── 自适应调参 ──────────────────────────────────────────────────────

/** 参数调整建议。 */
export interface TuningSuggestion {
  parameter: string;
  currentValue: string;
  suggestedValue: string;
  reason: string;
}

/**
 * 根据进化效果自动生成参数调整建议。
 *
 * 不自动修改参数（安全考虑），只生成建议供人工审核。
 * 对齐 EVO 的自适应调参：根据数据飞轮反馈调整系统参数。
 */
export function generateTuningSuggestions(): TuningSuggestion[] {
  const suggestions: TuningSuggestion[] = [];
  const health = evaluateEvolutionHealth();

  // ── 置信度阈值调整 ──
  if (health.competenceTrend === "declining" && health.strategyExecutionRate > 0.5) {
    // 能力下降但策略在执行 → 阈值可能太低，触发太多不必要的切换
    suggestions.push({
      parameter: "CONFIDENCE_THRESHOLD",
      currentValue: CONFIDENCE_THRESHOLD.toFixed(2),
      suggestedValue: (CONFIDENCE_THRESHOLD + 0.1).toFixed(2),
      reason: "能力下降但策略执行率高，可能触发过多不必要的自适应切换",
    });
  }

  // ── 进化间隔调整 ──
  if (health.stagnantRounds >= 3) {
    suggestions.push({
      parameter: "AGENT_EVOLVE_INTERVAL_MS",
      currentValue: "当前值",
      suggestedValue: "缩短 50%（更频繁进化）",
      reason: `连续 ${health.stagnantRounds} 轮无改进，增加进化频率可能有助于突破停滞`,
    });
  }

  // ── 技能采纳阈值调整 ──
  const summary = miningSummary();
  if (summary.skills > 10 && health.skillAdoptionRate < 0.2) {
    suggestions.push({
      parameter: "MIN_CONFIDENCE (技能采纳)",
      currentValue: "0.6",
      suggestedValue: "0.5",
      reason: `${summary.skills} 个候选技能但采纳率仅 ${Math.round(health.skillAdoptionRate * 100)}%，降低阈值可能释放更多技能`,
    });
  }

  // ── 自适应开关建议 ──
  const adaptiveState = getAdaptiveSwitchState();
  if (!adaptiveState.enabled && health.competenceTrend === "declining") {
    suggestions.push({
      parameter: "ADAPTIVE_SWITCH_MODE",
      currentValue: "off",
      suggestedValue: "auto",
      reason: "能力下降且自适应切换关闭，开启后可利用云端兜底提升执行质量",
    });
  }

  // 记录调整建议
  if (suggestions.length > 0) {
    setPersistentState(KEY_TUNING_ADJUSTMENTS, suggestions);
    logEvent({
      level: "info",
      source: "agent",
      event: "agent.evolution.tuning_suggestions",
      message: `生成 ${suggestions.length} 条参数调整建议`,
      detail: { count: suggestions.length, parameters: suggestions.map((s) => s.parameter) },
    });
  }

  return suggestions;
}

// ── 进化报告 ──────────────────────────────────────────────────────

/**
 * 生成结构化进化报告。
 *
 * 聚合所有 EVO 指标，生成供人工审核的结构化摘要。
 * 对齐 EVO 的自蒸馏反馈：定期回顾进化效果，调整策略。
 */
export function generateEvolutionReport(periodHours = 24): EvolutionReport {
  const generatedAt = Date.now();
  const health = evaluateEvolutionHealth();

  // ── 能力变化 ──
  let competenceDelta = { before: 0, after: 0, delta: 0 };
  try {
    const history = getCompetenceHistory(10);
    if (history.length >= 2) {
      const latest = history[0]!;
      const earliest = history[history.length - 1]!;
      competenceDelta = {
        before: earliest.overall,
        after: latest.overall,
        delta: Math.round((latest.overall - earliest.overall) * 100) / 100,
      };
    }
  } catch {
    /* no_raise */
  }

  // ── 策略统计 ──
  let strategyStats = {
    generated: 0,
    executed: 0,
    byType: {} as Record<string, { count: number; executed: number }>,
  };
  try {
    const effect = strategyEffectSummary(100);
    strategyStats = {
      generated: effect.totalStrategies,
      executed: effect.executedStrategies,
      byType: effect.byType,
    };
  } catch {
    /* no_raise */
  }

  // ── 技能统计 ──
  let skillStats = { mined: 0, adopted: 0, pending: 0 };
  try {
    const summary = miningSummary();
    const allSkills = listMinedSkills();
    const adoptedCount = allSkills.filter((s) => s.adopted).length;
    const pending = allSkills.filter((s) => !s.adopted && s.confidence >= 0.6).length;
    skillStats = { mined: summary.skills, adopted: adoptedCount, pending };
  } catch {
    /* no_raise */
  }

  // ── 自适应统计 ──
  let adaptiveStats = { enabled: false, confidence: 0, fallbackPairs: 0 };
  try {
    const state = getAdaptiveSwitchState();
    adaptiveStats = {
      enabled: state.enabled,
      confidence: state.confidence.score,
      fallbackPairs: state.fallbackPairCount,
    };
  } catch {
    /* no_raise */
  }

  // ── 宪章统计 ──
  let charterStats = { checks: 0, violations: 0, complianceRate: 1 };
  try {
    const recentChecks = db
      .select({ compliant: agentAlignmentChecks.compliant })
      .from(agentAlignmentChecks)
      .orderBy(desc(agentAlignmentChecks.createdAt))
      .limit(100)
      .all();
    charterStats = {
      checks: recentChecks.length,
      violations: recentChecks.filter((c) => c.compliant === 0).length,
      complianceRate:
        recentChecks.length > 0
          ? Math.round(
              (recentChecks.filter((c) => c.compliant === 1).length / recentChecks.length) * 100,
            ) / 100
          : 1,
    };
  } catch {
    /* no_raise */
  }

  // ── 调参建议 ──
  const tuningSuggestions = generateTuningSuggestions();

  return {
    generatedAt,
    periodHours,
    health,
    competenceDelta,
    strategyStats,
    skillStats,
    adaptiveStats,
    charterStats,
    tuningSuggestions,
  };
}
