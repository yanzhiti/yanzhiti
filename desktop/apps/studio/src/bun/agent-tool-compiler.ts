/**
 * 元工具编译器 —— 从 Agent 轨迹中挖掘高频工具调用子序列（频繁序列模式），
 * 编译成"复合工具"定义，减少模型的决策开销与 prefill 成本。
 *
 * 核心思路（对齐文档 P2 第 5 条）：
 * - Agent 经常按固定序列调用工具（grep → read_file → edit_file），
 *   每次都要模型独立决策"下一步用什么工具"，prefill 重复、决策开销大。
 * - 把高频序列编译成一个复合工具（composite_search_and_edit），模型一次调用
 *   就能跑完整条序列，决策次数从 N 降到 1。
 * - 数据来源：agentTrajectories.steps（JSON 工具名序列），只挖成功轨迹。
 *
 * 算法：PrefixSpan 思想的简化版 —— 枚举所有长度 2~5 的连续子序列，
 * 统计支持度（出现条数），保留支持度 >= minSupport 的最大频繁序列。
 * 不做全子序列枚举（爆炸），只做连续子序列（滑窗），因为工具调用
 * 的"模式"几乎总是连续的（中间插别的工具就不是同一个模式了）。
 *
 * 产物：存入 composite_tools 表，采纳后由 agent-composite-tools.ts
 * 构建成 BuiltTool 注入工具列表。
 */
import { desc, eq } from "drizzle-orm";

import { db } from "./db";
import { agentTrajectories, compositeTools } from "./db/schema";
import { logEvent } from "./app-log";
import { getToolCompilerParams } from "./tool-compiler-params-detector";

// ---------------------------------------------------------------------------
// 参数
// ---------------------------------------------------------------------------

/** 最小支持度：序列至少在 N 条成功轨迹中出现才考虑编译。 */
const MIN_SUPPORT = 5;

/** 子序列长度范围：太短没价值（单工具），太长过拟合。 */
const MIN_LEN = 2;
const MAX_LEN = 5;

// ---------------------------------------------------------------------------
// 频繁子序列挖掘（连续滑窗）
// ---------------------------------------------------------------------------

export interface FrequentSequence {
  /** 有序工具名序列。 */
  steps: string[];
  /** 出现条数。 */
  support: number;
  /** 置信度 = support / totalSuccessful。 */
  confidence: number;
}

/**
 * 从轨迹集挖掘频繁连续子序列。
 *
 * 算法：对每条轨迹，枚举所有长度 2~5 的连续滑窗，统计全局出现次数，
 * 保留支持度 >= minSupport 的。然后去重：被更长序列包含的短序列丢弃
 * （最大频繁序列集）。
 *
 * 只挖连续子序列（不挖非连续子序列）：工具调用的"模式"几乎总是连续的，
 * 中间插别的工具就不再是同一个模式；且连续滑窗的复杂度是 O(n·L)，
 * 非连续子序列是 O(2^n)，不可行。
 */
export function mineFrequentSequences(
  trajectories: string[][],
  opts: { minSupport?: number; minLen?: number; maxLen?: number } = {},
): FrequentSequence[] {
  const minSupport = opts.minSupport ?? MIN_SUPPORT;
  const minLen = opts.minLen ?? MIN_LEN;
  const maxLen = opts.maxLen ?? MAX_LEN;

  const counter = new Map<string, { steps: string[]; count: number }>();

  for (const steps of trajectories) {
    if (steps.length < minLen) continue;
    // 同一条轨迹内先去重再计数：support 是"在多少条轨迹中出现"，
    // 不是"出现多少次"。如 [a,b,a,b] 中 [a,b] 出现 2 次但 support 只应 +1。
    const seenInThisTrajectory = new Set<string>();
    // 滑窗：对每个起点，枚举长度 minLen~maxLen 的连续子序列。
    for (let start = 0; start < steps.length; start++) {
      const maxEnd = Math.min(start + maxLen, steps.length);
      for (let end = start + minLen; end <= maxEnd; end++) {
        const sub = steps.slice(start, end);
        // 跳过含空工具名的子序列。
        if (sub.some((s) => !s)) continue;
        const key = sub.join(" → ");
        seenInThisTrajectory.add(key);
        // 确保 counter 中有条目（count 在下面统一 +1）
        if (!counter.has(key)) counter.set(key, { steps: sub, count: 0 });
      }
    }
    for (const key of seenInThisTrajectory) {
      counter.get(key)!.count++;
    }
  }

  const total = trajectories.length || 1;
  const frequent: FrequentSequence[] = [];
  for (const { steps, count } of counter.values()) {
    if (count < minSupport) continue;
    frequent.push({ steps, support: count, confidence: count / total });
  }

  // 按支持度降序排列。
  frequent.sort((a, b) => b.support - a.support || b.steps.length - a.steps.length);

  // 去除被更长序列包含的短序列（最大频繁序列集）。
  return maximalSequences(frequent);
}

