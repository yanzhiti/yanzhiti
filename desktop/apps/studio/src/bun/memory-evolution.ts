/**
 * 记忆演化层 —— 让长期记忆"越用越强"，而不是越跑越僵。
 *
 * 移植自 XINGZIERAI 的三个模块（原实现为 Python，见仓库 memory/ 与 reflection/）：
 *   - `dynamic_memory.py`：LIF 脉冲语义 —— 分通道泄漏衰减、召回即强化、权重突破阈值发放（固化）
 *   - `reflection/engine.py`：矛盾检测 → 削弱旧记忆 → 写入更新记忆 → 生成认知更新日志
 *   - `persona/crystallization.py`：频繁调用 + 反思验证 + 权重达标 → 固化为「本能」
 *
 * 与既有 `memory.ts` 的分工：**那边管"找得到"（检索/判重/归档），这边管"长不大"**
 * —— 一条记忆被反复命中就该越来越硬，被新信息推翻就该主动让位，而不是永远停在
 * 写入时的那一点重要度上。没有这层，记忆库只是个会变大的日志文件。
 *
 * 三个必须守住的设计约束：
 * 1. **weight 与 importance 分家**：`importance` 是检索打分用的 0..1 刻度（生命周期、
 *    归档、置顶托底都挂在它上面），这里是 1.0 起、上限 10 的累积电位。混用一个字段
 *    会让"衰减"直接把记忆推过归档线 —— 那是生命周期的事，不是演化的事。
 * 2. **幂等**：衰减/固化可重复跑（维护每轮都跑），固化过的不再发放，不应期内不衰减。
 * 3. **no_raise**：这一层会被 Agent 回合路径调用（反思接缝），任何异常都必须内部消化
 *    并返回降级结果 —— 演化失败最多让记忆不长进，绝不能让对话中断。
 */
import { and, desc, eq, ne, sql } from "drizzle-orm";

import { db } from "./db";
import {
  memories,
  memoryEvents,
  memoryMetrics,
  memoryReflections,
  type MemoryRow,
} from "./db/schema";
import { getMemoryCrystallizeParams } from "./memory-crystallize-params-detector";
import { logEvent } from "./app-log";
import type { MemoryCategory } from "../shared/memory";
import { tokenSet } from "./text-search";
import { predictConflictFactors } from "./conflict-factor-detector";
import { detectRecallBoost } from "./recall-boost-detector";

// ---------------------------------------------------------------------------
// 参数（集中调参）
// ---------------------------------------------------------------------------

/**
 * 分通道泄漏率：`weight *= alpha`，越接近 1 衰减越慢。
 *
 * 语义对齐原实现的 safety/preference/incident 三通道，映射到本项目的五个分类：
 * 偏好与技能是长期稳定信号（几乎不衰减），事实与经验慢衰减，其他最快。
 */
export const CHANNEL_ALPHAS: Record<MemoryCategory, number> = {
  preference: 0.995,
  skill: 0.995,
  fact: 0.99,
  experience: 0.97,
  other: 0.95,
};
/** alpha 的基准周期（天）：alpha 表示「每 BASE 天保留的比例」，与维护频率解耦。 */
export const DECAY_BASE_DAYS = 1;
/** 单次维护最多折算的天数：防止长期未维护后一次性把权重衰减到 0。 */
export const DECAY_MAX_DAYS_PER_RUN = 30;

/** 召回强化的权重上限（对应 LIF 的膜电位积分）。 */
export const RECALL_CAP = 10;

/** 发放阈值：权重突破它才固化（默认要求已反思验证）。 */
export const FIRE_THRESHOLD = 5;
/** 发放后的不应期（ms）：刚固化的记忆不参与衰减，避免立刻被泄漏稀释。 */
export const REFRACTORY_MS = 3_600_000;
/** 固化的另两个门槛（原实现 crystallization.py）：被召回次数、权重下限。 */
export const INSTINCT_RECALL_THRESHOLD = 10;
export const INSTINCT_WEIGHT_FLOOR = 2;
/** 固化最小存活年龄（ms）：刚写入的记忆不该在几分钟内靠反复召回刷成永久本能。 */
export const MIN_INSTINCT_AGE_MS = 7 * 86_400_000;

