/**
 * Agent 质量评估（对齐 Lauren Ten #2：不在多在精）。
 *
 * **核心理念**：几个调教好的智能体 > 一堆半成品。
 * 每个专职 Agent 类型有滚动质量评分，总管 Agent 派活时优先选高分类型。
 *
 * 评估指标（加权平均）：
 * - 成功率（40%）：subagent_end 有无 error
 * - 步数效率（20%）：实际步数 / 步数上限（越低越好）
 * - 时间效率（15%）：实际耗时 / 预期耗时（越低越好）
 * - 工具纪律（15%）：ledger blocked 比例（越低越好）
 * - 结论质量（10%）：verify-gate 是否通过
 *
 * 质量状态：
 * - score ≥ 0.7 → "trusted"（正常使用）
 * - score 0.3~0.7 → "normal"（正常使用，但关注）
 * - score < 0.3 连续 3 次 → "degraded"（总管派活时跳过或加约束）
 * - score ≥ 0.9 连续 5 次 → "trusted+"（允许更大工具集）
 *
 * 设计约束：
 * - 进程内状态（重启回到初始——质量评分不持久化，避免 stale 评分影响新会话）
 * - 最近 20 次的加权平均（新的权重高）
 * - no_raise：评估失败不影响任何功能
 */

// ---------------------------------------------------------------------------
// 类型
// ---------------------------------------------------------------------------

/** 单次运行记录。 */
interface RunRecord {
  /** 是否成功（无 error）。 */
  success: boolean;
  /** 实际步数。 */
  steps: number;
  /** 步数上限。 */
  stepLimit: number;
  /** 耗时（ms）。 */
  durationMs: number;
  /** 预期耗时（ms，按类型默认值）。 */
  expectedMs: number;
  /** 工具调用总数。 */
  toolCalls: number;
  /** 被纪律拒绝的工具调用数。 */
  blockedCalls: number;
  /** verify-gate 是否通过。 */
  verified: boolean;
  /** 时间戳。 */
  at: number;
}

/** 质量状态。 */
export type QualityTier = "trusted-plus" | "trusted" | "normal" | "degraded";

export interface QualityState {
  /** 滚动评分（0~1）。 */
  score: number;
  /** 质量等级。 */
  tier: QualityTier;
  /** 最近 N 次运行。 */
  recentRuns: RunRecord[];
  /** 连续成功次数。 */
  consecutiveSuccess: number;
  /** 连续失败次数。 */
  consecutiveFailure: number;
}

// ---------------------------------------------------------------------------
// 存储
// ---------------------------------------------------------------------------

const states = new Map<string, QualityState>();
const MAX_RUNS = 20;
const DEFAULT_STEP_LIMIT = 12;
const DEFAULT_EXPECTED_MS = 60_000; // 1 分钟

// ---------------------------------------------------------------------------
// 记录 & 评分
// ---------------------------------------------------------------------------

/**
 * 记录一次子 Agent 运行结果，更新质量评分。
 *
 * no_raise：任何异常都不影响调用方。
 */
export function recordRun(
  agentType: string,
  input: {
    success: boolean;
    steps: number;
    stepLimit?: number;
    durationMs: number;
    expectedMs?: number;
    toolCalls?: number;
    blockedCalls?: number;
    verified?: boolean;
  },
): void {
  try {
    const record: RunRecord = {
      success: input.success,
      steps: input.steps,
      stepLimit: input.stepLimit ?? DEFAULT_STEP_LIMIT,
      durationMs: input.durationMs,
      expectedMs: input.expectedMs ?? DEFAULT_EXPECTED_MS,
      toolCalls: input.toolCalls ?? 0,
      blockedCalls: input.blockedCalls ?? 0,
      verified: input.verified ?? false,
      at: Date.now(),
    };

    let state = states.get(agentType);
    if (!state) {
      state = {
        score: 0.5, // 初始 0.5（中性）
        tier: "normal",
        recentRuns: [],
        consecutiveSuccess: 0,
        consecutiveFailure: 0,
      };
      states.set(agentType, state);
    }

    state.recentRuns.push(record);
    if (state.recentRuns.length > MAX_RUNS) {
      state.recentRuns.shift();
    }

    // 更新连续计数
    if (record.success) {
      state.consecutiveSuccess += 1;
      state.consecutiveFailure = 0;
    } else {
      state.consecutiveFailure += 1;
      state.consecutiveSuccess = 0;
    }

    // 重算评分
    state.score = computeScore(state.recentRuns);
    state.tier = computeTier(state.score, state.consecutiveSuccess, state.consecutiveFailure);
  } catch {
    // no_raise
  }
}