/**
 * 过滤掉被更长序列包含的短序列。
 *
 * "包含"定义：A 是 B 的连续子序列（B 中某段与 A 完全相同）。
 * 例如 [grep, read_file] 被 [grep, read_file, edit_file] 包含，丢弃前者。
 */
function maximalSequences(seqs: FrequentSequence[]): FrequentSequence[] {
  const result: FrequentSequence[] = [];
  for (const seq of seqs) {
    const isContained = result.some((kept) => containsSubsequence(kept.steps, seq.steps));
    if (!isContained) result.push(seq);
  }
  // 反向再过一遍：可能后加的长序列包含先加的短序列。
  return result.filter((seq) => {
    return !result.some(
      (other) =>
        other !== seq &&
        other.steps.length > seq.steps.length &&
        containsSubsequence(other.steps, seq.steps),
    );
  });
}

/** seq 是否包含 sub（sub 是 seq 的连续子序列）。 */
function containsSubsequence(seq: string[], sub: string[]): boolean {
  if (sub.length >= seq.length) return false;
  for (let i = 0; i <= seq.length - sub.length; i++) {
    if (sub.every((s, j) => seq[i + j] === s)) return true;
  }
  return false;
}

// ---------------------------------------------------------------------------
// 从 DB 读取轨迹并挖掘
// ---------------------------------------------------------------------------

/**
 * 从 agentTrajectories 读取成功轨迹的工具序列，挖掘频繁子序列。
 */
export function mineFromTrajectories(limit = 500): FrequentSequence[] {
  try {
    const rows = db
      .select({ steps: agentTrajectories.steps })
      .from(agentTrajectories)
      .where(eq(agentTrajectories.ok, 1))
      .orderBy(desc(agentTrajectories.createdAt))
      .limit(limit)
      .all();

    const trajectories: string[][] = [];
    for (const row of rows) {
      try {
        const parsed = JSON.parse(row.steps ?? "[]");
        if (Array.isArray(parsed) && parsed.every((s) => typeof s === "string")) {
          trajectories.push(parsed);
        }
      } catch {
        // 跳过损坏的 JSON。
      }
    }

    // 自适应阈值：基于轨迹数据规模动态调整
    const existingCount = tryGetExistingCompositeCount();
    const avgLen =
      trajectories.length > 0
        ? trajectories.reduce((s, t) => s + t.length, 0) / trajectories.length
        : 0;
    const params = getToolCompilerParams(trajectories.length, existingCount, avgLen);

    return mineFrequentSequences(trajectories, {
      minSupport: params.minSupport,
      maxLen: params.maxLen,
    });
  } catch (error) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "tool_compiler.mine_failed",
      message: `从轨迹挖掘频繁序列失败：${error instanceof Error ? error.message : String(error)}`,
    });
    return [];
  }
}

// ---------------------------------------------------------------------------
// 编译成复合工具定义并存 DB
// ---------------------------------------------------------------------------

export interface CompositeToolDef {
  id: number;
  name: string;
  description: string | null;
  steps: string[];
  intent: string | null;
  support: number;
  confidence: number;
  adopted: number;
  createdAt: number | null;
  adoptedAt: number | null;
}

/** 生成复合工具名：composite_ + 步骤缩写。 */
export function compositeToolName(steps: string[]): string {
  const abbr = steps.map((s) => s.replace(/[^a-z0-9]/gi, "_")).join("_");
  return `composite_${abbr}`;
}

/** 生成复合工具描述（供模型理解）。 */
export function compositeDescription(steps: string[]): string {
  return (
    `按序列执行 ${steps.length} 个工具：${steps.join(" → ")}。` +
    `调用时在 steps 参数里提供每步的工具参数，本工具按序执行并返回所有步骤的结果。`
  );
}

/** 查询已有复合工具数量（best-effort，失败返回 0）。 */
function tryGetExistingCompositeCount(): number {
  try {
    return db.select().from(compositeTools).all().length;
  } catch {
    return 0;
  }
}

/**
 * 把频繁序列编译成复合工具定义并存入 DB。
 *
 * 幂等：同名的复合工具已存在则更新 support/confidence，不重复创建。
 * 返回新编译的复合工具数量。
 */