/**
 * 对立词对：判断新信息是否是某条旧记忆的相反陈述。
 *
 * 中英双表（原实现只有中文，英文场景下整套反思会静默失效）。
 * 顺序有意义：a 是"否定/旧"侧，b 是"肯定/新"侧，但检测是双向的（a 在旧里 b 在新里，
 * 或反之，都算命中）。
 */
export const OPPOSITE_PAIRS: [string, string][] = [
  ["不吃辣", "吃辣"],
  ["不吃", "吃"],
  ["不喜欢", "喜欢"],
  ["讨厌", "喜欢"],
  ["不愿意", "愿意"],
  ["拒绝", "接受"],
  ["不用", "用"],
  ["不用", "使用"],
  // 决策变更类（记忆丢失审计 P2-1）：拍板改口（"决定做 A" vs "放弃 A"）此前检测不到。
  // 同主题约束（剥掉对立词后须有共同词元）兜住误报，这几个词对可以放心放行。
  ["放弃", "采用"],
  ["放弃", "继续"],
  ["不做", "做"],
  ["不搞", "搞"],
  ["取消", "保留"],
  ["终止", "继续"],
  ["换掉", "保留"],
  ["改用", "停用"],
  ["推翻", "维持"],
  ["dislike", "like"],
  ["don't like", "like"],
  ["hate", "love"],
  ["never", "always"],
  ["no longer", "now"],
  ["cancel", "keep"],
  ["abandon", "continue"],
  ["dropped", "keep"],
  // 决策/商业变更对：方案、依赖、流程的弃旧用新（此前只覆盖生活偏好，决策变更漏检）。
  ["不再用", "改用"],
  ["放弃", "换用"],
  ["移除", "保留"],
  ["停止使用", "恢复使用"],
  ["下线", "上线"],
  ["deprecated", "adopted"],
  ["removed", "kept"],
];

/** 本能块注入的最大条数（与常驻记忆块共享同一个提示区，不能太贪）。 */
export const INSTINCT_MAX_ITEMS = 8;

// ---------------------------------------------------------------------------
// 召回强化
// ---------------------------------------------------------------------------

/**
 * 命中即强化：权重上调（封顶）、召回次数 +1。
 *
 * 与 `usageCount` 的区别：`usageCount` 连界面浏览都算（热度），这里只记**检索命中**
 * —— 固化看的正是"它真的被想起来过多少次"。
 *
 * 用 SQL 表达式而不是"读出来改完写回"：检索是读路径，多一次往返就多一次写锁争抢。
 */
export function recordRecall(ids: number[]): void {
  if (ids.length === 0) return;
  const boost = detectRecallBoost(ids.length);
  try {
    db.transaction(() => {
      for (const id of ids) {
        db.update(memories)
          .set({
            weight: sql`min(${memories.weight} * ${boost}, ${RECALL_CAP})`,
            recallCount: sql`${memories.recallCount} + 1`,
          })
          .where(eq(memories.id, id))
          .run();
      }
    });
  } catch {
    // 强化失败不影响检索结果本身（记忆照样返回，只是这次没长进）。
  }
}

// ---------------------------------------------------------------------------
// 衰减 / 固化
// ---------------------------------------------------------------------------

export interface DecayResult {
  /** 实际被衰减的条数。 */
  decayed: number;
  /** 因处于不应期而被跳过的条数。 */
  refractory: number;
}

/**
 * 分通道衰减（LIF 泄漏）。
 *
 * 只对 active 记忆生效（归档/superseded 不该再参与演化）；本能记忆默认受保护 ——
 * 固化的意义就在于它不再随时间流失，否则固化只是个一次性标记。
 */
