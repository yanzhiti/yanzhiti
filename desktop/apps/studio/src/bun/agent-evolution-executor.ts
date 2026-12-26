/**
 * 进化策略执行器（对齐 YANZHITI-EVO 的数据飞轮闭环）。
 *
 * 做什么：把 EvolutionStrategyGenerator 生成的策略从"建议"变成"执行"，
 * 并追踪每条策略的执行结果，形成策略→执行→效果评估的闭环。
 *
 * 核心思路：
 * 1. **反模式自动注入**：anti_pattern 策略 → 从负样本提取反模式 → 回填到相关技能
 * 2. **技能采纳执行**：skill_extraction 策略 → 采纳达标候选技能
 * 3. **技能整合去重**：consolidation 策略 → 合并相似技能的步骤和反模式
 * 4. **效果追踪**：每条策略执行后记录结果，供后续策略生成参考
 *
 * 设计原则：
 * - **no_raise**：任何策略执行失败不阻断其他策略
 * - **幂等**：同一策略重复执行不会产生重复副作用
 * - **可回滚**：技能采纳有版本管理，反模式注入可追溯
 */
import { eq, desc } from "drizzle-orm";

import { db } from "./db";
import { agentEvolutionStrategies, agentMinedSkills } from "./db/schema";
import { logEvent } from "./app-log";
import { listMinedSkills, adoptSkill, backfillAntiPatterns } from "./agent-skill-mining";
import { topFailingTools, listNegatives } from "./agent-feedback";
import { evaluateCompetence } from "./agent-competence";
import { exportFallbackTrainingPairs, recentFallbackPairs } from "./agent-adaptive-switch";
import { recordContrastExperience } from "./agent-experience-pool";
import { getPersistentState, setPersistentState } from "./agent-persistent-state";
import { KEY_LAST_CONTRAST_CONSUMED } from "./agent-evolution-strategy";
import type { EvolutionStrategy, StrategyType } from "./agent-evolution-strategy";

// ── 类型定义 ──────────────────────────────────────────────────────

/** 策略执行结果。 */
export interface StrategyExecutionResult {
  /** 策略 ID。 */
  strategyId: string;
  /** 策略类型。 */
  type: StrategyType;
  /** 执行是否成功。 */
  executed: boolean;
  /** 执行结果描述。 */
  result: string;
  /** 执行前能力评分。 */
  competenceBefore: number;
  /** 执行后能力评分（仅当有实际改动时才重评）。 */
  competenceAfter?: number;
  /** 执行时间。 */
  executedAt: number;
}

// ── 反模式自动注入 ──────────────────────────────────────────────────

/**
 * 从负样本中提取反模式并回填到相关技能。
 *
 * 对齐 EVO 的 anti_pattern 策略执行：
 * 1. 查找高频失败工具
 * 2. 从负样本中提取共性失败模式
 * 3. 回填到相关技能的 antiPatterns 字段
 *
 * 返回注入的反模式数量。
 */
function executeAntiPatternInjection(): { count: number; details: string[] } {
  const details: string[] = [];
  let count = 0;

  try {
    // 1. 查找高频失败工具
    const failing = topFailingTools(5);
    if (failing.length === 0) {
      return { count: 0, details: ["无高频失败工具"] };
    }

    // 2. 对每个高频失败工具，提取反模式
    for (const tool of failing) {
      // 从负样本中提取该工具相关的失败模式
      const negatives = listNegatives(20);
      const relevantNegatives = negatives.filter(
        (n) => n.toolName === tool.toolName || (n.comment ?? "").includes(tool.toolName),
      );

      if (relevantNegatives.length === 0) continue;

      // 提取共性失败模式（简化版：取评论/错误消息的关键模式）
      const patterns = extractAntiPatterns(
        relevantNegatives.map((n) => ({
          toolName: n.toolName ?? "unknown",
          error: n.comment ?? "",
        })),
      );

      if (patterns.length === 0) continue;

      // 3. 回填到相关技能
      for (const pattern of patterns) {
        const intent = normalizeIntentFromTool(tool.toolName);
        const ok = backfillAntiPatterns(intent, [pattern]);
        if (ok) {
          count += 1;
          details.push(`${tool.toolName}: ${pattern.slice(0, 60)}`);
        }
      }
    }

    logEvent({
      level: "info",
      source: "agent",
      event: "agent.evolution.anti_pattern_injected",
      message: `反模式自动注入完成：${count} 条`,
      detail: { count, details },
    });
  } catch (error) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.evolution.anti_pattern_injection_failed",
      message: `反模式注入失败：${error instanceof Error ? error.message : String(error)}`,
    });
  }

  return { count, details };
}

