/**
 * 大小模型自适应切换器（对齐 YANZHITI-EVO 的 AdaptiveSwitch）。
 *
 * 核心逻辑：
 * 1. 本地模型先尝试执行，每步自我反思
 * 2. confidence >= threshold → 返回本地结果
 * 3. confidence < threshold → 切换云端大模型，记录兜底对
 *
 * 与 EVO 规划书的差异：
 * - EVO 是 Python + vLLM + 自定义推理管线，这里嵌入 DESK 现有的
 *   `SERVER_MODE` + `getChatBaseUrl()` 体系，不另起炉灶。
 * - EVO 的 confidence 由模型自评，这里用反馈闭环的历史数据做
 *   **统计置信度**（近期工具成功率 + 用户评分 + 失败模式密度），
 *   因为本地小模型的自评不可靠（它不知道自己不知道什么）。
 * - 兜底对的记录复用 `agentTrajectories` 表（加 `fallbackPairId` 字段），
 *   不新建表，保持与技能提炼的数据流一致。
 *
 * 三条硬规矩（照搬 EVO 规划书）：
 * 1. **只用本地模型做统计评估**。绝不把运行轨迹发到云端做 confidence 打分。
 * 2. **默认关闭**。开关 `ADAPTIVE_SWITCH_MODE` 缺省 `off` —— 自动切换
 *    会产生额外云端调用费用，必须由用户显式开启。
 * 3. **不阻塞正常对话**。切换失败（云端不可用 / 超时）时安静降级回本地，
 *    绝不让用户等在那里。
 */
import { desc, eq, and, sql } from "drizzle-orm";

import { db } from "./db";
import { agentTrajectories } from "./db/schema";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { getPersistentState, setPersistentState } from "./agent-persistent-state";
import { feedbackStats, topFailingTools } from "./agent-feedback";
import { estimateConfidenceML } from "./adaptive-confidence-detector";
import { getConfidenceThreshold } from "./confidence-threshold-detector";
import { getLowConfidenceStreakThreshold } from "./low-confidence-streak-detector";
import { getFallbackCooldownMs } from "./fallback-cooldown-detector";

// ---------------------------------------------------------------------------
// 类型
// ---------------------------------------------------------------------------

export type SwitchDecision = "local" | "fallback" | "cloud_only";

export interface ConfidenceScore {
  /** 综合置信度 0..1。 */
  score: number;
  /** 工具成功率分量。 */
  toolSuccessRate: number;
  /** 用户评分分量。 */
  userRatingRate: number;
  /** 失败模式密度分量（越低越好，0 = 无集中失败模式）。 */
  failureDensity: number;
  /** 评估用了多少条反馈数据。 */
  sampleSize: number;
}

export interface FallbackPair {
  /** 本地执行失败的轨迹 id。 */
  localTrajectoryId: number;
  /** 兜底执行成功的轨迹 id。 */
  cloudTrajectoryId: number;
  /** 本地失败原因摘要。 */
  localError: string;
  /** 兜底方案的步骤摘要。 */
  cloudSteps: string;
  /** 差异分析（供微调用）。 */
  gapAnalysis: string;
  createdAt: number;
}

export interface AdaptiveSwitchResult {
  decision: SwitchDecision;
  confidence: ConfidenceScore;
  /** 实际使用的模型模式。 */
  usedMode: "local" | "remote";
  /** 是否产生了兜底对。 */
  fallbackRecorded: boolean;
}

// ---------------------------------------------------------------------------
// 参数
// ---------------------------------------------------------------------------

/** 置信度阈值：低于此值触发云端兜底。EVO 规划书默认 0.35。 */
export const CONFIDENCE_THRESHOLD = 0.35;

/** 评估窗口：只看最近 N 条反馈（太老的不能代表当前状态）。 */
export const EVAL_WINDOW = 100;

/** 失败模式密度阈值：同一工具失败占比超过此值时拉低置信度。 */
export const FAILURE_DENSITY_PENALTY = 0.3;