export function decayMemories(opts: { protectInstinct?: boolean; now?: number } = {}): DecayResult {
  const now = opts.now ?? Date.now();
  const protectInstinct = opts.protectInstinct !== false;
  const result: DecayResult = { decayed: 0, refractory: 0 };
  try {
    const conditions = [
      eq(memories.status, "active"),
      // 不应期内跳过（refractory_until 默认 0，即无不应期）
      sql`(${memories.refractoryUntil} = 0 OR ${memories.refractoryUntil} <= ${now})`,
    ];
    if (protectInstinct) conditions.push(eq(memories.instinct, 0));
    const rows = db
      .select({
        id: memories.id,
        category: memories.category,
        weight: memories.weight,
        lastDecayedAt: memories.lastDecayedAt,
        createdAt: memories.createdAt,
      })
      .from(memories)
      .where(and(...conditions))
      .all();
    // 按真实经过时间折算指数：effectiveAlpha = alpha^(elapsedDays / DECAY_BASE_DAYS)。
    // 这样「一天跑十次维护」与「十天跑一次」衰减一致，半衰期名副其实。
    // lastDecayedAt=0 的老数据以 createdAt 为起点并受单次上限约束，不会被一次性清零。
    const updates: { id: number; weight: number }[] = [];
    for (const row of rows) {
      const anchor = row.lastDecayedAt > 0 ? row.lastDecayedAt : (row.createdAt ?? now);
      const elapsedDays = Math.min(
        Math.max(0, (now - anchor) / 86_400_000),
        DECAY_MAX_DAYS_PER_RUN,
      );
      if (elapsedDays <= 0) continue;
      const alpha = CHANNEL_ALPHAS[row.category] ?? CHANNEL_ALPHAS.other;
      const effectiveAlpha = Math.pow(alpha, elapsedDays / DECAY_BASE_DAYS);
      updates.push({ id: row.id, weight: round4(row.weight * effectiveAlpha) });
    }
    if (updates.length > 0) {
      db.transaction((tx) => {
        for (const u of updates) {
          tx.update(memories)
            .set({ weight: u.weight, lastDecayedAt: now })
            .where(eq(memories.id, u.id))
            .run();
        }
      });
    }
    result.decayed = updates.length;
    const refractoryRow = db
      .select({ n: sql<number>`count(*)` })
      .from(memories)
      .where(and(eq(memories.status, "active"), sql`${memories.refractoryUntil} > ${now}`))
      .get();
    result.refractory = Number(refractoryRow?.n ?? 0);
  } catch {
    // 衰减是维护动作，失败下轮再来。
  }
  return result;
}

export interface CrystallizeResult {
  /** 本次新固化的记忆 id。 */
  fired: number[];
  /** 已固化记忆总数（含本次）。 */
  total: number;
}

/**
 * 脉冲发放：满足「召回次数 + 权重 + 反思验证」的记忆固化为「本能」并进入不应期。
 *
 * 为什么必须要求 `reflection_verified`：权重只说明"它经常被想起来"，不说明"它是对的"。
 * 少了这一条，一句被反复提及的过时事实就会固化成怎么都赶不走的本能。
 * 若确有不经反思就想固化的场景，显式传 `requireVerified: false`。
 */