/**
 * 从负样本中提取反模式（简化版：基于错误消息的共性模式）。
 *
 * 真正的提取应该用模型做语义分析，这里用规则做快速提取：
 * - 相同错误消息出现 ≥2 次 → 提取为反模式
 * - 错误包含工具名 → 提取为"使用 X 工具时注意 Y"
 */
function extractAntiPatterns(errors: Array<{ toolName: string; error: string }>): string[] {
  const patternCount = new Map<string, number>();

  for (const { toolName, error } of errors) {
    // 跳过空错误
    if (!error || error.length < 5) continue;

    // 提取错误消息的关键部分（去掉具体参数值）
    const normalized = error
      .replace(/["'][^"']*["']/g, "[REDACTED]") // 去掉引号内的具体值
      .replace(/\d+/g, "N") // 去掉具体数字
      .slice(0, 100); // 截断

    const pattern = `${toolName}: ${normalized}`;
    patternCount.set(pattern, (patternCount.get(pattern) ?? 0) + 1);
  }

  // 只保留出现 ≥2 次的模式（去噪）
  return [...patternCount.entries()]
    .filter(([, count]) => count >= 2)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 5)
    .map(([pattern]) => pattern);
}

/** 从工具名推导意图标签（简化版）。 */
function normalizeIntentFromTool(toolName: string): string {
  // 去掉常见前缀和后缀
  return toolName
    .replace(/^(run_|execute_|call_|use_)/, "")
    .replace(/(_tool|_command|_action)$/, "")
    .toLowerCase();
}

// ── 技能采纳执行 ──────────────────────────────────────────────────

/**
 * 执行技能采纳策略。
 *
 * 采纳所有置信度达标的候选技能，返回采纳数量。
 */
function executeSkillAdoption(): { count: number; details: string[] } {
  const details: string[] = [];
  let count = 0;

  try {
    for (const skill of listMinedSkills()) {
      if (skill.adopted || skill.confidence < 0.6) continue;
      const result = adoptSkill(skill.skillId);
      if (result.ok) {
        count += 1;
        details.push(skill.skillId);
      }
    }
  } catch (error) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.evolution.skill_adoption_failed",
      message: `技能采纳执行失败：${error instanceof Error ? error.message : String(error)}`,
    });
  }

  return { count, details };
}

// ── 技能整合去重 ──────────────────────────────────────────────────

/**
 * 执行技能整合策略。
 *
 * 查找意图相似或步骤重叠的技能，合并步骤和反模式。
 * 当前实现是简化版：只合并完全同名的候选技能记录。
 *
 * 返回合并数量。
 */
