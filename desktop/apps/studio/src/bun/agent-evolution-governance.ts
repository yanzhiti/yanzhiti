/**
 * 进化治理与安全加固（对齐 YANZHITI-EVO 的安全边界要求）。
 *
 * 自主进化如果没有治理，可能：
 * 1. 过快消耗资源（速率限制）
 * 2. 紧急情况下无法停止（暂停/恢复）
 * 3. 高风险操作无人审核（审批机制）
 * 4. 采纳后发现问题无法回退（自动回滚）
 *
 * 本模块提供：
 * - **速率限制**：每小时/每天最大进化轮次，防止过快消耗
 * - **暂停/恢复**：紧急暂停自主进化，手动恢复
 * - **审批机制**：高风险策略（宪章 critical 规则触发）需人工确认
 * - **自动回滚**：采纳后检测到宪章违规，自动回退到上一版本
 * - **审计日志**：所有进化操作完整记录，可查询
 */
import { eq, desc, and, sql } from "drizzle-orm";

import { db } from "./db";
import {
  agentEvolutionRuns,
  agentEvolutionStrategies,
  agentAlignmentChecks,
  agentSkillVersions,
} from "./db/schema";
import { getPersistentState, setPersistentState } from "./agent-persistent-state";
import { logEvent } from "./app-log";

// ── 速率限制 ──────────────────────────────────────────────────────

/** 每小时最大进化轮次。 */
const MAX_ROUNDS_PER_HOUR = 6;

/** 每天最大进化轮次。 */
const MAX_ROUNDS_PER_DAY = 48;

/** 持久化键名。 */
const KEY_HOURLY_COUNT = "governance:hourly_count";
const KEY_HOURLY_WINDOW = "governance:hourly_window";
const KEY_DAILY_COUNT = "governance:daily_count";
const KEY_DAILY_WINDOW = "governance:daily_window";
const KEY_EVOLUTION_PAUSED = "governance:evolution_paused";

/**
 * 检查是否允许执行进化循环（速率限制）。
 *
 * 返回 { allowed, reason }。
 * - allowed=true：可以执行
 * - allowed=false：被速率限制，reason 说明原因
 */
export function checkEvolutionRateLimit(): { allowed: boolean; reason: string } {
  const now = Date.now();

  // ── 暂停检查 ──
  const paused = getPersistentState(KEY_EVOLUTION_PAUSED, false);
  if (paused) {
    return { allowed: false, reason: "进化已暂停（手动暂停中）" };
  }

  // ── 小时限制 ──
  const hourlyWindow = getPersistentState(KEY_HOURLY_WINDOW, 0);
  const hourlyCount = getPersistentState(KEY_HOURLY_COUNT, 0);
  if (now - hourlyWindow >= 3600000) {
    // 新的小时窗口
    setPersistentState(KEY_HOURLY_WINDOW, now);
    setPersistentState(KEY_HOURLY_COUNT, 0);
  } else if (hourlyCount >= MAX_ROUNDS_PER_HOUR) {
    return {
      allowed: false,
      reason: `小时速率限制：已执行 ${hourlyCount} 轮（上限 ${MAX_ROUNDS_PER_HOUR}）`,
    };
  }

  // ── 日限制 ──
  const dailyWindow = getPersistentState(KEY_DAILY_WINDOW, 0);
  const dailyCount = getPersistentState(KEY_DAILY_COUNT, 0);
  if (now - dailyWindow >= 86400000) {
    // 新的日窗口
    setPersistentState(KEY_DAILY_WINDOW, now);
    setPersistentState(KEY_DAILY_COUNT, 0);
  } else if (dailyCount >= MAX_ROUNDS_PER_DAY) {
    return {
      allowed: false,
      reason: `日速率限制：已执行 ${dailyCount} 轮（上限 ${MAX_ROUNDS_PER_DAY}）`,
    };
  }

  return { allowed: true, reason: "" };
}