export function crystallizeMemories(
  opts: {
    fireThreshold?: number;
    refractoryMs?: number;
    requireVerified?: boolean;
    now?: number;
  } = {},
): CrystallizeResult {
  const now = opts.now ?? Date.now();
  const threshold = opts.fireThreshold ?? FIRE_THRESHOLD;
  const refractory = opts.refractoryMs ?? REFRACTORY_MS;
  const requireVerified = opts.requireVerified !== false;
  const fired: number[] = [];
  try {
    const conditions = [
      eq(memories.status, "active"),
      eq(memories.instinct, 0),
      sql`${memories.weight} >= ${threshold}`,
      sql`${memories.recallCount} >= ${INSTINCT_RECALL_THRESHOLD}`,
      sql`${memories.weight} >= ${INSTINCT_WEIGHT_FLOOR}`,
      // 最小年龄门槛：防止短期刷次数固化临时记忆。
      sql`${memories.createdAt} <= ${now - MIN_INSTINCT_AGE_MS}`,
    ];
    if (requireVerified) conditions.push(eq(memories.reflectionVerified, 1));
    // 原子占位：条件写在 UPDATE 上，用 RETURNING 取真正被本轮固化的 id。
    // 选后逐条 update 的 check-then-act 会让并发调用（启动 / RPC / CLI / 控制套接字）
    // 读到同一批候选、写重复审计事件；这里由 SQLite 的写串行化保证幂等。
    const crystallized = db
      .update(memories)
      .set({ instinct: 1, refractoryUntil: now + refractory })
      .where(and(...conditions))
      .returning({ id: memories.id })
      .all();
    for (const row of crystallized) {
      recordEvent(row.id, "crystallized", { weight: threshold, refractoryMs: refractory });
      fired.push(row.id);
    }
    const total = db
      .select({ n: sql<number>`count(*)` })
      .from(memories)
      .where(and(eq(memories.instinct, 1), eq(memories.status, "active")))
      .get();
    return { fired, total: Number(total?.n ?? fired.length) };
  } catch {
    return { fired: [], total: 0 };
  }
}

/**
 * 已固化的本能（供系统提示注入）。
 *
 * 本能排在常驻记忆之前且单独成块：它们是被反复验证过的稳定偏好，
 * 与"置顶"这种人工标记不是一个可信度级别，混在一起会让模型分不出轻重。
 */
export function instinctEntries(
  limit = INSTINCT_MAX_ITEMS,
): { id: number; content: string; weight: number }[] {
  try {
    return db
      .select({ id: memories.id, content: memories.content, weight: memories.weight })
      .from(memories)
      .where(
        and(
          eq(memories.instinct, 1),
          eq(memories.status, "active"),
          // 兜底：即使 instinct 标志残留，被反思削弱到下限以下的本能也不再以最高优先级注入。
          sql`${memories.weight} >= ${INSTINCT_WEIGHT_FLOOR}`,
          sql`(${memories.validUntil} is null or ${memories.validUntil} > ${Date.now()})`,
        ),
      )
      .orderBy(desc(memories.weight), memories.id)
      .limit(limit)
      .all();
  } catch {
    return [];
  }
}

// ---------------------------------------------------------------------------
// 自我反思：矛盾检测与认知修正
// ---------------------------------------------------------------------------

/**
 * 找出与 `content` 构成同一主题相反陈述的旧记忆。
 *
 * 只判对立词会误报（"不喜欢运动" 和 "喜欢吃" 都含否定/肯定，却是两码事），
 * 所以加了原实现的**同主题约束**：去掉对立词后两边必须还有共同词元。
 */
export function detectConflict(
  content: string,
  category: MemoryCategory = "preference",
): MemoryRow | null {
  const target = (content ?? "").toLowerCase();
  if (!target.trim()) return null;
  try {
    const rows = db
      .select()
      .from(memories)
      .where(and(eq(memories.category, category), eq(memories.status, "active")))
      .all();
    for (const row of rows) {
      const existing = row.content.toLowerCase();
      for (const [a, b] of OPPOSITE_PAIRS) {
        const aInOld = existing.includes(a);
        const bInOld = existing.includes(b);
        const aInNew = target.includes(a);
        const bInNew = target.includes(b);
        if (!((aInOld && bInNew) || (bInOld && aInNew))) continue;
        // 同主题约束：剥掉对立词后仍需有共同词元
        const restOld = existing.split(a).join(" ").split(b).join(" ");
        const restNew = target.split(a).join(" ").split(b).join(" ");
        const oldTokens = tokenSet(restOld);
        const newTokens = tokenSet(restNew);
        let shared = 0;
        for (const tk of oldTokens) if (newTokens.has(tk)) shared++;
        if (shared > 0) return row;
      }
    }
  } catch {
    return null;
  }
  return null;
}