function executeConsolidation(): { count: number; details: string[] } {
  const details: string[] = [];
  let count = 0;

  try {
    // 查找所有已采纳的技能
    const adopted = listMinedSkills().filter((s) => s.adopted);

    // 查找意图重叠的技能对（简化：相同 intent 前缀）
    const intentGroups = new Map<string, string[]>();
    for (const skill of adopted) {
      // 取 intent 的前缀作为分组键
      const prefix = skill.intent.split("_").slice(0, 2).join("_");
      const group = intentGroups.get(prefix) ?? [];
      group.push(skill.skillId);
      intentGroups.set(prefix, group);
    }

    // 对有多个技能的组，合并反模式
    for (const [prefix, skillIds] of intentGroups) {
      if (skillIds.length < 2) continue;

      // 收集所有反模式
      const allAntiPatterns: string[] = [];
      for (const skillId of skillIds) {
        const row = db
          .select({ antiPatterns: agentMinedSkills.antiPatterns })
          .from(agentMinedSkills)
          .where(eq(agentMinedSkills.skillId, skillId))
          .get();
        if (row?.antiPatterns) {
          try {
            const parsed = JSON.parse(row.antiPatterns) as string[];
            if (Array.isArray(parsed)) allAntiPatterns.push(...parsed);
          } catch {
            /* skip */
          }
        }
      }

      // 去重
      const unique = [...new Set(allAntiPatterns)];
      if (unique.length <= allAntiPatterns.length / 2) {
        // 只有去重效果明显时才执行合并
        for (const skillId of skillIds) {
          db.update(agentMinedSkills)
            .set({ antiPatterns: JSON.stringify(unique) })
            .where(eq(agentMinedSkills.skillId, skillId))
            .run();
        }
        count += 1;
        details.push(
          `${prefix}: ${skillIds.length} 个技能合并反模式（${allAntiPatterns.length}→${unique.length}）`,
        );
      }
    }
  } catch (error) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.evolution.consolidation_failed",
      message: `技能整合执行失败：${error instanceof Error ? error.message : String(error)}`,
    });
  }

  return { count, details };
}

// ── 兜底对技能改进提炼 ──────────────────────────────────────────────

/**
 * 从兜底对中提炼技能改进建议。
 *
 * 对齐 EVO 的 TrajectoryPool 数据闭环：
 * 本地失败→云端成功的配对数据，最直接的价值是告诉系统
 * "本地模型缺了什么步骤"。把这些差异提炼成反模式或技能改进建议，
 * 回填到相关技能中，让后续同类任务主动避开或补充。
 *
 * 返回提炼的改进建议数量。
 */
function executeFallbackSkillImprovement(): { count: number; details: string[] } {
  const details: string[] = [];
  let count = 0;

  try {
    // 导出最近的兜底对（已脱敏）
    const pairs = exportFallbackTrainingPairs(20, true);
    if (pairs.length === 0) {
      return { count: 0, details: ["无新的兜底对数据"] };
    }

    // 按意图分组
    const byIntent = new Map<
      string,
      Array<{ pairId: string; localSteps: string[]; cloudSteps: string[]; gapAnalysis: string }>
    >();
    for (const pair of pairs) {
      const group = byIntent.get(pair.intent) ?? [];
      group.push({
        pairId: pair.pairId,
        localSteps: pair.localSteps,
        cloudSteps: pair.cloudSteps,
        gapAnalysis: pair.gapAnalysis,
      });
      byIntent.set(pair.intent, group);
    }

    // 对每个意图，提炼改进建议
    for (const [intent, groupPairs] of byIntent) {
      // 收集所有云端额外步骤（本地缺失的步骤）
      const missingSteps = new Map<string, number>();
      for (const pair of groupPairs) {
        const localSet = new Set(pair.localSteps);
        for (const step of pair.cloudSteps) {
          if (!localSet.has(step)) {
            missingSteps.set(step, (missingSteps.get(step) ?? 0) + 1);
          }
        }
      }

      // 只保留出现 ≥2 次的缺失步骤（去噪）
      const significantMissing = [...missingSteps.entries()]
        .filter(([, freq]) => freq >= 2)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 5);

      if (significantMissing.length === 0) continue;

      // 构建改进建议，回填为反模式（"缺少步骤 X"）
      const suggestions = significantMissing.map(
        ([step, freq]) => `本地模型常缺步骤"${step}"（${freq}/${groupPairs.length} 次兜底）`,
      );

      const intentNorm = normalizeIntentFromTool(intent);
      const ok = backfillAntiPatterns(intentNorm, suggestions);
      if (ok) {
        count += suggestions.length;
        details.push(`${intent}: ${suggestions.length} 条改进建议`);
      }
    }

    logEvent({
      level: "info",
      source: "agent",
      event: "agent.evolution.fallback_improvement",
      message: `兜底对技能改进提炼完成：${count} 条建议`,
      detail: { count, details, pairCount: pairs.length },
    });
  } catch (error) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.evolution.fallback_improvement_failed",
      message: `兜底对改进提炼失败：${error instanceof Error ? error.message : String(error)}`,
    });
  }

  return { count, details };
}

