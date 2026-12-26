/**
 * 结构化进化策略生成（对齐 YANZHITI-EVO 的 EvolutionStrategyGenerator）。
 *
 * 做什么：把自由文本反思替换为结构化的进化策略。
 * 当前系统的反思是"给模型一段数据，让它自由输出改进建议"——
 * 本地弱模型容易输出空泛、不可执行的泛泛之谈。
 *
 * 结构化策略的核心思路：
 * 1. **明确触发条件**：不是"感觉该进化了"，而是具体的数据指标触发了策略。
 * 2. **明确策略类型**：不是"请改进"，而是"用 X 策略改 Y 维度"。
 * 3. **明确预期产出**：策略执行后应该产出什么（新技能？反模式？参数调整？）。
 * 4. **可回溯**：每条策略都有 ID 和触发原因，事后可以评估策略是否有效。
 *
 * 策略类型（对齐 EVO 规划书）：
 * - `skill_extraction`：从成功轨迹提炼新技能
 * - `anti_pattern`：从失败轨迹沉淀反模式
 * - `parameter_tuning`：调整系统参数（置信度阈值、采样数等）
 * - `capability_expansion`：扩展能力边界（新工具、新场景）
 * - `consolidation`：合并/精简已有技能
 * - `behavior_contrast`：从兜底对行为对比生成双方向候选编辑
 *   （对齐 Harness² Propose：通用缺陷 / 领域知识 两个正交方向）
 */
import { desc } from "drizzle-orm";

import { db } from "./db";
import { agentEvolutionStrategies } from "./db/schema";
import { logEvent } from "./app-log";
import { feedbackStats, topFailingTools } from "./agent-feedback";
import {
  estimateConfidence,
  fallbackPairCount,
  fallbackPairsSince,
  getLowConfidenceStreak,
  recentFallbackPairs,
  CONFIDENCE_THRESHOLD,
} from "./agent-adaptive-switch";
import { evaluateCompetence, getCompetenceTrend } from "./agent-competence";
import { miningSummary, listMinedSkills } from "./agent-skill-mining";
import { getPersistentState, setPersistentState } from "./agent-persistent-state";
import { getPeriodicEvolutionInterval } from "./periodic-evolution-interval-detector";

/** 持久化键名：上次周期进化时间。 */
const KEY_LAST_PERIODIC_EVOLUTION = "evolution:last_periodic_at";

/** 持久化键名：behavior_contrast 已消费的兜底对水位（按最大 createdAt）。
 * 与 distill 的训练导出标记（training:last_export_at）独立，互不干扰。 */
export const KEY_LAST_CONTRAST_CONSUMED = "evolution:last_contrast_consumed_at";

// ── 类型定义 ──────────────────────────────────────────────────────

/** 策略类型。 */
export type StrategyType =
  | "skill_extraction"
  | "anti_pattern"
  | "parameter_tuning"
  | "capability_expansion"
  | "consolidation"
  /** 两条策略的 Crossover 组合产物（预留类型，当前无组合器接线）。 */
  | "combination"
  /** 兜底对行为对比：双方向候选编辑（对齐 Harness² Propose）。 */
  | "behavior_contrast";

/** 触发条件类型。 */
export type TriggerType =
  | "low_confidence" // 模型置信度持续低于阈值
  | "high_failure_density" // 某工具失败密度过高
  | "fallback_accumulation" // 兜底对数据积累
  | "competence_decline" // 综合能力评分下降
  | "periodic" // 周期性策略（定期整合）
  | "adaptive_trigger"; // 自适应切换触发条件满足

/** 一条结构化进化策略。 */
export interface EvolutionStrategy {
  /** 策略唯一标识。 */
  id: string;
  /** 策略类型。 */
  type: StrategyType;
  /** 触发条件类型。 */
  trigger: TriggerType;
  /** 触发原因（人类可读）。 */
  triggerReason: string;
  /** 策略目标维度。 */
  targetDimension: string;
  /** 策略具体内容（结构化描述）。 */
  action: string;
  /** 预期产出。 */
  expectedOutput: string;
  /** 优先级（0-1，越高越优先）。 */
  priority: number;
  /** 生成时间戳。 */
  createdAt: number;
}

/** 策略生成结果。 */
export interface StrategyGenerationResult {
  /** 生成的策略列表（按优先级降序）。 */
  strategies: EvolutionStrategy[];
  /** 当前系统状态摘要（用于喂给模型反思）。 */
  stateSummary: string;
  /** 策略生成时间戳。 */
  generatedAt: number;
}

// ── 核心函数 ──────────────────────────────────────────────────────

/**
 * 生成结构化进化策略。
 *
 * 不依赖模型，纯规则驱动。基于当前系统状态数据，
 * 生成一组具体的、可执行的进化策略。
 *
 * no_raise：生成过程异常时返回空策略列表（不阻断进化循环）。
 */