/** 兜底对记录的最小间隔（ms）：避免同一会话短时间重复记录。 */
export const FALLBACK_COOLDOWN_MS = 60_000;

/** 连续低置信度计数阈值：连续 N 次 < threshold 触发进化。 */
export const LOW_CONFIDENCE_STREAK = 5;

// ---------------------------------------------------------------------------
// 置信度评估
// ---------------------------------------------------------------------------

/**
 * 基于反馈历史计算本地模型的综合置信度。
 *
 * 使用逻辑回归模型（8 特征，94.50% 准确率）替代硬编码加权：
 * - tool_success_rate / user_rating_rate / failure_density / sample_size_norm
 * - 交互特征：tool_x_rating / failure_x_sample / has_enough_samples / one_minus_failure
 *
 * 模型权重内嵌在 adaptive-confidence-detector.ts，零依赖零加载。
 * 训练脚本: scripts/silence-detector/train_adaptive_confidence_model.py
 */
export function estimateConfidence(): ConfidenceScore {
  try {
    const stats = feedbackStats();
    const sampleSize = stats.total;

    // 样本太少：无法评估，返回中性置信度（不触发也不阻止切换）
    if (sampleSize < 5) {
      return {
        score: 0.5,
        toolSuccessRate: 0.5,
        userRatingRate: 0.5,
        failureDensity: 0,
        sampleSize,
      };
    }

    // 工具成功率：成功 / (成功 + 失败)。只用 kind='tool' 的事件（stats.toolTotal），
    // 不能用 total 减项重算 —— 那会把 correction 修正事件也算进分母，让成功率虚高
    // （置信度偏高 → 该兜底时不兜底），与 agent-competence.ts 的口径保持一致。
    const toolSuccessRate =
      stats.toolTotal > 0 ? Math.max(0, 1 - stats.toolFailures / stats.toolTotal) : 0.5;

    // 用户评分率：高分(3+) / 总评分
    const userRatingRate =
      stats.userRatings > 0 ? Math.max(0, 1 - stats.userNegative / stats.userRatings) : 0.5;

    // 失败密度：最失败的工具占总失败的比例（0 = 无集中模式，1 = 全是一种错）
    const failing = topFailingTools(3);
    const topFailureCount = failing.length > 0 ? failing[0]!.failures : 0;
    const failureDensity = stats.toolFailures > 0 ? topFailureCount / stats.toolFailures : 0;

    // ML 置信度（逻辑回归 8 特征，替代硬编码 0.4/0.35/0.25 加权）
    // 加入交互特征捕捉非线性关系：tool_x_rating / failure_x_sample / has_enough_samples
    const ml = estimateConfidenceML(toolSuccessRate, userRatingRate, failureDensity, sampleSize);
    const score = ml.score;

    return { score, toolSuccessRate, userRatingRate, failureDensity, sampleSize };
  } catch {
    // 评估失败不阻断：返回中性置信度
    return {
      score: 0.5,
      toolSuccessRate: 0.5,
      userRatingRate: 0.5,
      failureDensity: 0,
      sampleSize: 0,
    };
  }
}

// ---------------------------------------------------------------------------
// 切换决策
// ---------------------------------------------------------------------------

/**
 * 判定是否需要切换到云端。
 *
 * 决策逻辑：
 * - `off`：关闭，永远本地
 * - `auto`：自动，confidence < threshold 时切云端
 * - `cloud_only`：强制云端（用户手动切走时）
 */
export function shouldFallback(confidence?: ConfidenceScore): SwitchDecision {
  const mode = getSetting("ADAPTIVE_SWITCH_MODE");
  if (mode === "cloud_only") return "cloud_only";
  if (mode !== "auto") return "local"; // off 或未设置

  // 用户当前已手动选了云端：尊重用户选择
  if (getSetting("SERVER_MODE") === "remote") return "cloud_only";

  const score = confidence ?? estimateConfidence();
  return score.score < getConfidenceThreshold() ? "fallback" : "local";
}