// ── 兜底对行为对比：双方向候选编辑（对齐 Harness² Propose 的证据消费）──────────

/**
 * 从新增兜底对生成双方向候选编辑：
 *
 * ① 通用缺陷方向（invariant）：本地失败侧的错误消息（≥2 次同模式去噪）与
 *    仅出现在失败路径的步骤 → 反模式，回填同意图技能（技能不存在则跳过——
 *    没有技能可避坑，与 executeFallbackSkillImprovement 的降级语义一致）；
 * ② 领域知识方向（domain）：云端成功路径独有的额外步骤 → 经验池策略条目
 *    （经验池总是可写；注入后任务仍失败由 penalizeExperience 降权淘汰）。
 *
 * 两个方向都有兜底对行为证据支撑（本地失败 → 云端成功的真实配对），
 * 无需标准答案或评分器。规则式生成、不用模型——弱模型解读对比证据容易空泛，
 * 规则式更忠实于证据。
 *
 * 消费水位：处理完推进到本批最大 createdAt，同一批对只解读一次；
 * 执行中途异常则水位不动，下一轮重新解读（反模式 merge 去重 + 经验池
 * pattern+strategy 查重兜底，重复解读不会重复入库）。
 */
function executeBehaviorContrast(): { count: number; details: string[] } {
  const details: string[] = [];
  let antiCount = 0;
  let expCount = 0;

  try {
    const lastConsumedAt = getPersistentState(KEY_LAST_CONTRAST_CONSUMED, 0);
    const pairs = recentFallbackPairs(20).filter((p) => (p.createdAt ?? 0) > lastConsumedAt);
    if (pairs.length === 0) {
      return { count: 0, details: ["无新增兜底对"] };
    }

    // 按意图分组：同一意图的多条兜底对聚合解读
    const byIntent = new Map<string, typeof pairs>();
    for (const pair of pairs) {
      const group = byIntent.get(pair.intent) ?? [];
      group.push(pair);
      byIntent.set(pair.intent, group);
    }

    for (const [intent, group] of byIntent) {
      const pattern = normalizeIntentFromTool(intent);
      const total = group.length;

      // ① 通用缺陷：错误消息 → 反模式（extractAntiPatterns 内部 ≥2 次同模式才收）
      const errors = group
        .filter((p) => p.localError && p.localError.length >= 5)
        .map((p) => ({ toolName: pattern, error: p.localError }));
      const errorPatterns = extractAntiPatterns(errors);

      // ①' 通用缺陷：仅出现在失败路径的步骤 → 反模式
      const missedCount = new Map<string, number>();
      for (const p of group) {
        const cloudSet = new Set(p.cloudSteps);
        for (const step of p.localSteps) {
          if (!cloudSet.has(step)) missedCount.set(step, (missedCount.get(step) ?? 0) + 1);
        }
      }
      const missedPatterns = [...missedCount.entries()].map(
        ([step, freq]) => `兜底对比：步骤"${step}"仅出现在失败路径（${freq}/${total} 次）`,
      );

      const antiPatterns = [...errorPatterns, ...missedPatterns];
      if (antiPatterns.length > 0) {
        // 只回填技能里还没有的条目：backfillAntiPatterns 对"全部已存在"也会
        // 返回 true（merge 无新增也算成功），那会让同一批对的重复解读被
        // 误计为产出。先 diff，零新增就不打扰技能库。
        const existingAnti = (() => {
          try {
            const row = db
              .select({ antiPatterns: agentMinedSkills.antiPatterns })
              .from(agentMinedSkills)
              .where(eq(agentMinedSkills.skillId, `skill_${pattern}`.toLowerCase()))
              .get();
            const parsed = JSON.parse(row?.antiPatterns ?? "[]");
            return Array.isArray(parsed) ? parsed.map(String) : [];
          } catch {
            return [];
          }
        })();
        const newAnti = antiPatterns.filter((t) => !existingAnti.includes(t));
        if (newAnti.length > 0) {
          const ok = backfillAntiPatterns(pattern, newAnti);
          if (ok) {
            antiCount += newAnti.length;
            details.push(`反模式[${pattern}] ${newAnti.length} 条`);
          }
        }
        // 技能不存在时 backfillAntiPatterns 返回 false（无技能可避坑），不计数
      }

      // ② 领域知识：云端成功路径独有的额外步骤 → 经验池
      const addedCount = new Map<string, number>();
      for (const p of group) {
        const localSet = new Set(p.localSteps);
        for (const step of p.cloudSteps) {
          if (!localSet.has(step)) addedCount.set(step, (addedCount.get(step) ?? 0) + 1);
        }
      }
      const significantAdded = [...addedCount.entries()].sort((a, b) => b[1] - a[1]).slice(0, 5);
      if (significantAdded.length > 0) {
        const stepsText = significantAdded.map(([step, freq]) => `${step}(×${freq})`).join(" → ");
        const strategyText = `兜底对比证据：这类任务的成功路径会额外执行 ${stepsText}，本地常缺失这些步骤导致失败`;
        const ok = recordContrastExperience(pattern, strategyText);
        if (ok) {
          expCount += 1;
          details.push(`经验[${pattern}] 云端额外步骤 ${significantAdded.length} 项`);
        }
      }
    }

    // 推进消费水位（处理过就推进——两个方向都解读完毕，无需二刷）
    const maxCreatedAt = pairs.reduce((m, p) => Math.max(m, p.createdAt ?? 0), lastConsumedAt);
    setPersistentState(KEY_LAST_CONTRAST_CONSUMED, maxCreatedAt);

    logEvent({
      level: "info",
      source: "agent",
      event: "agent.evolution.behavior_contrast",
      message: `兜底对行为对比完成：反模式 ${antiCount} 条 + 经验 ${expCount} 条（消费 ${pairs.length} 对）`,
      detail: { pairCount: pairs.length, antiCount, expCount, details },
    });
  } catch (error) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.evolution.behavior_contrast_failed",
      message: `兜底对行为对比失败：${error instanceof Error ? error.message : String(error)}`,
    });
  }

  return { count: antiCount + expCount, details };
}

