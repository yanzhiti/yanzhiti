/**
 * 进化仪表盘（对齐 YANZHITI-EVO 的可观测性要求）。
 *
 * 做什么：把分散在各个模块的 EVO 指标聚合到一个端点，
 * 让前端能一次查询拿到完整的进化状态全景。
 *
 * 聚合来源：
 * - agent-competence.ts → 能力评分 + 趋势
 * - agent-adaptive-switch.ts → 自适应切换状态 + 兜底对数量
 * - agent-evolution-strategy.ts → 最近策略
 * - agent-evolution-executor.ts → 策略执行效果
 * - agent-skill-mining.ts → 技能提炼统计
 * - agent-alignment-guard.ts → 宪章检查统计
 * - agent-evolve.ts → 最近进化轮次
 * - agent-skill-version.ts → 版本管理统计
 * - agent-reflection-runtime.ts → 实时反思统计（模块A）
 * - agent-experience-pool.ts → 经验池统计（模块F）
 * - agent-bench-loop.ts → 基准评测统计（模块E）
 * - agent-meta-supervisor.ts → 元代理统计（模块C）
 * - agent-prompt-evo.ts → 提示进化统计（模块D）
 */
import { db } from "./db";
import { agentSkillVersions } from "./db/schema";
import { sql, eq } from "drizzle-orm";

import { evaluateCompetence, getCompetenceTrend } from "./agent-competence";
import {
  getAdaptiveSwitchState,
  fallbackPairCount,
  exportFallbackTrainingPairs,
} from "./agent-adaptive-switch";
import { recentStrategies } from "./agent-evolution-strategy";
import { strategyEffectSummary } from "./agent-evolution-executor";
import { miningSummary, listMinedSkills } from "./agent-skill-mining";
import { recentAlignmentChecks, listCharterRules } from "./agent-alignment-guard";
import { recentRuns } from "./agent-evolve";
import { evaluateEvolutionHealth } from "./agent-evolution-health";
import { reflectionStats } from "./agent-reflection-runtime";
import { experienceStats } from "./agent-experience-pool";
import { benchStats } from "./agent-bench-loop";
import { metaSupervisorStats } from "./agent-meta-supervisor";
import { promptEvoStats } from "./agent-prompt-evo";
import { verifierStats } from "./agent-skill-verifier";

// ── 类型定义 ──────────────────────────────────────────────────────

/** 进化仪表盘完整数据。 */
export interface EvolutionDashboard {
  /** 查询时间。 */
  queriedAt: number;
  /** 能力评分。 */
  competence: {
    overall: number;
    toolSuccess: number;
    userSatisfaction: number;
    selfHealRate: number;
    compactionRobustness: number;
    independence: number;
    sampleSize: number;
    trend: "improving" | "stable" | "declining";
  };
  /** 自适应切换状态。 */
  adaptiveSwitch: {
    enabled: boolean;
    mode: string;
    confidence: number;
    decision: string;
    lowConfidenceStreak: number;
    fallbackPairCount: number;
  };
  /** 技能统计。 */
  skills: {
    total: number;
    adopted: number;
    pending: number;
    avgConfidence: number;
  };
  /** 技能采纳验证统计（skill_verification_results 实时聚合）。 */
  verification: {
    total: number;
    verified: number;
    failed: number;
    passRate: number;
    bySource: Record<string, { verified: number; failed: number }>;
  };
  /** 进化统计。 */
  evolution: {
    totalRounds: number;
    lastPhase: string | null;
    lastRunAt: number | null;
    recentRuns: Array<{
      round: number;
      phase: string;
      usedModel: boolean;
      createdAt: number | null;
    }>;
  };
  /** 策略统计。 */
  strategies: {
    totalGenerated: number;
    byType: Record<string, { count: number; executed: number }>;
    recent: Array<{
      strategyId: string;
      type: string;
      trigger: string;
      action: string;
      priority: number;
      createdAt: number | null;
    }>;
  };
  /** 宪章统计。 */
  charter: {
    totalRules: number;
    recentChecks: number;
    recentViolations: number;
  };
  /** 版本管理统计。 */
  versions: {
    totalVersions: number;
    activeVersions: number;
  };
  /** 训练数据统计。 */
  trainingData: {
    totalPairs: number;
    unconsumedPairs: number;
  };
  /** 进化健康评分。 */
  health: {
    score: number;
    level: string;
    stagnantRounds: number;
    recommendations: string[];
  };
  /** 下一代自进化模块统计（反思/经验/基准/元代理/提示进化）。 */
  nextGen: {
    /** 模块A：实时反思引擎。 */
    reflection: {
      total: number;
      active: number;
      resolved: number;
      topSignatures: Array<{ taskSignature: string; count: number }>;
    };
    /** 模块F：跨会话经验池。 */
    experience: {
      total: number;
      active: number;
      topPatterns: Array<{ pattern: string; count: number; avgSuccess: number }>;
    };
    /** 模块E：基准评测闭环。 */
    bench: {
      lastScore: number | null;
      history: Array<{ round: number; overallScore: number; timestamp: number }>;
      /** 单题跨轮一致性（纯观测，KI 重复运行一致性对应物）；可选，缺省不影响旧消费方。 */
      consistency?: {
        measured: number;
        stable: number;
        flaky: number;
        flakyRate: number | null;
        flakyIds: string[];
      };
    };
    /** 模块C：元代理监督层。 */
    meta: {
      pendingProposals: number;
      executedProposals: number;
      rejectedProposals: number;
      harnessVersionCount: number;
      activeHarnessVersion: string | null;
    };
    /** 模块D：提示自进化。 */
    promptEvo: Array<{
      segmentId: string;
      segmentName: string;
      activeVersionId: string | null;
      locked: boolean;
      contentPreview: string;
      versionCount: number;
    }>;
  };
}

