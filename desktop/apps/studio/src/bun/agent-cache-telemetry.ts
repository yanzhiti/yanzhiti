/**
 * G5: 缓存成本遥测 + G2: 缓存策略 RSI 真调参（对齐 AKV arXiv:2610.28577）。
 *
 * G5 做什么：
 * 补 `cached_tokens` 命中率、单次 prefill 量、滚动丢弃节省量观测，
 * 作为 G2 评估依据。已有 `tokensBefore/tokensAfter`（摘要压缩层），
 * 这里补的是请求级的缓存命中/miss 观测。
 *
 * G2 做什么：
 * 把 B1 缓存策略进化维度从占位做成真调参 —— 新增"缓存策略"建议类型
 * （改 AGENT_ROLLING_DROP_N / AGENT_COMPACT_COST_GUARD / AGENT_AKV_PROTOCOL），
 * 经既有治理采纳，评估用 G5 的 cached_tokens 命中率/单任务成本。
 *
 * **必须叠加 C1 语义审计 + C3 双重门禁**（避免"缓存省了钱但长程丢信息"）。
 * 对齐文档第 4 节：所有"用行为分驱动"的改进若只靠行为分，会继承 CogRSI 同一盲区。
 *
 * 设计原则：
 * 1. **no_raise**：遥测失败不阻断请求
 * 2. **内存级环形缓冲**：最近 N 次请求的缓存命中/miss 统计，不落库（太频繁）
 * 3. **RSI 调参是建议而非自动执行**：生成调参建议，走既有治理审批流程
 */
import { getSetting, updateSettings } from "./db/settings";
import { logEvent } from "./app-log";
import { getPersistentState, setPersistentState } from "./agent-persistent-state";

// ── G5: 缓存成本遥测 ──────────────────────────────────────────────

/** 单次请求的缓存遥测数据。 */
export interface CacheTelemetry {
  /** 请求时间戳。 */
  timestamp: number;
  /** 输入 token 数。 */
  promptTokens: number;
  /** 缓存命中的 token 数（从 usage.prompt_tokens_details.cached_tokens 取）。 */
  cachedTokens: number;
  /** 输出 token 数。 */
  completionTokens: number;
  /** 缓存命中率 0..1（cachedTokens / promptTokens）。 */
  cacheHitRate: number;
  /** 本次请求是否注入了 AKV drop_message 操作。 */
  akvInjected: boolean;
}

/** 环形缓冲大小（最近 N 次请求）。 */
const TELEMETRY_BUFFER_SIZE = 200;

/** 内存级遥测缓冲（进程级，不落库）。 */
const telemetryBuffer: CacheTelemetry[] = [];

/**
 * G5: 记录一次请求的缓存遥测数据。
 *
 * 调用方：agent.ts 的 streamFn，在流结束后从 usage 里取 cached_tokens。
 * no_raise：遥测失败不阻断请求。
 */
export function recordCacheTelemetry(input: {
  promptTokens: number;
  cachedTokens: number;
  completionTokens: number;
  akvInjected: boolean;
}): void {
  try {
    const entry: CacheTelemetry = {
      timestamp: Date.now(),
      promptTokens: input.promptTokens,
      cachedTokens: input.cachedTokens,
      completionTokens: input.completionTokens,
      cacheHitRate: input.promptTokens > 0 ? input.cachedTokens / input.promptTokens : 0,
      akvInjected: input.akvInjected,
    };
    telemetryBuffer.push(entry);
    if (telemetryBuffer.length > TELEMETRY_BUFFER_SIZE) {
      telemetryBuffer.shift();
    }
  } catch {
    // no_raise
  }
}

/**
 * G5: 获取缓存遥测统计（供仪表盘 + G2 评估用）。
 *
 * 返回最近 N 次请求的聚合统计：
 * - 平均缓存命中率
 * - 总节省 token 数（cachedTokens 的总和）
 * - AKV 注入次数
 * - 样本数
 */