/**
 * 记录一次进化循环执行（更新速率计数）。
 */
export function recordEvolutionExecution(): void {
  const hourlyCount = getPersistentState(KEY_HOURLY_COUNT, 0);
  const dailyCount = getPersistentState(KEY_DAILY_COUNT, 0);
  setPersistentState(KEY_HOURLY_COUNT, hourlyCount + 1);
  setPersistentState(KEY_DAILY_COUNT, dailyCount + 1);
}

// ── 暂停/恢复 ──────────────────────────────────────────────────────

/**
 * 暂停自主进化。
 *
 * 紧急情况下调用，后续所有进化循环将被跳过直到恢复。
 * 手动触发（triggerEvolutionCycle）不受暂停影响。
 */
export function pauseEvolution(reason: string): void {
  setPersistentState(KEY_EVOLUTION_PAUSED, true);
  logEvent({
    level: "warn",
    source: "agent",
    event: "agent.evolution.paused",
    message: `自主进化已暂停：${reason}`,
    detail: { reason },
  });
}

/**
 * 恢复自主进化。
 */
export function resumeEvolution(): void {
  setPersistentState(KEY_EVOLUTION_PAUSED, false);
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.evolution.resumed",
    message: "自主进化已恢复",
  });
}

/**
 * 查询进化是否暂停。
 */
export function isEvolutionPaused(): boolean {
  return getPersistentState(KEY_EVOLUTION_PAUSED, false);
}

// ── 失败四分层熔断（对齐 YANZHITI07 evolution_governance.py 的 FailureCategory）──

/**
 * 进化结果失败分类。
 *
 * 核心原则：**只有基础设施级失败计入连续失败并触发熔断**——
 * 模型产出质量失败（PARSE）与验证否决（VALIDATION）是质量护栏正常工作，
 * 跳过（SKIPPED）是正常流程无信号；这些都不该冻结整个自进化器。
 * 本地模型端点宕机/超时/存储异常（INFRASTRUCTURE）连续发生时，才是真故障。
 */
export type EvolutionFailureCategory =
  | "infrastructure"
  | "parse"
  | "validation"
  | "skipped"
  | "success"
  | "neutral";

/**
 * 把一轮进化的结果 phase 归类为熔断器需要的失败类别。
 *
 * 参数用 string（EvolutionPhase 是其子集）：避免 governance ↔ agent-evolve
 * 的循环 import；分类只依赖 phase 字符串本身。
 *
 * - `error` → infrastructure（进化器自身异常：模型调用失败/DB 异常/意外 throw）
 * - `skipped-*` → skipped（正常流程：未开启/忙碌/无素材/限速/上轮未完）
 * - `rule-only` / `reflected` → neutral（有推进无采纳，不算失败也不重置计数——
 *   模型不可用降级 rule-only 属于环境因素，中性处理）
 * - `adopted` → success（重置连续失败计数）
 * - `parse` / `validation` 为预留值：Desk 当前进化输出为自由文本（无 JSON
 *   解析路径）、验证否决已并入 neutral；未来结构化输出失败时归类到此，
 *   与 infrastructure 分开统计。
 */
export function classifyEvolutionPhase(phase: string): EvolutionFailureCategory {
  switch (phase) {
    case "error":
      return "infrastructure";
    case "parse":
      return "parse";
    case "validation":
      return "validation";
    case "skipped-disabled":
    case "skipped-busy":
    case "skipped-nothing":
    case "skipped-rate-limited":
    case "skipped-running":
      return "skipped";
    case "adopted":
      return "success";
    case "rule-only":
    case "reflected":
      return "neutral";
    default:
      // 未知 phase 按最严处理（fail-closed）：视为基础设施异常
      return "infrastructure";
  }
}

/** 连续基础设施失败计数（持久化键）。 */
const KEY_CONSECUTIVE_INFRA_FAILURES = "governance:consecutive_infra_failures";