// ---------------------------------------------------------------------------
// 兜底对记录
// ---------------------------------------------------------------------------

/** 持久化状态键名。 */
const KEY_LAST_FALLBACK_AT = "adaptive_switch:lastFallbackAt";
const KEY_LOW_CONFIDENCE_STREAK = "adaptive_switch:lowConfidenceStreak";
const KEY_TRAINING_LAST_EXPORT_AT = "training:last_export_at";
const KEY_TRAINING_LAST_EXPORT_MAX_CREATED_AT = "training:last_export_max_created_at";

/**
 * 记录一条兜底对（本地失败 → 云端正确的配对数据）。
 *
 * 这是微调的核心素材：小模型在什么场景下失败、大模型怎么做的，
 * 这对数据让 SDFT 自蒸馏能教小模型"遇到这类问题时应该怎么做"。
 *
 * 当前实现：在 `agentTrajectories` 表中记录两条轨迹（一条 local ok=0，
 * 一条 cloud ok=1），通过 `fallbackPairId` 关联。不新建表。
 */
export function recordFallbackPair(input: {
  intent: string;
  intentText: string;
  localSteps: string[];
  localError: string;
  cloudSteps: string[];
  conversationId?: number;
}): { pairId: string; localId: number; cloudId: number } | null {
  // 冷却：避免短时间重复记录
  const now = Date.now();
  const lastFallbackAt = getPersistentState(KEY_LAST_FALLBACK_AT, 0);
  if (now - lastFallbackAt < getFallbackCooldownMs()) return null;

  try {
    const pairId = `fb_${now}_${Math.random().toString(36).slice(2, 8)}`;

    // 本地失败轨迹
    const local = db
      .insert(agentTrajectories)
      .values({
        intent: input.intent,
        intentText: input.intentText,
        steps: JSON.stringify(input.localSteps),
        ok: 0,
        error: input.localError.slice(0, 500),
        conversationId: input.conversationId ?? null,
        fallbackPairId: pairId,
        fallbackRole: "local_fail",
      })
      .returning({ id: agentTrajectories.id })
      .get();

    // 云端成功轨迹
    const cloud = db
      .insert(agentTrajectories)
      .values({
        intent: input.intent,
        intentText: input.intentText,
        steps: JSON.stringify(input.cloudSteps),
        ok: 1,
        conversationId: input.conversationId ?? null,
        fallbackPairId: pairId,
        fallbackRole: "cloud_success",
      })
      .returning({ id: agentTrajectories.id })
      .get();

    setPersistentState(KEY_LAST_FALLBACK_AT, now);

    logEvent({
      level: "info",
      source: "agent",
      event: "agent.adaptive_switch.fallback_pair",
      message: `兜底对已记录：intent=${input.intent}, pairId=${pairId}`,
      detail: { pairId, intent: input.intent },
    });

    return { pairId, localId: local.id, cloudId: cloud.id };
  } catch (error) {
    // 记录失败不阻断
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.adaptive_switch.fallback_pair_failed",
      message: `兜底对记录失败：${error instanceof Error ? error.message : String(error)}`,
    });
    return null;
  }
}

// ---------------------------------------------------------------------------
// 兜底对查询
// ---------------------------------------------------------------------------

/** 查询兜底对数量（触发微调的判据之一）。 */
export function fallbackPairCount(): number {
  try {
    const row = db
      .select({ count: sql<number>`count(distinct ${agentTrajectories.fallbackPairId})` })
      .from(agentTrajectories)
      .where(sql`${agentTrajectories.fallbackPairId} IS NOT NULL`)
      .get();
    return row?.count ?? 0;
  } catch {
    return 0;
  }
}

