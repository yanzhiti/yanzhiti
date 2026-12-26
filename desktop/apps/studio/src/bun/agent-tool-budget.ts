/**
 * 本模块合并两条开发线的能力：
 * ① 任务运行级工具调用硬顶（TaskToolBudget / buildMaxToolCallsCard / findCompletionArtifact）；
 * ② 工具集窗口预算裁剪（TOOL_BUDGET_RATIO / toolBudgetTokens / trimToolsToBudget）。
 * 两组导出互不重叠，agent.ts 接线分别使用。
 */
import type { HandoffCard } from "./agent-doom-loop";
import { CORE_TOOLS } from "./agent-router";

export interface BudgetDecision {
  action: "none" | "warn60" | "warn80" | "abort";
  used: number;
  limit: number;
}

/** 任务运行级工具调用预算（会话级状态；由新用户消息重置，续跑不重置）。 */
export class TaskToolBudget {
  private used = 0;
  private warned60 = false;
  private warned80 = false;

  /** 每次工具调用 +1——不豁免任何工具、错误调用、doom exempt。返回累计次数。 */
  record(): number {
    this.used += 1;
    return this.used;
  }

  /**
   * 按当前计数判定动作。纯读状态 + 翻转一次性提醒标记，不改 used。
   * - limit <= 0 / 非有限 → none（关闭语义）
   * - used >= limit → abort（边界 >=，第 limit 次触发；优先于提醒）
   * - used >= floor(limit*0.8) → warn80（一次性）
   * - used >= floor(limit*0.6) → warn60（一次性）
   */
  check(limit: number): BudgetDecision {
    if (!Number.isFinite(limit) || limit <= 0) {
      return { action: "none", used: this.used, limit };
    }
    if (this.used >= limit) {
      return { action: "abort", used: this.used, limit };
    }
    if (!this.warned80 && this.used >= Math.floor(limit * 0.8)) {
      this.warned80 = true;
      return { action: "warn80", used: this.used, limit };
    }
    if (!this.warned60 && this.used >= Math.floor(limit * 0.6)) {
      this.warned60 = true;
      return { action: "warn60", used: this.used, limit };
    }
    return { action: "none", used: this.used, limit };
  }

  get count(): number {
    return this.used;
  }

  /** 只由新用户回合调用；自动续跑路径绝不调用（见 agent.ts runAgentTurn 的 !goalContinuation 守卫）。 */
  reset(): void {
    this.used = 0;
    this.warned60 = false;
    this.warned80 = false;
  }
}

/**
 * 2b 中止的结构化交接卡：独立 reason code "max_tool_calls"，与 doom abort 区分。
 * stage=abort（规范要求），复用 HandoffCard 落库/渲染机制，但语义字段是工具预算而非循环。
 */
export function buildMaxToolCallsCard(
  used: number,
  limit: number,
  now = Date.now(),
  /** J1：客观完成证据（由调用方依 run_finished / 产物落库等客观事件判定，绝不传正文关键词）。 */
  completionEvidence?: { kind: string; detail: string } | null,
): HandoffCard {
  return {
    kind: "doom_loop_handoff",
    reasonCode: "max_tool_calls",
    completionEvidence: completionEvidence ?? null,
    completedAtLimit: Boolean(completionEvidence),
    reason: `max_tool_calls：任务运行级工具调用已达上限 ${used}/${limit}（>= 触发）`,
    attempted: `本次任务运行累计调用 ${used} 次工具（上限 ${limit}）；覆盖全部工具，不豁免错误调用`,
    blocker: `任务运行级工具调用上限 ${limit} 已用尽——这是独立于循环检测器的硬保险，不依赖任何检测结果`,
    suggestion: "发送新消息即重置计数继续（自动续跑不重置）；或调高 AGENT_TURN_MAX_TOOL_CALLS 后重试",
    streak: null,
    loopKey: null,
    softGoal: null,
    stage: "abort",
    at: now,
    toolCallsUsed: used,
    toolCallsLimit: limit,
  };
}

/**
 * J1：从会话产物列表里找本轮（createdAt >= turnWallStart）新落盘的产物，作为闸门可见的
 * 客观完成信号。旧产物不算——否则像本次取证那样"读到 12-04 的旧笔记"也会被误判完成。
 * 返回 null 表示本轮无新产物，交接卡维持「任务已中止」。
 */