export interface ReflectionInput {
  /** 新信息（用户刚说的相反陈述）。 */
  content: string;
  category?: MemoryCategory;
  /**
   * LLM 判别出的矛盾行（可选）：提供时跳过词表 detectConflict 直接对它做认知修正。
   * 词表（OPPOSITE_PAIRS）抓不住无否定词的更新（"我用 Windows 了" vs "用 mac"），
   * 这个口子让 memory.ts 的 LLM 反思二道门把真正矛盾的行递进来。
   */
  conflictWith?: MemoryRow | null;
  /**
   * 写入新记忆的回调（由 memory.ts 注入以复用判重/审计；不传则只修正权重）。
   * 允许异步：调用方的写入要走判重，判重可能需要调嵌入服务。
   */
  saveMemory?: (input: {
    content: string;
    category: MemoryCategory;
  }) => number | null | Promise<number | null>;
}

export interface ReflectionOutcome {
  triggered: boolean;
  conflictWithId: number | null;
  conflictWithText: string | null;
  newMemoryId: number | null;
  weightBefore: number | null;
  weightAfter: number | null;
  /** 决策链：事后能回答"它为什么改了主意"。 */
  trace: string[];
}

/**
 * 一次自我反思：检测矛盾 → 削弱旧记忆 → 写入更新记忆 → 记认知更新日志。
 *
 * 削弱而不是删除：旧记忆曾经是对的（那是用户自己说过的话），直接删掉会让
 * "他以前说过什么"这条线索消失；削弱到一半则既让新陈述占上风，又保留了可回溯的证据。
 */
export async function reflectOnMemory(input: ReflectionInput): Promise<ReflectionOutcome> {
  const empty: ReflectionOutcome = {
    triggered: false,
    conflictWithId: null,
    conflictWithText: null,
    newMemoryId: null,
    weightBefore: null,
    weightAfter: null,
    trace: [],
  };
  const category = input.category ?? "preference";
  try {
    const conflicted = input.conflictWith ?? detectConflict(input.content, category);
    if (!conflicted) return empty;

    const weightBefore = conflicted.weight;
    const timeGapDays = (Date.now() - (conflicted.createdAt ?? Date.now())) / 86_400_000;
    const { oldFactor, newFactor } = predictConflictFactors(category, weightBefore, timeGapDays);
    const weightAfter = round4(weightBefore * oldFactor);
    // 高优先级修复：被新陈述推翻的旧记忆若已固化成「本能」，只削 weight 不够 ——
    // 本能注入只看 instinct 标志且默认不衰减，错误偏好会继续常驻注入。
    // 这里显式去固化，让它退出本能块，把位置让给反思验证过的新记忆。
    const wasInstinct = conflicted.instinct === 1;
    db.update(memories)
      .set(
        wasInstinct
          ? { weight: weightAfter, instinct: 0, reflectionVerified: 0, refractoryUntil: 0 }
          : { weight: weightAfter },
      )
      .where(eq(memories.id, conflicted.id))
      .run();
    if (wasInstinct) {
      recordEvent(conflicted.id, "decrystallized", {
        reason: "refuted_by_reflection",
        weightAfter,
      });
      bumpMetric("decrystallized");
    }

    let newMemoryId: number | null = null;
    if (input.saveMemory) {
      newMemoryId = await input.saveMemory({ content: input.content, category });
      if (newMemoryId != null) {
        db.update(memories)
          .set({
            weight: round4(weightBefore * newFactor),
            reflectionVerified: 1,
          })
          .where(eq(memories.id, newMemoryId))
          .run();
      }
    }

    const trace = [
      `锁定当前状态：新输入「${truncate(input.content, 120)}」`,
      `回溯长期记忆：发现矛盾陈述「${truncate(conflicted.content, 120)}」（权重 ${round4(weightBefore)}）`,
      "评估：同一主题的相反陈述，触发认知修正",
      newMemoryId != null
        ? `决策：旧记忆权重 ${round4(weightBefore)} → ${weightAfter}${wasInstinct ? "，撤销其本能固化" : ""}，写入更新记忆并标记为反思验证`
        : `决策：旧记忆权重 ${round4(weightBefore)} → ${weightAfter}${wasInstinct ? "，撤销其本能固化" : ""}（未提供写入回调，未新增记忆）`,
    ];

    db.insert(memoryReflections)
      .values({
        trigger: input.content,
        conflictWithId: conflicted.id,
        conflictWithText: conflicted.content,
        newMemoryId,
        resolvedAction: trace[trace.length - 1] ?? "",
        weightBefore: round4(weightBefore),
        weightAfter,
        trace: JSON.stringify(trace),
      })
      .run();
    recordEvent(conflicted.id, "reflected", {
      weightBefore: round4(weightBefore),
      weightAfter,
      newMemoryId,
    });

    return {
      triggered: true,
      conflictWithId: conflicted.id,
      conflictWithText: conflicted.content,
      newMemoryId,
      weightBefore: round4(weightBefore),
      weightAfter,
      trace,
    };
  } catch {
    // 反思失败最多是"没改主意"，绝不能让调用方（Agent 回合）炸掉。
    return empty;
  }
}