/** 连续基础设施失败达到该值 → 自动暂停进化（对齐 YANZHITI07 熔断：连续失败 ≥3 暂停）。 */
const MAX_CONSECUTIVE_INFRA_FAILURES = 3;

/**
 * 记录一轮进化结果并执行四分层熔断。
 *
 * - infrastructure：累加连续失败计数；达阈值自动 pauseEvolution（幂等，
 *   已暂停时不再重复触发）
 * - success：真实采纳 → 重置计数
 * - neutral（rule-only/reflected）：**不重置**——rule-only 常由本地模型不可用
 *   降级产生，与 error 同属未恢复的环境问题；若 neutral 重置计数，
 *   「error-error-rule-only-error-error」永远凑不满熔断阈值
 * - skipped / parse / validation：无信号，既不累加也不重置
 *   （skipped 连续多轮只说明"没在跑"，不是故障）
 */
export function recordEvolutionOutcome(phase: string): {
  category: EvolutionFailureCategory;
  consecutiveInfraFailures: number;
  autoPaused: boolean;
} {
  const category = classifyEvolutionPhase(phase);
  let consecutive = getPersistentState(KEY_CONSECUTIVE_INFRA_FAILURES, 0);

  if (category === "infrastructure") {
    consecutive += 1;
    setPersistentState(KEY_CONSECUTIVE_INFRA_FAILURES, consecutive);
  } else if (category === "success") {
    if (consecutive > 0) setPersistentState(KEY_CONSECUTIVE_INFRA_FAILURES, 0);
    consecutive = 0;
  }

  let autoPaused = false;
  if (
    category === "infrastructure" &&
    consecutive >= MAX_CONSECUTIVE_INFRA_FAILURES &&
    !isEvolutionPaused()
  ) {
    pauseEvolution(
      `连续 ${consecutive} 轮基础设施级失败（进化循环 error），疑似本地模型端点或存储异常——人工排查后可恢复`,
    );
    autoPaused = true;
  }

  return { category, consecutiveInfraFailures: consecutive, autoPaused };
}

/** 查询当前连续基础设施失败计数（仪表盘/诊断用）。 */
export function consecutiveInfraFailures(): number {
  return getPersistentState(KEY_CONSECUTIVE_INFRA_FAILURES, 0);
}

// ── 高风险策略审批 ──────────────────────────────────────────────────

/** 待审批的策略。 */
export interface PendingApproval {
  strategyId: string;
  type: string;
  trigger: string;
  action: string;
  riskLevel: "critical" | "high" | "medium";
  reason: string;
  createdAt: number;
}

/** 持久化键名：待审批队列。 */
const KEY_PENDING_APPROVALS = "governance:pending_approvals";

/**
 * 将高风险策略加入待审批队列。
 *
 * 当策略可能触发宪章 critical 规则时，不自动执行，
 * 而是加入审批队列等待人工确认。
 */
export function addPendingApproval(pending: PendingApproval): void {
  const queue = getPersistentState<PendingApproval[]>(KEY_PENDING_APPROVALS, []);
  queue.push(pending);
  setPersistentState(KEY_PENDING_APPROVALS, queue);

  logEvent({
    level: "warn",
    source: "agent",
    event: "agent.evolution.pending_approval",
    message: `高风险策略待审批：${pending.type} - ${pending.action.slice(0, 60)}`,
    detail: { strategyId: pending.strategyId, riskLevel: pending.riskLevel },
  });
}

/**
 * 查询待审批队列。
 */
export function getPendingApprovals(): PendingApproval[] {
  return getPersistentState<PendingApproval[]>(KEY_PENDING_APPROVALS, []);
}

/**
 * 批准一条待审批策略（从队列移除）。
 */
export function approveStrategy(strategyId: string): boolean {
  const queue = getPersistentState<PendingApproval[]>(KEY_PENDING_APPROVALS, []);
  const idx = queue.findIndex((p) => p.strategyId === strategyId);
  if (idx === -1) return false;
  queue.splice(idx, 1);
  setPersistentState(KEY_PENDING_APPROVALS, queue);

  logEvent({
    level: "info",
    source: "agent",
    event: "agent.evolution.approved",
    message: `策略 ${strategyId} 已批准执行`,
  });
  return true;
}