export function findCompletionArtifact(
  artifacts: { title: string; createdAt: number }[],
  turnWallStart: number,
): { kind: string; detail: string } | null {
  const fresh = artifacts.find((a) => a.createdAt >= turnWallStart);
  return fresh
    ? { kind: "artifact", detail: `本轮新落盘产物 ${fresh.title}` }
    : null;
}

// ============ 工具集窗口预算裁剪 ============

export const TOOL_BUDGET_RATIO = 0.6;

/** 预算入参（调用方算好，本模块不做任何 IO）。 */
export interface ToolBudgetInput<T> {
  tools: readonly T[];
  systemPromptTokens: number;
  contextWindow: number;
  /** 单个工具的 schema token 估算（agent.ts 传 estimateTokens 的包装）。 */
  cost: (tool: T) => number;
}

export interface ToolBudgetResult<T> {
  /** 裁剪后的工具集（未触发时就是原数组引用）。 */
  tools: T[];
  trimmed: boolean;
  kept: number;
  dropped: number;
  /** 被裁掉的工具名（按原顺序；日志与用户提示用）。 */
  droppedNames: string[];
  tokensBefore: number;
  tokensAfter: number;
  /** 本次生效的预算上限（tokensBefore > budget 时才裁）。 */
  budget: number;
}

/** 工具 schema 可用的 token 预算 = 窗口 × 0.6 − 系统提示。窗口未知时返回 Infinity（不裁）。 */
export function toolBudgetTokens(contextWindow: number, systemPromptTokens: number): number {
  if (!Number.isFinite(contextWindow) || contextWindow <= 0) return Infinity;
  return Math.max(0, Math.floor(contextWindow * TOOL_BUDGET_RATIO - systemPromptTokens));
}

/**
 * 按预算裁剪工具集：
 * · 第一遍无条件保留 CORE_TOOLS（读写与检索是 Agent 的底线，缺了模式就废了）；
 * · 第二遍按原顺序贪心装填其余工具，预算用完即停。
 * 已在预算内的工具集原样返回（trimmed=false），幂等。
 */
export function trimToolsToBudget<T>(input: ToolBudgetInput<T>): ToolBudgetResult<T> {
  const costs = input.tools.map((t) => Math.max(0, input.cost(t)));
  const tokensBefore = costs.reduce((a, b) => a + b, 0);
  const budget = toolBudgetTokens(input.contextWindow, input.systemPromptTokens);

  const untouched = (tokensAfter = tokensBefore): ToolBudgetResult<T> => ({
    tools: [...input.tools],
    trimmed: false,
    kept: input.tools.length,
    dropped: 0,
    droppedNames: [],
    tokensBefore,
    tokensAfter,
    budget,
  });
  if (!Number.isFinite(budget) || tokensBefore <= budget) return untouched();

  const coreSet = new Set(CORE_TOOLS);
  const keptIdx: number[] = [];
  const droppedNames: string[] = [];
  let used = 0;
  // 第一遍：核心工具无条件保留（哪怕超预算 —— 没有它们 Agent 模式名存实亡，
  // 超出部分由发送前预检如实拦截并给出可操作提示，不在这里静默砍掉底线）。
  for (let i = 0; i < input.tools.length; i++) {
    const name = (input.tools[i] as { name?: string } | undefined)?.name ?? "";
    if (!coreSet.has(name)) continue;
    keptIdx.push(i);
    used += costs[i] ?? 0;
  }
  // 第二遍：其余按原顺序贪心装填（base 工具在前、MCP / 媒体生成 / 浏览器在后，
  // 数组顺序本身就是粗优先级 —— 裁掉的自然是外围能力）。
  for (let i = 0; i < input.tools.length; i++) {
    const name = (input.tools[i] as { name?: string } | undefined)?.name ?? "";
    if (coreSet.has(name)) continue;
    const cost = costs[i] ?? 0;
    if (used + cost <= budget) {
      keptIdx.push(i);
      used += cost;
    } else {
      droppedNames.push(name);
    }
  }
  keptIdx.sort((a, b) => a - b);

  return {
    tools: keptIdx.map((i) => input.tools[i] as T),
    trimmed: true,
    kept: keptIdx.length,
    dropped: droppedNames.length,
    droppedNames,
    tokensBefore,
    tokensAfter: used,
    budget,
  };
}