/** 获取某类型的质量评分（agent-team-registry.ts 用它展示给总管 Agent）。 */
export function getQualityScore(agentType: string): number | null {
  const state = states.get(agentType);
  return state ? state.score : null;
}

/** 获取某类型的完整质量状态。 */
export function getQualityState(agentType: string): QualityState | null {
  const state = states.get(agentType);
  return state ? { ...state, recentRuns: [...state.recentRuns] } : null;
}

/** 获取所有类型的质量摘要（审计视图）。 */
export function getQualitySummary(): Array<{
  agentType: string;
  score: number;
  tier: QualityTier;
  totalRuns: number;
  consecutiveSuccess: number;
  consecutiveFailure: number;
}> {
  return [...states.entries()].map(([type, state]) => ({
    agentType: type,
    score: state.score,
    tier: state.tier,
    totalRuns: state.recentRuns.length,
    consecutiveSuccess: state.consecutiveSuccess,
    consecutiveFailure: state.consecutiveFailure,
  }));
}

/** 清空质量状态（测试用）。 */
export function clearQuality(): void {
  states.clear();
}

// ---------------------------------------------------------------------------
// 评分计算（纯函数，可单测）
// ---------------------------------------------------------------------------

/**
 * 从运行记录列表计算加权评分（0~1）。
 *
 * 权重：成功率 40% + 步数效率 20% + 时间效率 15% + 工具纪律 15% + 结论质量 10%
 * 新记录权重更高（指数衰减）。
 */
export function computeScore(runs: RunRecord[]): number {
  if (runs.length === 0) return 0.5;

  // 指数衰减权重：最新的权重 1.0，每条往前衰减 0.85
  const weights: number[] = [];
  for (let i = 0; i < runs.length; i++) {
    weights.unshift(Math.pow(0.85, i));
  }
  const totalWeight = weights.reduce((a, b) => a + b, 0);

  let successSum = 0;
  let stepEffSum = 0;
  let timeEffSum = 0;
  let disciplineSum = 0;
  let verifySum = 0;

  for (let i = 0; i < runs.length; i++) {
    const r = runs[i];
    const w = weights[i];
    if (!r || w === undefined) continue;

    // 成功率
    successSum += (r.success ? 1 : 0) * w;

    // 步数效率：实际/上限，越低越好（0.3 = 用了 30% 步数 = 高效）
    // stepLimit 为 0 时步数效率视为 0（没有可用步数预算，无从评估效率）。
    const stepRatio = r.stepLimit > 0 ? r.steps / r.stepLimit : 1;
    stepEffSum += Math.max(0, 1 - stepRatio) * w;

    // 时间效率：预期/实际，越低越好（0.5 = 用了 50% 预期时间 = 高效）
    const timeRatio = r.expectedMs / Math.max(r.durationMs, 1);
    timeEffSum += Math.min(1, timeRatio) * w;

    // 工具纪律：blocked 比例越低越好
    const blockedRatio = r.toolCalls > 0 ? r.blockedCalls / r.toolCalls : 0;
    disciplineSum += (1 - blockedRatio) * w;

    // 结论质量
    verifySum += (r.verified ? 1 : 0) * w;
  }

  const score =
    (successSum / totalWeight) * 0.4 +
    (stepEffSum / totalWeight) * 0.2 +
    (timeEffSum / totalWeight) * 0.15 +
    (disciplineSum / totalWeight) * 0.15 +
    (verifySum / totalWeight) * 0.1;

  return Math.max(0, Math.min(1, score));
}

/** 根据评分和连续记录计算质量等级。 */
export function computeTier(
  score: number,
  consecutiveSuccess: number,
  consecutiveFailure: number,
): QualityTier {
  if (consecutiveFailure >= 3 && score < 0.3) return "degraded";
  if (score >= 0.9 && consecutiveSuccess >= 5) return "trusted-plus";
  if (score >= 0.7) return "trusted";
  return "normal";
}