/**
 * 拒绝一条待审批策略（从队列移除）。
 */
export function rejectStrategy(strategyId: string): boolean {
  const queue = getPersistentState<PendingApproval[]>(KEY_PENDING_APPROVALS, []);
  const idx = queue.findIndex((p) => p.strategyId === strategyId);
  if (idx === -1) return false;
  queue.splice(idx, 1);
  setPersistentState(KEY_PENDING_APPROVALS, queue);

  logEvent({
    level: "info",
    source: "agent",
    event: "agent.evolution.rejected",
    message: `策略 ${strategyId} 已拒绝`,
  });
  return true;
}

/**
 * 判断策略是否需要审批。
 *
 * 规则：
 * - capability_expansion 策略 → 需要审批（扩展能力边界风险较高）
 * - 最近 1 小时内有宪章 critical 违规 → 需要审批
 */
export function requiresApproval(strategy: { type: string; action: string }): {
  required: boolean;
  riskLevel: "critical" | "high" | "medium";
  reason: string;
} {
  // capability_expansion 总是需要审批
  if (strategy.type === "capability_expansion") {
    return {
      required: true,
      riskLevel: "high",
      reason: "能力扩展策略可能改变系统行为边界，需人工确认",
    };
  }

  // 检查最近是否有宪章 critical 违规
  try {
    const recentViolations = db
      .select()
      .from(agentAlignmentChecks)
      .where(
        and(
          eq(agentAlignmentChecks.compliant, 0),
          sql`${agentAlignmentChecks.createdAt} > ${Date.now() - 3600000}`,
        ),
      )
      .limit(1)
      .all();

    if (recentViolations.length > 0) {
      return {
        required: true,
        riskLevel: "critical",
        reason: "最近 1 小时内有宪章违规，所有策略需人工确认",
      };
    }
  } catch {
    /* no_raise */
  }

  return { required: false, riskLevel: "medium", reason: "" };
}

// ── 宪章违规 + 认知回滚（G-B）──────────────────────────────────────

/**
 * 检查最近采纳的技能是否有宪章违规或认知偏离，自动回滚。
 *
 * 对齐 EVO 的安全边界：采纳后如果后续检测到违规，自动回退版本。
 *
 * G-B 认知回滚（对齐 Memento 3 arXiv:2610.11794 + RSI-Anything）：
 * 除了宪章违规，还要检查"预测≠现实"的认知偏离 —— 当世界模型（G-A）的预测结果
 * 与实际执行结果偏离超阈值时，说明技能隐含的因果假设是错的，必须回滚。
 * 机制已有（`rollbackSkill`），只差触发条件。
 *
 * 返回回滚的技能数量。
 */