/** 最近 N 条认知更新日志（"它什么时候改过主意、为什么"）。 */
export function listReflections(limit = 50): {
  id: number;
  trigger: string;
  conflictWithText: string | null;
  resolvedAction: string | null;
  weightBefore: number | null;
  weightAfter: number | null;
  createdAt: number | null;
}[] {
  try {
    return db
      .select({
        id: memoryReflections.id,
        trigger: memoryReflections.trigger,
        conflictWithText: memoryReflections.conflictWithText,
        resolvedAction: memoryReflections.resolvedAction,
        weightBefore: memoryReflections.weightBefore,
        weightAfter: memoryReflections.weightAfter,
        createdAt: memoryReflections.createdAt,
      })
      .from(memoryReflections)
      .orderBy(desc(memoryReflections.createdAt))
      .limit(limit)
      .all();
  } catch {
    return [];
  }
}

// ---------------------------------------------------------------------------
// 维护入口与统计
// ---------------------------------------------------------------------------

export interface EvolutionResult {
  decayed: number;
  refractory: number;
  fired: number[];
  instincts: number;
}

/**
 * 一轮演化：先衰减再发放（顺序不能反 —— 先发放的记忆会立刻进入不应期跳过本轮衰减，
 * 反过来则刚固化的记忆被同轮衰减咬一口）。
 */
export function runMemoryEvolution(opts: { protectInstinct?: boolean } = {}): EvolutionResult {
  const decay = decayMemories({ protectInstinct: opts.protectInstinct });
  // 自适应固化参数（按记忆库规模 / 已固化数）
  let fireThreshold: number | undefined;
  let refractoryMs: number | undefined;
  try {
    const total = db
      .select({ n: sql<number>`count(*)` })
      .from(memories)
      .where(and(ne(memories.status, "superseded"), ne(memories.status, "deleted")))
      .get();
    const instincts = db
      .select({ n: sql<number>`count(*)` })
      .from(memories)
      .where(and(eq(memories.instinct, 1), eq(memories.status, "active")))
      .get();
    const params = getMemoryCrystallizeParams(Number(total?.n ?? 0), Number(instincts?.n ?? 0));
    fireThreshold = params.fireThreshold;
    refractoryMs = params.refractoryMs;
  } catch (e) {
    logEvent({
      level: "warn",
      source: "memory",
      event: "memory.crystallize_params_failed",
      message: `固化参数查询失败，用默认值：${e instanceof Error ? e.message : String(e)}`,
    });
  }
  const crystal = crystallizeMemories({ fireThreshold, refractoryMs });
  if (decay.decayed > 0) bumpMetric("evolved_decayed", decay.decayed);
  if (crystal.fired.length > 0) bumpMetric("evolved_crystallized", crystal.fired.length);
  return {
    decayed: decay.decayed,
    refractory: decay.refractory,
    fired: crystal.fired,
    instincts: crystal.total,
  };
}