// ── 策略执行主入口 ──────────────────────────────────────────────────

/**
 * 执行一组进化策略。
 *
 * 按优先级顺序执行，每条策略独立执行（失败不阻断其他）。
 * 执行前后评估能力评分，追踪策略效果。
 *
 * 对齐 EVO 的数据飞轮闭环：策略 → 执行 → 效果评估 → 反馈到下一轮策略生成。
 */
export function executeStrategies(strategies: EvolutionStrategy[]): StrategyExecutionResult[] {
  const results: StrategyExecutionResult[] = [];
  const competenceBefore = evaluateCompetence();

  for (const strategy of strategies) {
    const result = executeSingleStrategy(strategy, competenceBefore.overall);
    results.push(result);

    // 如果策略产生了实际改动，重新评估能力
    if (result.executed) {
      const competenceAfter = evaluateCompetence();
      result.competenceAfter = competenceAfter.overall;

      // 记录策略执行结果到 DB
      try {
        db.update(agentEvolutionStrategies)
          .set({
            executed: 1,
            executionResult: result.result,
            executedAt: Date.now(),
          })
          .where(eq(agentEvolutionStrategies.strategyId, strategy.id))
          .run();
      } catch {
        /* no_raise */
      }

      logEvent({
        level: "info",
        source: "agent",
        event: "agent.evolution.strategy_executed",
        message: `策略 ${strategy.id} 执行完成：${result.result}`,
        detail: {
          strategyId: strategy.id,
          type: strategy.type,
          executed: true,
          competenceBefore: competenceBefore.overall,
          competenceAfter: competenceAfter.overall,
          delta: competenceAfter.overall - competenceBefore.overall,
        },
      });
    }
  }

  return results;
}