/** 查询未消费的兜底对数量（用于 getDistillState，避免加载全量数据只为计数）。 */
export function unconsumedFallbackPairCount(): number {
  try {
    const lastExportAt = getPersistentState(KEY_TRAINING_LAST_EXPORT_AT, 0);
    const conditions = [
      sql`${agentTrajectories.fallbackPairId} IS NOT NULL`,
      eq(agentTrajectories.fallbackRole, "cloud_success"),
    ];
    if (lastExportAt > 0) {
      conditions.push(sql`${agentTrajectories.createdAt} > ${lastExportAt}`);
    }
    const row = db
      .select({ count: sql<number>`count(distinct ${agentTrajectories.fallbackPairId})` })
      .from(agentTrajectories)
      .where(and(...conditions))
      .get();
    return row?.count ?? 0;
  } catch {
    return 0;
  }
}

/**
 * 查询某时间点之后新增的兜底对数量。
 *
 * 进化侧（behavior_contrast 策略）的消费判据：与 distill 的训练导出标记
 * （KEY_TRAINING_LAST_EXPORT_AT）完全独立、互不干扰——同一个兜底对可以先被
 * 行为对比消费、再被训练导出消费，两条链路各有各的"已处理"水位。
 */
export function fallbackPairsSince(sinceTs: number): number {
  try {
    const conditions = [sql`${agentTrajectories.fallbackPairId} IS NOT NULL`];
    if (sinceTs > 0) {
      conditions.push(sql`${agentTrajectories.createdAt} > ${sinceTs}`);
    }
    const row = db
      .select({ count: sql<number>`count(distinct ${agentTrajectories.fallbackPairId})` })
      .from(agentTrajectories)
      .where(and(...conditions))
      .get();
    return row?.count ?? 0;
  } catch {
    return 0;
  }
}

/**
 * 查询最近的兜底对（供自进化反思与策略生成消费）。
 *
 * 返回完整配对：localSteps / localError / cloudSteps / gapAnalysis，
 * 已脱敏（对齐 exportFallbackTrainingPairs 的数据安全要求）。
 *
 * 实现：直接委托 exportFallbackTrainingPairs —— 完整配对（关联 local_fail 侧）、
 * analyzeGap 真实差异、统一脱敏都在那一条路径上，避免两处实现漂移。
 * 历史教训：旧实现只查 cloud_success 侧、localSteps 恒为空、localError 恒为空串
 * （"需要关联查询，简化处理"），调用方只能 analyzeGap([], cloudSteps)——把所有
 * 云端步骤误判为"本地缺失"，差异分析全失真，策略生成吃到的是假证据。
 */
export function recentFallbackPairs(limit = 20): {
  pairId: string;
  intent: string;
  /** 本地失败侧的步骤序列。 */
  localSteps: string[];
  /** 本地失败侧的错误信息（已脱敏）。 */
  localError: string;
  /** 云端成功侧的步骤序列。 */
  cloudSteps: string[];
  /** 基于真实两侧步骤的差异分析（已脱敏）。 */
  gapAnalysis: string;
  createdAt: number | null;
}[] {
  return exportFallbackTrainingPairs(limit).map((p) => ({
    pairId: p.pairId,
    intent: p.intent,
    localSteps: p.localSteps,
    localError: p.localError,
    cloudSteps: p.cloudSteps,
    gapAnalysis: p.gapAnalysis,
    createdAt: p.createdAt,
  }));
}

// ---------------------------------------------------------------------------
// 数据脱敏（对齐 EVO 的数据安全要求）
// ---------------------------------------------------------------------------