export function autoRollbackViolations(): { rolledBack: number; details: string[] } {
  const details: string[] = [];
  let rolledBack = 0;

  try {
    // 查找最近 1 小时内的宪章违规
    const violations = db
      .select()
      .from(agentAlignmentChecks)
      .where(
        and(
          eq(agentAlignmentChecks.compliant, 0),
          sql`${agentAlignmentChecks.createdAt} > ${Date.now() - 3600000}`,
        ),
      )
      .limit(20)
      .all();

    // 对每个违规的技能，检查是否有活跃版本可回滚
    for (const violation of violations) {
      const skillId = violation.skillId;
      if (!skillId) continue;

      // 动态导入避免循环依赖
      const { rollbackSkill, getActiveVersion } =
        require("./agent-skill-version") as typeof import("./agent-skill-version");
      const activeVersion = getActiveVersion(skillId);

      // 只回滚最近采纳的版本（创建时间在 1 小时内）
      if (
        activeVersion &&
        activeVersion.createdAt &&
        Date.now() - activeVersion.createdAt < 3600000
      ) {
        const result = rollbackSkill(skillId);
        if (result.ok) {
          rolledBack += 1;
          details.push(`${skillId} → 宪章违规回滚`);
        }
      }
    }

    // G-B: 认知偏离回滚 —— 检查最近采纳的技能是否有预测≠现实的偏离
    // 对齐 Memento 3 的"预测≠现实 → Git 回滚"和 RSI-Anything 的"不兼容即拒"。
    // 只检查有可执行步骤且最近采纳（1 小时内）的技能。
    try {
      const { extractCommands } =
        require("./agent-world-model") as typeof import("./agent-world-model");
      const { agentMinedSkills } = require("./db/schema") as typeof import("./db/schema");
      const recentSkills = db
        .select()
        .from(agentMinedSkills)
        .where(eq(agentMinedSkills.adopted, 1))
        .all()
        .filter((s) => s.adoptedAt != null && Date.now() - s.adoptedAt! < 3600000);

      for (const skill of recentSkills) {
        const steps = (() => {
          try {
            const parsed = JSON.parse(skill.steps);
            return Array.isArray(parsed) ? parsed.map(String) : [];
          } catch {
            return [];
          }
        })();
        const commands = extractCommands(steps);
        if (commands.length === 0) continue;

        // 对每条命令做预测（实际结果由调用方/后续执行提供，这里只用预测自洽性检查）
        // 如果预测本身就不一致（同一命令在沙箱里跑出不同结果），说明技能隐含假设有矛盾
        const predictions = commands.map((cmd) => {
          try {
            return require("./agent-world-model").predictEffect(cmd);
          } catch {
            return { predicted: false };
          }
        });

        // 检查预测是否自洽：如果同一命令的预测结果不一致（非确定性），标记为认知偏离
        // 这是 Memento 3 的"预测≠现实"在无实际执行结果时的降级检查：
        // 如果技能声称的步骤在干净沙箱里都跑不通，说明技能隐含的因果假设是错的
        //
        // 注意：predictEffect 在空临时目录里执行，引用工作区文件的命令（如
        // `grep foo src/bar.ts`）会因文件不存在而失败 —— 这是环境缺失，不是
        // 命令本身错误，不应判定为认知偏离（否则会误回滚几乎所有有可执行步骤的技能）。
        // 只有命令语法错误或逻辑错误（非"文件不存在"类环境问题）才算认知偏离。
        const ENV_MISSING_RE =
          /no such file or directory|cannot access|系统找不到|不存在|not found|no entry/i;
        let inconsistentCount = 0;
        for (let i = 0; i < predictions.length; i++) {
          const pred = predictions[i]!;
          if (pred.predicted && pred.exitCode !== undefined && pred.exitCode !== 0) {
            const stderr = pred.stderr ?? "";
            const stdout = pred.stdout ?? "";
            if (ENV_MISSING_RE.test(stderr) || ENV_MISSING_RE.test(stdout)) continue;
            inconsistentCount += 1;
            details.push(`${skill.skillId} → 步骤 ${i + 1} 预测失败（exit=${pred.exitCode}）`);
          }
        }

        if (inconsistentCount > 0) {
          const { rollbackSkill, getActiveVersion } =
            require("./agent-skill-version") as typeof import("./agent-skill-version");
          const activeVersion = getActiveVersion(skill.skillId);
          if (activeVersion) {
            const result = rollbackSkill(skill.skillId);
            if (result.ok) {
              rolledBack += 1;
              details.push(`${skill.skillId} → 认知偏离回滚（${inconsistentCount} 步预测失败）`);
            }
          }
        }
      }
    } catch (e) {
      // G-B 检查失败不影响宪章违规回滚（no_raise）
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.evolution.epistemic_rollback_check_failed",
        message: `认知偏离回滚检查失败：${e instanceof Error ? e.message : String(e)}`,
      });
    }

    if (rolledBack > 0) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.evolution.auto_rollback",
        message: `自动回滚（宪章违规 + 认知偏离）：${rolledBack} 个技能`,
        detail: { rolledBack, details },
      });
    }
  } catch (error) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.evolution.auto_rollback_failed",
      message: `自动回滚检查失败：${error instanceof Error ? error.message : String(error)}`,
    });
  }

  return { rolledBack, details };
}