export function compileCompositeTools(sequences: FrequentSequence[]): number {
  // 自适应上限+置信度门槛（与 mineFromTrajectories 走同一 detector）
  const existingCount = tryGetExistingCompositeCount();
  const { maxComposite, minConfidence } = getToolCompilerParams(0, existingCount, 0);

  let compiled = 0;
  for (const seq of sequences.slice(0, maxComposite)) {
    if (seq.confidence < minConfidence) continue;
    const name = compositeToolName(seq.steps);
    const description = compositeDescription(seq.steps);
    const stepsJson = JSON.stringify(seq.steps);

    try {
      const existing = db.select().from(compositeTools).where(eq(compositeTools.name, name)).get();
      if (existing) {
        // 更新支持度/置信度（可能随轨迹增长而变化）。
        db.update(compositeTools)
          .set({ support: seq.support, confidence: seq.confidence })
          .where(eq(compositeTools.id, existing.id))
          .run();
      } else {
        db.insert(compositeTools)
          .values({
            name,
            description,
            steps: stepsJson,
            support: seq.support,
            confidence: seq.confidence,
            adopted: 0,
          })
          .run();
        compiled++;
      }
    } catch (error) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "tool_compiler.compile_failed",
        message: `编译复合工具 ${name} 失败：${error instanceof Error ? error.message : String(error)}`,
      });
    }
  }
  return compiled;
}

// ---------------------------------------------------------------------------
// 采纳 / 查询
// ---------------------------------------------------------------------------

/** 列出所有复合工具定义。 */
export function listCompositeTools(): CompositeToolDef[] {
  try {
    return db
      .select()
      .from(compositeTools)
      .orderBy(desc(compositeTools.support))
      .all()
      .map((row) => ({
        id: row.id,
        name: row.name,
        description: row.description,
        steps: parseSteps(row.steps),
        intent: row.intent,
        support: row.support,
        confidence: row.confidence,
        adopted: row.adopted,
        createdAt: row.createdAt,
        adoptedAt: row.adoptedAt,
      }));
  } catch {
    return [];
  }
}

/** 只列出已采纳的复合工具。 */
export function listAdoptedCompositeTools(): CompositeToolDef[] {
  return listCompositeTools().filter((t) => t.adopted === 1);
}

/** 采纳复合工具（注入工具列表）。 */
export function adoptCompositeTool(id: number): { ok: boolean; error?: string } {
  try {
    const existing = db.select().from(compositeTools).where(eq(compositeTools.id, id)).get();
    if (!existing) return { ok: false, error: "Composite tool not found" };
    db.update(compositeTools)
      .set({ adopted: 1, adoptedAt: Date.now() })
      .where(eq(compositeTools.id, id))
      .run();
    logEvent({
      level: "info",
      source: "agent",
      event: "tool_compiler.adopted",
      message: `复合工具已采纳：${existing.name}`,
      detail: { id, name: existing.name },
    });
    return { ok: true };
  } catch (error) {
    const err = error instanceof Error ? error.message : String(error);
    logEvent({
      source: "agent",
      level: "warn",
      event: "tool_compiler.adopt_failed",
      message: err,
      detail: { id },
    });
    return { ok: false, error: err };
  }
}

/** 撤销采纳。 */
export function rejectCompositeTool(id: number): { ok: boolean; error?: string } {
  try {
    db.update(compositeTools)
      .set({ adopted: 0, adoptedAt: null })
      .where(eq(compositeTools.id, id))
      .run();
    return { ok: true };
  } catch (error) {
    const err = error instanceof Error ? error.message : String(error);
    logEvent({
      source: "agent",
      level: "warn",
      event: "tool_compiler.reject_failed",
      message: err,
      detail: { id },
    });
    return { ok: false, error: err };
  }
}

function parseSteps(json: string): string[] {
  try {
    const parsed = JSON.parse(json);
    return Array.isArray(parsed) ? parsed.map(String) : [];
  } catch {
    return [];
  }
}

// ---------------------------------------------------------------------------
// 一键挖掘 + 编译（供 agent-evolve.ts 调用）
// ---------------------------------------------------------------------------

/**
 * 从轨迹挖掘频繁序列并编译成复合工具定义。
 *
 * 返回编译统计。供 agent-evolve.ts 的进化循环调用，与 mineSkills() 并列。
 */
export function runToolCompilation(): {
  mined: number;
  compiled: number;
  total: number;
} {
  const sequences = mineFromTrajectories();
  const compiled = compileCompositeTools(sequences);
  logEvent({
    level: "info",
    source: "agent",
    event: "tool_compiler.run",
    message: `元工具编译：挖掘到 ${sequences.length} 个频繁序列，新编译 ${compiled} 个复合工具`,
    detail: { mined: sequences.length, compiled },
  });
  return { mined: sequences.length, compiled, total: listCompositeTools().length };
}