/**
 * 执行单条策略。
 */
function executeSingleStrategy(
  strategy: EvolutionStrategy,
  competenceBefore: number,
): StrategyExecutionResult {
  const base: StrategyExecutionResult = {
    strategyId: strategy.id,
    type: strategy.type,
    executed: false,
    result: "未执行",
    competenceBefore,
    executedAt: Date.now(),
  };

  try {
    switch (strategy.type) {
      case "anti_pattern": {
        const { count, details } = executeAntiPatternInjection();
        base.executed = count > 0;
        base.result =
          count > 0 ? `注入 ${count} 条反模式：${details.join("; ")}` : "无新的反模式可注入";
        break;
      }

      case "skill_extraction": {
        const { count, details } = executeSkillAdoption();
        base.executed = count > 0;
        base.result =
          count > 0 ? `采纳 ${count} 个技能：${details.join(", ")}` : "无达标候选技能可采纳";
        break;
      }

      case "consolidation": {
        const { count, details } = executeConsolidation();
        base.executed = count > 0;
        base.result =
          count > 0 ? `整合 ${count} 组技能：${details.join("; ")}` : "无需整合的技能组";
        break;
      }

      case "capability_expansion": {
        // 从兜底对中提炼能力差距，回填为技能改进建议
        const { count, details } = executeFallbackSkillImprovement();
        base.executed = count > 0;
        base.result =
          count > 0 ? `提炼 ${count} 条改进建议：${details.join("; ")}` : "无新的兜底对改进数据";
        break;
      }

      case "behavior_contrast": {
        // 兜底对行为对比：通用缺陷 → 反模式回填；领域知识 → 经验池
        const { count, details } = executeBehaviorContrast();
        base.executed = count > 0;
        base.result = count > 0 ? `双方向候选完成：${details.join("; ")}` : "无新增兜底对可解读";
        break;
      }

      default: {
        base.result = `未知策略类型：${strategy.type}`;
      }
    }
  } catch (error) {
    base.result = `执行失败：${error instanceof Error ? error.message : String(error)}`;
  }

  return base;
}

// ── 策略效果统计 ──────────────────────────────────────────────────

/**
 * 查询最近的策略执行效果。
 *
 * 返回每种策略类型的执行次数和平均能力变化。
 */
export function strategyEffectSummary(limit = 50): {
  totalStrategies: number;
  executedStrategies: number;
  byType: Record<string, { count: number; executed: number }>;
} {
  const safeLimit = Math.max(1, Math.min(500, Math.trunc(limit) || 50));
  try {
    const rows = db
      .select()
      .from(agentEvolutionStrategies)
      .orderBy(desc(agentEvolutionStrategies.createdAt))
      .limit(safeLimit)
      .all();

    const byType: Record<string, { count: number; executed: number }> = {};
    let totalStrategies = 0;
    let executedStrategies = 0;

    for (const row of rows) {
      const type = row.type;
      if (!byType[type]) byType[type] = { count: 0, executed: 0 };
      byType[type]!.count += 1;
      totalStrategies += 1;
      if (row.executed === 1) {
        byType[type]!.executed += 1;
        executedStrategies += 1;
      }
    }

    return { totalStrategies, executedStrategies, byType };
  } catch {
    return { totalStrategies: 0, executedStrategies: 0, byType: {} };
  }
}