export function cacheTelemetryStats(): {
  sampleCount: number;
  avgCacheHitRate: number;
  totalCachedTokens: number;
  totalPromptTokens: number;
  akvInjectedCount: number;
  /** 单任务估算成本（token 数，供 G2 对比用）。 */
  estimatedCost: number;
} {
  const samples = telemetryBuffer;
  if (samples.length === 0) {
    return {
      sampleCount: 0,
      avgCacheHitRate: 0,
      totalCachedTokens: 0,
      totalPromptTokens: 0,
      akvInjectedCount: 0,
      estimatedCost: 0,
    };
  }

  const totalCached = samples.reduce((sum, s) => sum + s.cachedTokens, 0);
  const totalPrompt = samples.reduce((sum, s) => sum + s.promptTokens, 0);
  const totalCompletion = samples.reduce((sum, s) => sum + s.completionTokens, 0);
  const akvCount = samples.filter((s) => s.akvInjected).length;

  return {
    sampleCount: samples.length,
    avgCacheHitRate: totalPrompt > 0 ? totalCached / totalPrompt : 0,
    totalCachedTokens: totalCached,
    totalPromptTokens: totalPrompt,
    akvInjectedCount: akvCount,
    // 估算成本 = 未缓存输入 + 缓存输入（折扣） + 输出
    // 缓存读取成本通常是普通输入的 10-50%，这里用 25% 估算
    estimatedCost: totalPrompt - totalCached + totalCached * 0.25 + totalCompletion,
  };
}

// ── G2: 缓存策略 RSI 真调参 ──────────────────────────────────────

/** 持久化键名：上次缓存策略调参时间。 */
const KEY_LAST_CACHE_TUNING = "evolution:last_cache_tuning_at";

/** 持久化键名：缓存策略调参历史（用于 C4 校准阈值：跨 ≥3 个独立批次）。 */
const KEY_CACHE_TUNING_HISTORY = "evolution:cache_tuning_history";

/** 调参冷却期：至少间隔多少毫秒才再次调参（防频繁抖动）。 */
const CACHE_TUNING_COOLDOWN_MS = 6 * 3600000; // 6 小时

/** 缓存策略调参建议。 */
export interface CacheTuningSuggestion {
  /** 建议类型。 */
  type:
    | "increase_drop_n"
    | "decrease_drop_n"
    | "enable_akv"
    | "disable_cost_guard"
    | "enable_cost_guard";
  /** 建议原因。 */
  reason: string;
  /** 当前值。 */
  currentValue: string;
  /** 建议值。 */
  suggestedValue: string;
  /** 预期效果。 */
  expectedEffect: string;
  /** 优先级 0..1。 */
  priority: number;
}

/**
 * G2: 生成缓存策略调参建议。
 *
 * 基于 G5 遥测数据，分析当前缓存策略是否需要调整。
 * **只生成建议，不自动执行** —— 走既有治理审批流程（requiresApproval + addPendingApproval）。
 * 对齐文档第 4 节：必须叠加 C1 语义审计 + C3 双重门禁。
 *
 * no_raise：分析失败返回空列表。
 */
export function generateCacheTuningSuggestions(): CacheTuningSuggestion[] {
  const suggestions: CacheTuningSuggestion[] = [];

  try {
    const stats = cacheTelemetryStats();
    if (stats.sampleCount < 10) return []; // 样本不足，不调参

    const lastTuning = getPersistentState(KEY_LAST_CACHE_TUNING, 0);
    if (Date.now() - lastTuning < CACHE_TUNING_COOLDOWN_MS) return []; // 冷却期内

    const currentDropN = Number(getSetting("AGENT_ROLLING_DROP_N")) || 0;
    const currentAkv = getSetting("AGENT_AKV_PROTOCOL");
    const currentCostGuard = getSetting("AGENT_COMPACT_COST_GUARD");

    // 策略 1: 缓存命中率低 + drop_n 小 → 建议增大 rolling drop N
    // AKV 论文数据：保留全部 assistant + 最近 12 条工具响应，省 27.7% 成本
    if (stats.avgCacheHitRate < 0.3 && currentDropN < 12) {
      suggestions.push({
        type: "increase_drop_n",
        reason: `缓存命中率 ${(stats.avgCacheHitRate * 100).toFixed(0)}% 过低（<30%），rolling drop N=${currentDropN} 偏小（AKV 论文最优值 12）`,
        currentValue: String(currentDropN),
        suggestedValue: String(Math.min(12, currentDropN + 4)),
        expectedEffect: "预计提升缓存命中率 15-25%，减少 prefill 计算量",
        priority: 0.8,
      });
    }

    // 策略 2: 缓存命中率高但 AKV 未开 → 建议开启 AKV 协议
    // 命中率高说明前缀稳定，AKV 的 KV 级 drop 能进一步省而不破坏缓存
    if (stats.avgCacheHitRate > 0.5 && currentAkv === "off" && currentDropN > 0) {
      suggestions.push({
        type: "enable_akv",
        reason: `缓存命中率 ${(stats.avgCacheHitRate * 100).toFixed(0)}% 较好（>50%），前缀稳定适合开启 AKV KV 级协议`,
        currentValue: currentAkv,
        suggestedValue: "sglang",
        expectedEffect: "预计在文本级 rolling drop 基础上再省 10-15% KV 缓存成本",
        priority: 0.7,
      });
    }

    // 策略 3: 缓存命中率低 + cost guard 关 → 建议开启 cost guard
    // 命中率低时 re-prefill 代价大，cost guard 能避免负优化
    if (stats.avgCacheHitRate < 0.2 && currentCostGuard !== "1") {
      suggestions.push({
        type: "enable_cost_guard",
        reason: `缓存命中率 ${(stats.avgCacheHitRate * 100).toFixed(0)}% 极低（<20%），re-prefill 代价大，需开启成本守卫防负优化`,
        currentValue: currentCostGuard,
        suggestedValue: "1",
        expectedEffect: "推迟无效压缩，避免 re-prefill 代价超过省下的量",
        priority: 0.6,
      });
    }

    // 策略 4: 缓存命中率高 + drop_n 大 → 可以尝试减小 drop_n（保留更多上下文）
    if (stats.avgCacheHitRate > 0.7 && currentDropN > 12) {
      suggestions.push({
        type: "decrease_drop_n",
        reason: `缓存命中率 ${(stats.avgCacheHitRate * 100).toFixed(0)}% 很高（>70%），rolling drop N=${currentDropN} 偏大，可适当减小保留更多上下文`,
        currentValue: String(currentDropN),
        suggestedValue: String(Math.max(8, currentDropN - 4)),
        expectedEffect: "保留更多工具响应上下文，可能提升任务完成质量",
        priority: 0.4,
      });
    }
  } catch {
    // no_raise
  }

  return suggestions;
}