export interface EvolutionStats {
  total: number;
  instincts: number;
  verified: number;
  avgWeight: number;
  maxWeight: number;
  reflections: number;
  /** 满足固化条件但还没到火候的（差在哪一项由调用方展示）。 */
  nearCrystallize: number;
}

export function evolutionStats(): EvolutionStats {
  const zero: EvolutionStats = {
    total: 0,
    instincts: 0,
    verified: 0,
    avgWeight: 0,
    maxWeight: 0,
    reflections: 0,
    nearCrystallize: 0,
  };
  try {
    const agg = db
      .select({
        total: sql<number>`count(*)`,
        avgWeight: sql<number>`coalesce(avg(${memories.weight}), 0)`,
        maxWeight: sql<number>`coalesce(max(${memories.weight}), 0)`,
      })
      .from(memories)
      .where(and(ne(memories.status, "superseded"), ne(memories.status, "deleted")))
      .get();
    const instincts = db
      .select({ n: sql<number>`count(*)` })
      .from(memories)
      .where(and(eq(memories.instinct, 1), eq(memories.status, "active")))
      .get();
    const verified = db
      .select({ n: sql<number>`count(*)` })
      .from(memories)
      .where(and(eq(memories.reflectionVerified, 1), eq(memories.status, "active")))
      .get();
    const reflections = db
      .select({ n: sql<number>`count(*)` })
      .from(memoryReflections)
      .get();
    const near = db
      .select({ n: sql<number>`count(*)` })
      .from(memories)
      .where(
        and(
          eq(memories.status, "active"),
          eq(memories.instinct, 0),
          sql`${memories.weight} >= ${INSTINCT_WEIGHT_FLOOR}`,
        ),
      )
      .get();
    return {
      total: Number(agg?.total ?? 0),
      instincts: Number(instincts?.n ?? 0),
      verified: Number(verified?.n ?? 0),
      avgWeight: Number((agg?.avgWeight ?? 0).toFixed?.(3) ?? 0),
      maxWeight: Number((agg?.maxWeight ?? 0).toFixed?.(3) ?? 0),
      reflections: Number(reflections?.n ?? 0),
      nearCrystallize: Number(near?.n ?? 0),
    };
  } catch {
    return zero;
  }
}

// ---------------------------------------------------------------------------
// 内部工具
// ---------------------------------------------------------------------------

function round4(n: number): number {
  return Math.round(n * 10000) / 10000;
}

function truncate(text: string, max: number): string {
  return text.length <= max ? text : `${text.slice(0, max)}…`;
}

/** 演化动作指标：与 memory.ts 的 bumpMetric 同款 upsert，独立实现以避免循环依赖。 */
function bumpMetric(key: string, delta = 1): void {
  db.insert(memoryMetrics)
    .values({ key, value: delta })
    .onConflictDoUpdate({
      target: memoryMetrics.key,
      set: { value: sql`${memoryMetrics.value} + ${delta}` },
    })
    .run();
}

function recordEvent(memoryId: number, action: string, detail: unknown): void {
  try {
    db.insert(memoryEvents)
      .values({ memoryId, action, detail: JSON.stringify(detail) })
      .run();
  } catch {
    // 审计留痕失败不影响主流程
  }
}