// ── 核心函数 ──────────────────────────────────────────────────────

/**
 * 获取进化仪表盘完整数据。
 *
 * 一次调用聚合所有 EVO 指标，供前端渲染仪表盘。
 * no_raise：任何子模块异常不阻断整体查询。
 */
export function getEvolutionDashboard(): EvolutionDashboard {
  const queriedAt = Date.now();

  // ── 能力评分 ──
  let competence: EvolutionDashboard["competence"];
  try {
    const score = evaluateCompetence();
    const trend = getCompetenceTrend();
    competence = {
      overall: score.overall,
      toolSuccess: score.toolSuccess,
      userSatisfaction: score.userSatisfaction,
      selfHealRate: score.selfHealRate,
      compactionRobustness: score.compactionRobustness,
      independence: score.independence,
      sampleSize: score.sampleSize,
      trend: trend.declining ? "declining" : "stable",
    };
  } catch {
    competence = {
      overall: 0,
      toolSuccess: 0,
      userSatisfaction: 0,
      selfHealRate: 0,
      compactionRobustness: 0,
      independence: 0,
      sampleSize: 0,
      trend: "stable",
    };
  }

  // ── 自适应切换 ──
  let adaptiveSwitch: EvolutionDashboard["adaptiveSwitch"];
  try {
    const state = getAdaptiveSwitchState();
    adaptiveSwitch = {
      enabled: state.enabled,
      mode: state.mode,
      confidence: state.confidence.score,
      decision: state.decision,
      lowConfidenceStreak: state.lowConfidenceStreak,
      fallbackPairCount: state.fallbackPairCount,
    };
  } catch {
    adaptiveSwitch = {
      enabled: false,
      mode: "off",
      confidence: 0,
      decision: "local",
      lowConfidenceStreak: 0,
      fallbackPairCount: 0,
    };
  }

  // ── 技能统计 ──
  let skills: EvolutionDashboard["skills"];
  try {
    const summary = miningSummary();
    const allSkills = listMinedSkills();
    const adopted = allSkills.filter((s) => s.adopted);
    const pending = allSkills.filter((s) => !s.adopted && s.confidence >= 0.6);
    const avgConfidence =
      allSkills.length > 0
        ? allSkills.reduce((sum, s) => sum + s.confidence, 0) / allSkills.length
        : 0;
    skills = {
      total: summary.skills,
      adopted: adopted.length,
      pending: pending.length,
      avgConfidence: Math.round(avgConfidence * 100) / 100,
    };
  } catch {
    skills = { total: 0, adopted: 0, pending: 0, avgConfidence: 0 };
  }

  // ── 采纳验证统计 ──
  let verification: EvolutionDashboard["verification"];
  try {
    const stats = verifierStats();
    verification = {
      total: stats.total,
      verified: stats.totalVerified,
      failed: stats.totalFailed,
      passRate: stats.passRate,
      bySource: stats.bySource,
    };
  } catch {
    verification = { total: 0, verified: 0, failed: 0, passRate: 0, bySource: {} };
  }

  // ── 进化统计 ──
  let evolution: EvolutionDashboard["evolution"];
  try {
    const runs = recentRuns(10);
    const totalRounds = runs.length > 0 ? Math.max(...runs.map((r) => r.round)) : 0;
    evolution = {
      totalRounds,
      lastPhase: runs.length > 0 ? runs[0]!.phase : null,
      lastRunAt: runs.length > 0 ? runs[0]!.createdAt : null,
      recentRuns: runs,
    };
  } catch {
    evolution = { totalRounds: 0, lastPhase: null, lastRunAt: null, recentRuns: [] };
  }

  // ── 策略统计 ──
  let strategies: EvolutionDashboard["strategies"];
  try {
    const effect = strategyEffectSummary(100);
    const recent = recentStrategies(10);
    strategies = {
      totalGenerated: effect.totalStrategies,
      byType: effect.byType,
      recent: recent.map((s) => ({
        strategyId: s.strategyId,
        type: s.type,
        trigger: s.trigger,
        action: s.triggerReason,
        priority: s.priority,
        createdAt: s.createdAt,
      })),
    };
  } catch {
    strategies = { totalGenerated: 0, byType: {}, recent: [] };
  }

  // ── 宪章统计 ──
  let charter: EvolutionDashboard["charter"];
  try {
    const checks = recentAlignmentChecks(50);
    const violations = checks.filter((c) => !c.compliant);
    charter = {
      totalRules: listCharterRules().length,
      recentChecks: checks.length,
      recentViolations: violations.length,
    };
  } catch {
    charter = { totalRules: 0, recentChecks: 0, recentViolations: 0 };
  }

  // ── 版本管理统计 ──
  let versions: EvolutionDashboard["versions"];
  try {
    const totalRows = db
      .select({ count: sql<number>`count(*)` })
      .from(agentSkillVersions)
      .get();
    const activeRows = db
      .select({ count: sql<number>`count(*)` })
      .from(agentSkillVersions)
      .where(eq(agentSkillVersions.active, 1))
      .get();
    versions = {
      totalVersions: totalRows?.count ?? 0,
      activeVersions: activeRows?.count ?? 0,
    };
  } catch {
    versions = { totalVersions: 0, activeVersions: 0 };
  }

  // ── 训练数据统计 ──
  let trainingData: EvolutionDashboard["trainingData"];
  try {
    const totalPairs = fallbackPairCount();
    const unconsumed = exportFallbackTrainingPairs(1000, true);
    trainingData = {
      totalPairs,
      unconsumedPairs: unconsumed.length,
    };
  } catch {
    trainingData = { totalPairs: 0, unconsumedPairs: 0 };
  }

  // ── 进化健康评分 ──
  let health: EvolutionDashboard["health"];
  try {
    const healthScore = evaluateEvolutionHealth();
    health = {
      score: healthScore.score,
      level: healthScore.level,
      stagnantRounds: healthScore.stagnantRounds,
      recommendations: healthScore.recommendations,
    };
  } catch {
    health = { score: 0, level: "critical", stagnantRounds: 0, recommendations: [] };
  }

  // ── 下一代自进化模块统计 ──
  let nextGen: EvolutionDashboard["nextGen"];
  try {
    nextGen = {
      reflection: reflectionStats(),
      experience: experienceStats(),
      bench: benchStats(),
      meta: metaSupervisorStats(),
      promptEvo: promptEvoStats(),
    };
  } catch {
    nextGen = {
      reflection: { total: 0, active: 0, resolved: 0, topSignatures: [] },
      experience: { total: 0, active: 0, topPatterns: [] },
      bench: { lastScore: null, history: [] },
      meta: {
        pendingProposals: 0,
        executedProposals: 0,
        rejectedProposals: 0,
        harnessVersionCount: 0,
        activeHarnessVersion: null,
      },
      promptEvo: [],
    };
  }

  return {
    queriedAt,
    competence,
    adaptiveSwitch,
    skills,
    verification,
    evolution,
    strategies,
    charter,
    versions,
    trainingData,
    health,
    nextGen,
  };
}