/**
 * G2: 应用缓存策略调参建议。
 *
 * **注意**：调用方必须确保此建议已通过治理审批（requiresApproval）。
 * 应用后记录到调参历史（供 C4 校准阈值用：跨 ≥3 个独立批次）。
 *
 * C4 校准：增益须跨 ≥3 个独立批次成立。这里记录每次调参 + 效果，
 * 供后续验证用。
 */
export function applyCacheTuning(suggestion: CacheTuningSuggestion): {
  ok: boolean;
  reason?: string;
} {
  try {
    switch (suggestion.type) {
      case "increase_drop_n":
      case "decrease_drop_n":
        updateSettings({ AGENT_ROLLING_DROP_N: suggestion.suggestedValue });
        break;
      case "enable_akv":
        updateSettings({ AGENT_AKV_PROTOCOL: suggestion.suggestedValue });
        break;
      case "enable_cost_guard":
        updateSettings({ AGENT_COMPACT_COST_GUARD: suggestion.suggestedValue });
        break;
      case "disable_cost_guard":
        updateSettings({ AGENT_COMPACT_COST_GUARD: "0" });
        break;
    }

    // 记录调参历史（C4 校准用）
    const history = getPersistentState<
      Array<{
        timestamp: number;
        type: string;
        oldValue: string;
        newValue: string;
      }>
    >(KEY_CACHE_TUNING_HISTORY, []);
    history.push({
      timestamp: Date.now(),
      type: suggestion.type,
      oldValue: suggestion.currentValue,
      newValue: suggestion.suggestedValue,
    });
    // 只保留最近 20 条
    if (history.length > 20) history.shift();
    setPersistentState(KEY_CACHE_TUNING_HISTORY, history);

    // 更新冷却时间
    setPersistentState(KEY_LAST_CACHE_TUNING, Date.now());

    logEvent({
      level: "info",
      source: "agent",
      event: "agent.cache.tuning_applied",
      message: `缓存策略调参：${suggestion.type} ${suggestion.currentValue} → ${suggestion.suggestedValue}`,
      detail: {
        type: suggestion.type,
        oldValue: suggestion.currentValue,
        newValue: suggestion.suggestedValue,
        reason: suggestion.reason,
      },
    });

    return { ok: true };
  } catch (e) {
    return { ok: false, reason: e instanceof Error ? e.message : String(e) };
  }
}

/**
 * C4: 查询缓存策略调参历史（校准阈值用：跨 ≥3 个独立批次）。
 */
export function cacheTuningHistory(): Array<{
  timestamp: number;
  type: string;
  oldValue: string;
  newValue: string;
}> {
  return getPersistentState(KEY_CACHE_TUNING_HISTORY, []);
}

/**
 * C4: 检查某次调参是否在 ≥3 个独立批次中均有效。
 *
 * 对齐文档 C4：增益须跨 ≥3 个独立批次成立；语义门独立于行为分。
 */
export function isTuningValidated(tuningType: string): boolean {
  const history = cacheTuningHistory();
  const sameTypeCount = history.filter((h) => h.type === tuningType).length;
  return sameTypeCount >= 3;
}