/** 需要从训练数据中清除的敏感模式。 */
const SANITIZE_PATTERNS: Array<{ pattern: RegExp; replacement: string }> = [
  // 凭据类：API key、token、password、secret
  {
    pattern:
      /(?:api[_-]?key|token|password|secret|auth|bearer|credential)\s*[:=]\s*["']?[^\s"',;}{\]]+/gi,
    replacement: "[REDACTED_CREDENTIAL]",
  },
  // 路径类：绝对路径（Windows / Unix）
  {
    pattern: /(?:[A-Z]:[\\/]|\/(?:home|usr|var|tmp|etc|opt|root)\/)[^\s"'`,;}\]]+/gi,
    replacement: "[REDACTED_PATH]",
  },
  // URL 中的查询参数可能含 token
  { pattern: /([?&](?:token|key|secret|password|auth)=)[^&\s]+/gi, replacement: "$1[REDACTED]" },
  // 邮箱
  { pattern: /[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/g, replacement: "[REDACTED_EMAIL]" },
  // IP 地址
  { pattern: /\b(?:\d{1,3}\.){3}\d{1,3}\b/g, replacement: "[REDACTED_IP]" },
];

/**
 * 脱敏单条训练数据。
 *
 * 对齐 EVO 的数据安全要求：导出微调数据前必须清除
 * 凭据、路径、邮箱、IP 等敏感信息，防止泄露到训练管线。
 */
export function sanitizeFallbackPair(pair: FallbackTrainingPair): FallbackTrainingPair {
  const sanitize = (text: string): string => {
    let result = text;
    for (const { pattern, replacement } of SANITIZE_PATTERNS) {
      result = result.replace(pattern, replacement);
    }
    return result;
  };

  const sanitizeArray = (arr: string[]): string[] => arr.map(sanitize);

  return {
    pairId: pair.pairId,
    intent: sanitize(pair.intent),
    intentText: sanitize(pair.intentText),
    localSteps: sanitizeArray(pair.localSteps),
    localError: sanitize(pair.localError),
    cloudSteps: sanitizeArray(pair.cloudSteps),
    gapAnalysis: sanitize(pair.gapAnalysis),
    createdAt: pair.createdAt,
  };
}

// ---------------------------------------------------------------------------
// 微调数据导出（对齐 EVO TrajectoryPool.get_training_batch）
// ---------------------------------------------------------------------------

/** 一条微调就绪的兜底对数据。 */
export interface FallbackTrainingPair {
  /** 兜底对 ID。 */
  pairId: string;
  /** 意图标签。 */
  intent: string;
  /** 意图原文。 */
  intentText: string;
  /** 本地模型失败的步骤。 */
  localSteps: string[];
  /** 本地模型的错误信息。 */
  localError: string;
  /** 云端模型成功的步骤。 */
  cloudSteps: string[];
  /** 步骤差异分析。 */
  gapAnalysis: string;
  /** 记录时间。 */
  createdAt: number | null;
}

/**
 * 导出兜底对为微调就绪格式。
 *
 * 对齐 EVO 的 TrajectoryPool.get_training_batch()：
 * - 每条数据包含 (local_fail, cloud_success) 配对
 * - 附带步骤差异分析（gapAnalysis），可直接用于 SDFT 数据标注
 * - 按 createdAt 降序，取最近 maxSize 条
 * - 自动脱敏（清除凭据、路径、邮箱、IP 等敏感信息）
 * - 可选 onlyUnconsumed=true 只导出未消费的数据，导出后标记为已消费
 *
 * 用途：
 * 1. 导出为 JSONL 供外部微调管线消费
 * 2. 喂给自蒸馏引擎做 SDFT 训练数据
 * 3. 人工审核兜底对质量
 */
export function exportFallbackTrainingPairs(
  maxSize = 100,
  onlyUnconsumed = false,
): FallbackTrainingPair[] {
  try {
    // 如果只导出未消费数据，按上次导出时间过滤
    const lastExportAt = onlyUnconsumed ? getPersistentState(KEY_TRAINING_LAST_EXPORT_AT, 0) : 0;

    // 先取所有云端成功记录
    const conditions = [
      sql`${agentTrajectories.fallbackPairId} IS NOT NULL`,
      eq(agentTrajectories.fallbackRole, "cloud_success"),
    ];
    if (onlyUnconsumed && lastExportAt > 0) {
      conditions.push(sql`${agentTrajectories.createdAt} > ${lastExportAt}`);
    }

    const cloudRows = db
      .select({
        pairId: agentTrajectories.fallbackPairId,
        intent: agentTrajectories.intent,
        intentText: agentTrajectories.intentText,
        cloudSteps: agentTrajectories.steps,
        createdAt: agentTrajectories.createdAt,
      })
      .from(agentTrajectories)
      .where(and(...conditions))
      .orderBy(desc(agentTrajectories.createdAt))
      .limit(maxSize)
      .all();

    // 对每条云端记录，查找对应的本地失败记录
    const results = cloudRows.map((cloud) => {
      const localRow = db
        .select({
          steps: agentTrajectories.steps,
          error: agentTrajectories.error,
        })
        .from(agentTrajectories)
        .where(
          and(
            eq(agentTrajectories.fallbackPairId, cloud.pairId!),
            eq(agentTrajectories.fallbackRole, "local_fail"),
          ),
        )
        .get();

      const localSteps = (() => {
        try {
          const parsed = JSON.parse(localRow?.steps ?? "[]");
          return Array.isArray(parsed) ? parsed.map(String) : [];
        } catch {
          return [];
        }
      })();

      const cloudSteps = (() => {
        try {
          const parsed = JSON.parse(cloud.cloudSteps ?? "[]");
          return Array.isArray(parsed) ? parsed.map(String) : [];
        } catch {
          return [];
        }
      })();

      return sanitizeFallbackPair({
        pairId: cloud.pairId!,
        intent: cloud.intent,
        intentText: cloud.intentText ?? "",
        localSteps,
        localError: localRow?.error ?? "",
        cloudSteps,
        gapAnalysis: analyzeGap(localSteps, cloudSteps),
        createdAt: cloud.createdAt,
      });
    });

    // 注意：不在此处标记为已消费，也不记录 maxCreatedAt。
    // 多个调用方（distill / executor / dashboard）都用 onlyUnconsumed=true，
    // 在此处记录 maxCreatedAt 会导致小 maxSize 调用覆盖大 maxSize 调用的值，
    // markTrainingPairsConsumed 会用较小的值标记，部分训练对未标记 → 下次重复导出。
    // maxCreatedAt 的记录由 agent-distill-cascade.ts 的 exportTrainingData 在导出后单独调
    // recordExportMaxCreatedAt()，只有 distill 路径才记录。
    return results;
  } catch {
    return [];
  }
}

/**
 * 标记训练对为已消费：记录本次导出时间。
 *
 * 供 agent-distill-cascade.ts 在训练进程**成功退出**后调用。
 * 不能在导出时就标记——训练可能失败，失败后这些对应能再次导出。
 *
 * 用导出数据中的最大 createdAt 而非 Date.now()：训练成功前新产生的
 * 兜底对未被导出也未被训练，用 Date.now() 会把它们误标为已消费。
 */
export function markTrainingPairsConsumed(): void {
  const maxCreatedAt = getPersistentState(KEY_TRAINING_LAST_EXPORT_MAX_CREATED_AT, 0);
  setPersistentState(KEY_TRAINING_LAST_EXPORT_AT, maxCreatedAt > 0 ? maxCreatedAt : Date.now());
}

/**
 * 记录本次导出数据中的最大 createdAt，供 markTrainingPairsConsumed 精确标记。
 *
 * 只有 distill 路径（exportTrainingData）应调用此函数——其他调用方
 * （executor / dashboard / RPC）只读不写，避免小 maxSize 覆盖大 maxSize 的值。
 */
export function recordExportMaxCreatedAt(pairs: FallbackTrainingPair[]): void {
  if (pairs.length === 0) return;
  const maxCreatedAt = pairs.reduce((m, p) => {
    const t = p.createdAt ?? 0;
    return t > m ? t : m;
  }, 0);
  if (maxCreatedAt > 0) setPersistentState(KEY_TRAINING_LAST_EXPORT_MAX_CREATED_AT, maxCreatedAt);
}

// ---------------------------------------------------------------------------
// 连续低置信度追踪
// ---------------------------------------------------------------------------

/**
 * 更新连续低置信度计数，返回是否应触发进化。
 *
 * EVO 规划书触发条件之一：连续 5 次 competence < 0.35。
 * 使用持久化状态，重启后不丢失。
 */
export function trackConfidenceStreak(confidence: ConfidenceScore): boolean {
  const streak = getPersistentState(KEY_LOW_CONFIDENCE_STREAK, 0);
  const newStreak = confidence.score < getConfidenceThreshold() ? streak + 1 : 0;
  setPersistentState(KEY_LOW_CONFIDENCE_STREAK, newStreak);
  return newStreak >= getLowConfidenceStreakThreshold();
}

/** 获取当前连续低置信度计数。 */
export function getLowConfidenceStreak(): number {
  return getPersistentState(KEY_LOW_CONFIDENCE_STREAK, 0);
}

/** 重置连续低置信度计数（进化完成后调用）。 */
export function resetLowConfidenceStreak(): void {
  setPersistentState(KEY_LOW_CONFIDENCE_STREAK, 0);
}

// ---------------------------------------------------------------------------
// 差异分析
// ---------------------------------------------------------------------------

/**
 * 分析本地失败与云端成功的步骤差异（供微调数据标注）。
 *
 * 当前实现是简单的步骤集合对比；后续可接入本地模型做深度分析。
 */
export function analyzeGap(localSteps: string[], cloudSteps: string[]): string {
  const localSet = new Set(localSteps);
  const cloudSet = new Set(cloudSteps);

  const added = cloudSteps.filter((s) => !localSet.has(s));
  const missed = localSteps.filter((s) => !cloudSet.has(s));

  const parts: string[] = [];
  if (added.length > 0) parts.push(`云端额外步骤: ${added.join(", ")}`);
  if (missed.length > 0) parts.push(`本地多余步骤: ${missed.join(", ")}`);
  if (parts.length === 0) parts.push("步骤序列相同，差异在参数或执行细节");

  return parts.join("; ");
}

// ---------------------------------------------------------------------------
// chat 模式升级建议（规则式意图检测）
// ---------------------------------------------------------------------------

/** 升级建议的类型：需要检索知识库 / 需要工具（文件、联网、执行等）。 */
export type ChatUpgradeHintKind = "kb_search" | "tools";

/**
 * 意图规则（保守优先，防误报）：
 * - 只匹配"明确指向本地资料"的检索表述（"查一下我的笔记"），泛化的"查一下"不触发
 *   —— 后者多数只是一句普通问题，chat 模式自己就能答。
 * - 工具类两类句式都要认：请求式（帮我/请/能不能 + 动词）与直白祈使式
 *   （"运行测试脚本"、"把这个文件删了"、"npm install"）——后者没有客套前缀，
 *   但在 chat 模式里说这些几乎不可能只是想"聊聊"。
 * - 时效类（最新/今天 + 消息/新闻/价格）：chat 模式没有联网，硬答必编。
 */
const KB_INTENT_RULES: RegExp[] = [
  /(知识库|资料库|我的文档|我的笔记|笔记里|文档里|资料里|史料)/,
  /(查|搜|检索|检索一?下|找一?下|搜索).{0,10}(资料|文档|知识库|笔记|文献)/,
  /根据.{0,8}(资料|文档|笔记|知识库)/,
];

const TOOL_INTENT_RULES: RegExp[] = [
  /(帮我|麻烦|请|能不能|可以).{0,10}(下载|截图|打开|生成|转换|运行|执行|发送|爬取|压缩|解压|重命名|整理)/,
  /(最新|今天|现在|刚刚|实时).{0,12}(消息|新闻|价格|版本|天气|行情)/,
  /(帮我|麻烦|请).{0,8}(查一下|查查|搜一下|搜索).{0,16}(网上|网络|互联网|最新)/,
  // 直白祈使句（无"帮我"前缀也该认）：运行/执行/跑 + 命令/脚本/程序/测试。
  /(运行|执行|跑一?下).{0,6}(命令|脚本|程序|测试|用例|构建|安装|升级)/,
  // 命令行本体出现在句子里：聊到具体 shell 命令基本就是要真跑。
  /(npm |pip3? |yarn |pnpm |cargo |docker |kubectl |git )(install|add|run|build|test|push|pull|commit|clone|deploy|exec|start|stop|restart)/i,
  /(在|用|到|进|打开)(命令行|终端|shell|bash|powershell|cmd)/i,
  // 文件系统操作：动宾结构明确指向文件/目录（"把这个文件删了"、"新建一个文件夹"）。
  /(把|将).{0,12}(文件|文件夹|目录|文件名).{0,10}(删|移走|移动|复制|改名|重命名|覆盖|备份)/,
  /(新建|创建|生成|删除|清空).{0,6}(文件|文件夹|目录|脚本|项目)/,
  // 工程动作：构建/编译/部署/发布这类词在闲聊里几乎不虚指。
  /(重新)?(构建|编译|部署|发布)(一?下|这个|项目|应用|程序|服务|到)/,
  // 自动化任务：定时/批量/后台是典型 agent 领地。
  /(定时任务|定时执行|自动化|批量(处理|重命名|转换|下载)|后台(运行|跑))/,
];

/** 同一会话的建议冷却（毫秒）：提示一次后短时间内不再打扰。 */
const UPGRADE_HINT_COOLDOWN_MS = 120_000;

const upgradeHintLastAt = new Map<number, number>();

/** 删会话时清理冷却计时，避免条目无界累积。 */
export function clearUpgradeHint(conversationId: number): void {
  upgradeHintLastAt.delete(conversationId);
}

/**
 * 检测一条 chat 模式消息是否暗示需要检索 / 工具。
 *
 * 规则式而不是模型式是**有意的**：chat 模式的全部价值就是零工具 + 极简提示 +
 * 首 token 快，加一次分类模型调用会把这份优势吃掉；规则零成本且可解释。
 * 误报的代价只是一条可忽略的建议条，漏报的代价是用户自己切模式 —— 两边都轻。
 * 返回 null = 不建议（保持纯聊天）。
 */
export function detectToolIntent(
  content: string,
  conversationId?: number,
): ChatUpgradeHintKind | null {
  const text = content.trim();
  if (!text) return null;

  const now = Date.now();
  if (conversationId != null) {
    const last = upgradeHintLastAt.get(conversationId) ?? 0;
    if (now - last < UPGRADE_HINT_COOLDOWN_MS) return null;
  }

  let hint: ChatUpgradeHintKind | null = null;
  if (KB_INTENT_RULES.some((re) => re.test(text))) hint = "kb_search";
  else if (TOOL_INTENT_RULES.some((re) => re.test(text))) hint = "tools";

  if (hint && conversationId != null) upgradeHintLastAt.set(conversationId, now);
  return hint;
}

// ---------------------------------------------------------------------------
// 自适应开关状态
// ---------------------------------------------------------------------------

export interface AdaptiveSwitchState {
  enabled: boolean;
  mode: string;
  confidence: ConfidenceScore;
  decision: SwitchDecision;
  lowConfidenceStreak: number;
  fallbackPairCount: number;
}

/** 获取当前自适应切换器的完整状态（供前端展示）。 */
export function getAdaptiveSwitchState(): AdaptiveSwitchState {
  const mode = getSetting("ADAPTIVE_SWITCH_MODE") || "off";
  const confidence = estimateConfidence();
  const decision = shouldFallback(confidence);
  return {
    enabled: mode === "auto" || mode === "cloud_only",
    mode,
    confidence,
    decision,
    lowConfidenceStreak: getLowConfidenceStreak(),
    fallbackPairCount: fallbackPairCount(),
  };
}