export function generateStrategies(): StrategyGenerationResult {
  const generatedAt = Date.now();
  const strategies: EvolutionStrategy[] = [];

  try {
    // 收集系统状态
    const stats = feedbackStats();
    const confidence = estimateConfidence();
    const pairs = fallbackPairCount();
    const streak = getLowConfidenceStreak();
    const competence = evaluateCompetence();
    const trend = getCompetenceTrend();
    const failing = topFailingTools(5);
    const mined = miningSummary();
    const openSkills = listMinedSkills().filter((s) => !s.adopted && s.confidence >= 0.6);

    // ── 触发条件 1：低置信度 ──
    if (confidence.score < CONFIDENCE_THRESHOLD) {
      strategies.push({
        id: `strat_${generatedAt}_low_conf`,
        type: "parameter_tuning",
        trigger: "low_confidence",
        triggerReason: `置信度 ${(confidence.score * 100).toFixed(0)}% 低于阈值 ${(CONFIDENCE_THRESHOLD * 100).toFixed(0)}%`,
        targetDimension: "toolSuccess",
        action: `分析失败工具 ${failing.map((f) => f.toolName).join(", ") || "无"} 的失败模式，提炼反模式或调整工具调用参数`,
        expectedOutput: "针对高频失败工具的反模式提示，或参数调整建议",
        priority: 0.9,
        createdAt: generatedAt,
      });
    }

    // ── 触发条件 2：连续低置信度 ──
    if (streak >= 5) {
      strategies.push({
        id: `strat_${generatedAt}_streak`,
        type: "capability_expansion",
        trigger: "low_confidence",
        triggerReason: `连续 ${streak} 次低置信度（≥5），表明本地模型系统性不足`,
        targetDimension: "independence",
        action: "从兜底对中提取本地模型缺失的能力模式，生成能力扩展计划",
        expectedOutput: "能力差距分析报告 + 候选技能/反模式",
        priority: 0.85,
        createdAt: generatedAt,
      });
    }

    // ── 触发条件 3：兜底数据积累 ──
    if (pairs >= 10) {
      // recentFallbackPairs 现已返回完整配对（localSteps / localError / cloudSteps /
      // gapAnalysis，已脱敏），gapAnalysis 基于真实两侧步骤计算，直接消费即可。
      // 历史教训：旧代码自己解析 cloudSteps 再 analyzeGap([], cloudSteps)——本地侧
      // 传了空数组，所有云端步骤都被误判为"本地缺失"，策略动作文本全是假证据。
      const recent = recentFallbackPairs(3);
      const gapAnalysis =
        recent.length > 0
          ? recent.map((p) => `${p.intent}: ${p.gapAnalysis}`).join("；")
          : "暂无详细差异分析";
      strategies.push({
        id: `strat_${generatedAt}_fallback`,
        type: "skill_extraction",
        trigger: "fallback_accumulation",
        triggerReason: `兜底对 ${pairs} 条（≥10），本地失败→云端成功的模式可提炼`,
        targetDimension: "toolSuccess",
        action: `分析兜底对差异：${gapAnalysis}。提炼云端额外步骤为本地可执行的技能`,
        expectedOutput: "从兜底对差异中提炼的新候选技能（聚焦云端额外步骤）",
        priority: 0.8,
        createdAt: generatedAt,
      });
    }

    // ── 触发条件 3.5：新增兜底对的行为对比证据 ──
    // 对齐 Harness² Propose 的双方向候选：通用缺陷（invariant）与领域知识（domain）
    // 正交生成，都有兜底对行为证据支撑、无需标准答案。与条件 3 的分工：
    // 条件 3 看**存量规模**（pairs ≥ 10，攒一批集中提炼）；这里看**增量**
    // （上次消费以来有新对就出策略），证据新鲜，避免同一批对反复解读。
    // 幂等性：消费水位在执行器完成解读后推进；若策略未被执行，下轮重新生成，
    // 反模式 merge 去重 + 经验池 pattern+strategy 查重保证不会重复入库。
    const lastContrastAt = getPersistentState(KEY_LAST_CONTRAST_CONSUMED, 0);
    const newPairs = fallbackPairsSince(lastContrastAt);
    if (newPairs > 0) {
      strategies.push({
        id: `strat_${generatedAt}_contrast`,
        type: "behavior_contrast",
        trigger: "fallback_accumulation",
        triggerReason: `上次对比消费以来新增 ${newPairs} 条兜底对（本地失败→云端成功配对）`,
        targetDimension: "toolSuccess",
        action:
          "双方向候选编辑：①通用缺陷——从本地失败侧错误与多余步骤提炼反模式回填同意图技能；②领域知识——把云端额外成功步骤沉淀为经验池策略条目",
        expectedOutput: "有行为证据支撑的反模式回填 + 经验池新增条目",
        priority: 0.82,
        createdAt: generatedAt,
      });
    }

    // ── 触发条件 4：能力评分下降 ──
    if (trend.declining && competence.overall < 0.4) {
      strategies.push({
        id: `strat_${generatedAt}_decline`,
        type: "anti_pattern",
        trigger: "competence_decline",
        triggerReason: `综合能力 ${competence.overall.toFixed(2)} 下降中，低于 0.4`,
        targetDimension: "userSatisfaction",
        action: "从负样本中提取共性失败模式，沉淀为反模式回填到相关技能",
        expectedOutput: "反模式列表 + 回填到现有技能的避坑提示",
        priority: 0.75,
        createdAt: generatedAt,
      });
    }

    // ── 触发条件 5：高失败密度工具 ──
    if (failing.length > 0 && failing[0]!.failures >= 5) {
      strategies.push({
        id: `strat_${generatedAt}_fail_tool`,
        type: "anti_pattern",
        trigger: "high_failure_density",
        triggerReason: `工具 ${failing[0]!.toolName} 失败 ${failing[0]!.failures} 次（≥5）`,
        targetDimension: "toolSuccess",
        action: `针对 ${failing[0]!.toolName} 的失败样本做专项分析，提炼避坑模式`,
        expectedOutput: `${failing[0]!.toolName} 的反模式提示`,
        priority: 0.7,
        createdAt: generatedAt,
      });
    }

    // ── 触发条件 6：待采纳技能 ──
    if (openSkills.length > 0) {
      strategies.push({
        id: `strat_${generatedAt}_adopt`,
        type: "skill_extraction",
        trigger: "periodic",
        triggerReason: `${openSkills.length} 个候选技能待采纳（置信度 ≥ 0.6）`,
        targetDimension: "toolSuccess",
        action: `评估并采纳达标候选技能：${openSkills.map((s) => s.skillId).join(", ")}`,
        expectedOutput: "采纳后的生效技能",
        priority: 0.6,
        createdAt: generatedAt,
      });
    }

    // ── 触发条件 7：技能整合（候选技能多时定期精简） ──
    if (mined.skills > 10) {
      strategies.push({
        id: `strat_${generatedAt}_consolidate`,
        type: "consolidation",
        trigger: "periodic",
        triggerReason: `已提炼技能 ${mined.skills} 个（>10），需要整合去重`,
        targetDimension: "compactionRobustness",
        action: "检查相似/重叠技能，合并步骤和反模式，移除低效技能",
        expectedOutput: "精简后的技能库（技能数减少、单技能质量提升）",
        priority: 0.4,
        createdAt: generatedAt,
      });
    }

    // ── 触发条件 8：24h 周期进化 ──
    // 对齐 EVO 的 periodic trigger：每隔 24h 触发一次综合进化，
    // 即使没有其他触发条件也定期审视系统状态。
    const lastPeriodicAt = getPersistentState(KEY_LAST_PERIODIC_EVOLUTION, 0);
    const timeSinceLastPeriodic = generatedAt - lastPeriodicAt;
    const periodicInterval = getPeriodicEvolutionInterval();
    if (timeSinceLastPeriodic >= periodicInterval) {
      strategies.push({
        id: `strat_${generatedAt}_periodic`,
        type: "consolidation",
        trigger: "periodic",
        triggerReason: `距上次周期进化 ${Math.round(timeSinceLastPeriodic / 3600000)}h（≥${Math.round(periodicInterval / 3600000)}h），触发定期综合审视`,
        targetDimension: "independence",
        action: "综合审视所有维度数据，执行技能采纳/反模式回填/参数调整等改进",
        expectedOutput: "周期性进化结果（采纳的技能、回填的反模式、调整的参数）",
        priority: 0.3,
        createdAt: generatedAt,
      });
      // 标记本次周期触发时间
      setPersistentState(KEY_LAST_PERIODIC_EVOLUTION, generatedAt);
    }

    // 按优先级降序排列
    strategies.sort((a, b) => b.priority - a.priority);

    // 组装状态摘要（替代原来的自由文本反思输入）
    const stateSummary = buildStateSummary({
      stats,
      confidence,
      pairs,
      streak,
      competence,
      trend,
      failing,
      mined,
      openSkillsCount: openSkills.length,
    });

    // 落库
    for (const strategy of strategies) {
      try {
        db.insert(agentEvolutionStrategies)
          .values({
            strategyId: strategy.id,
            type: strategy.type,
            trigger: strategy.trigger,
            triggerReason: strategy.triggerReason,
            targetDimension: strategy.targetDimension,
            action: strategy.action,
            expectedOutput: strategy.expectedOutput,
            priority: strategy.priority,
          })
          .run();
      } catch (e) {
        logEvent({
          level: "warn",
          source: "agent",
          event: "agent.evolution.strategy_persist_failed",
          message: `进化策略 ${strategy.id} 落库失败：${String(e)}`,
          detail: { strategyId: strategy.id, error: String(e) },
        });
      }
    }

    if (strategies.length > 0) {
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.evolve.strategy_generated",
        message: `生成 ${strategies.length} 条进化策略：${strategies.map((s) => s.type).join(", ")}`,
        detail: { count: strategies.length, types: strategies.map((s) => s.type) },
      });
    }

    return { strategies, stateSummary, generatedAt };
  } catch (error) {
    const msg = error instanceof Error ? error.message : String(error);
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.evolve.strategy_generation_failed",
      message: `策略生成异常：${msg}`,
    });
    return { strategies: [], stateSummary: `策略生成异常：${msg}`, generatedAt };
  }
}