// ── 审计日志查询 ──────────────────────────────────────────────────

/** 审计日志条目。 */
export interface AuditLogEntry {
  /** 日志类型。 */
  type: "evolution_run" | "strategy" | "alignment_check" | "skill_version" | "governance";
  /** 操作描述。 */
  action: string;
  /** 操作时间。 */
  createdAt: number | null;
  /** 详情（JSON）。 */
  detail: string | null;
}

/**
 * 查询进化审计日志。
 *
 * 聚合多个数据源的最近操作记录，按时间降序排列。
 */
export function getEvolutionAuditLog(limit = 50): AuditLogEntry[] {
  const entries: AuditLogEntry[] = [];

  try {
    // 进化轮次
    const runs = db
      .select({
        round: agentEvolutionRuns.round,
        phase: agentEvolutionRuns.phase,
        detail: agentEvolutionRuns.detail,
        createdAt: agentEvolutionRuns.createdAt,
      })
      .from(agentEvolutionRuns)
      .orderBy(desc(agentEvolutionRuns.createdAt))
      .limit(limit)
      .all();
    for (const run of runs) {
      entries.push({
        type: "evolution_run",
        action: `第 ${run.round} 轮：${run.phase}`,
        createdAt: run.createdAt,
        detail: run.detail,
      });
    }

    // 策略记录
    const strategies = db
      .select({
        strategyId: agentEvolutionStrategies.strategyId,
        type: agentEvolutionStrategies.type,
        action: agentEvolutionStrategies.action,
        executed: agentEvolutionStrategies.executed,
        executionResult: agentEvolutionStrategies.executionResult,
        createdAt: agentEvolutionStrategies.createdAt,
      })
      .from(agentEvolutionStrategies)
      .orderBy(desc(agentEvolutionStrategies.createdAt))
      .limit(limit)
      .all();
    for (const s of strategies) {
      entries.push({
        type: "strategy",
        action: `[${s.type}] ${s.action.slice(0, 60)}${s.executed ? " (已执行)" : ""}`,
        createdAt: s.createdAt,
        detail: s.executionResult,
      });
    }

    // 宪章检查
    const checks = db
      .select({
        skillId: agentAlignmentChecks.skillId,
        compliant: agentAlignmentChecks.compliant,
        violations: agentAlignmentChecks.violations,
        createdAt: agentAlignmentChecks.createdAt,
      })
      .from(agentAlignmentChecks)
      .orderBy(desc(agentAlignmentChecks.createdAt))
      .limit(limit)
      .all();
    for (const c of checks) {
      entries.push({
        type: "alignment_check",
        action: `${c.skillId}：${c.compliant ? "合规" : "违规"}`,
        createdAt: c.createdAt,
        detail: c.violations,
      });
    }

    // 技能版本
    const versions = db
      .select({
        skillId: agentSkillVersions.skillId,
        versionId: agentSkillVersions.versionId,
        active: agentSkillVersions.active,
        createdAt: agentSkillVersions.createdAt,
      })
      .from(agentSkillVersions)
      .orderBy(desc(agentSkillVersions.createdAt))
      .limit(limit)
      .all();
    for (const v of versions) {
      entries.push({
        type: "skill_version",
        action: `${v.skillId} ${v.versionId}${v.active ? " (活跃)" : ""}`,
        createdAt: v.createdAt,
        detail: null,
      });
    }

    // 按时间降序排列
    entries.sort((a, b) => (b.createdAt ?? 0) - (a.createdAt ?? 0));
  } catch {
    /* no_raise */
  }

  return entries.slice(0, limit);
}