// ── 状态摘要构建 ──────────────────────────────────────────────────

interface StateSummaryInput {
  stats: ReturnType<typeof feedbackStats>;
  confidence: ReturnType<typeof estimateConfidence>;
  pairs: number;
  streak: number;
  competence: ReturnType<typeof evaluateCompetence>;
  trend: ReturnType<typeof getCompetenceTrend>;
  failing: ReturnType<typeof topFailingTools>;
  mined: ReturnType<typeof miningSummary>;
  openSkillsCount: number;
}

/**
 * 构建结构化状态摘要。
 *
 * 替代原来的 buildReflectionInput()：不再是自由文本拼接，
 * 而是按维度组织的数据摘要，喂给模型时更聚焦。
 */
function buildStateSummary(input: StateSummaryInput): string {
  const lines: string[] = [
    "## 系统状态摘要",
    "",
    "### 反馈统计",
    `反馈总数 ${input.stats.total}，负样本 ${input.stats.negatives}（负样本率 ${(input.stats.negativeRate * 100).toFixed(1)}%）`,
    `工具失败 ${input.stats.toolFailures} 次，用户评分 ${input.stats.userRatings} 条（其中低分 ${input.stats.userNegative} 条）`,
    `压缩丢指令 ${input.stats.compactionLosses} 次`,
    "",
    "### 模型置信度",
    `综合置信度 ${(input.confidence.score * 100).toFixed(0)}%（阈值 ${(CONFIDENCE_THRESHOLD * 100).toFixed(0)}%）`,
    `工具成功率 ${(input.confidence.toolSuccessRate * 100).toFixed(0)}%，用户好评率 ${(input.confidence.userRatingRate * 100).toFixed(0)}%，失败密度 ${(input.confidence.failureDensity * 100).toFixed(0)}%`,
    `兜底对 ${input.pairs} 条，连续低置信度 ${input.streak} 次`,
    "",
    "### 综合能力评分",
    `总分 ${input.competence.overall.toFixed(2)}（工具成功 ${input.competence.toolSuccess.toFixed(2)} / 用户满意 ${input.competence.userSatisfaction.toFixed(2)} / 自愈率 ${input.competence.selfHealRate.toFixed(2)} / 压缩鲁棒 ${input.competence.compactionRobustness.toFixed(2)} / 独立性 ${input.competence.independence.toFixed(2)}）`,
    input.trend.declining ? "⚠️ 能力评分呈下降趋势" : "✓ 能力评分稳定或上升",
    input.trend.shouldEvolve ? `建议进化：${input.trend.evolveReason}` : "",
    "",
    "### 技能提炼",
    `成功轨迹 ${input.mined.traces} 条，已提炼技能 ${input.mined.skills} 个（待采纳 ${input.openSkillsCount} 个）`,
  ];

  if (input.failing.length > 0) {
    lines.push("", "### 失败最多的工具");
    lines.push(...input.failing.map((f) => `- ${f.toolName}：${f.failures} 次`));
  }

  return lines.filter((l) => l !== "" || lines.indexOf(l) !== lines.lastIndexOf(l)).join("\n");
}

/** 最近 N 条策略记录。 */
export function recentStrategies(limit = 20): {
  strategyId: string;
  type: string;
  trigger: string;
  triggerReason: string;
  targetDimension: string;
  priority: number;
  createdAt: number | null;
}[] {
  try {
    return db
      .select({
        strategyId: agentEvolutionStrategies.strategyId,
        type: agentEvolutionStrategies.type,
        trigger: agentEvolutionStrategies.trigger,
        triggerReason: agentEvolutionStrategies.triggerReason,
        targetDimension: agentEvolutionStrategies.targetDimension,
        priority: agentEvolutionStrategies.priority,
        createdAt: agentEvolutionStrategies.createdAt,
      })
      .from(agentEvolutionStrategies)
      .orderBy(desc(agentEvolutionStrategies.createdAt))
      .limit(limit)
      .all();
  } catch {
    return [];
  }
}
