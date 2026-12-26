/**
 * P2 D3 降级：软目标完成判据「问用户无应答」的状态机与交接卡（纯函数）。
 *
 * 拍板值（用户显式拍板，非默认代拍）：
 * - D9 = 2：连续 2 轮无有效应答 → 转结构化交接卡。
 * - D10 = 轮询不阻塞 + 每轮最多问一次 + 跨轮重问算同一判据延续 + 重复提问计入 2b 预算且有上限。
 *
 * 独立 reason code `no_completion_response`，与 doom abort（缺省/循环判据）和
 * 2b `max_tool_calls` 区分——N 账目按 reason 单列，取证能区分「用户无应答」与「打转中止」。
 * 这是**正确设计行为**（用户选择不回答），不计入误杀。
 *
 * 有效应答定义：任何非空用户回复 = 有效、重置无应答计数；空回复 / 超时（answers=[]）= 无应答。
 *
 * 约束④：本模块不改 status 枚举、不碰 doom 检测器输入、不改 2b 硬顶数值——
 * 只产出交接卡结构与状态判定，落库 / abort 由调用方（agent.ts）决定。
 */

import type { HandoffCard } from "./agent-doom-loop";

/** D9：连续无应答轮数阈值（用户拍板 = 2）。 */
export const NO_COMPLETION_RESPONSE_LIMIT = 2;

/** 该降级的独立 reason code（N 账目按 reason 单列）。 */
export const NO_COMPLETION_REASON_CODE = "no_completion_response";

/**
 * 有效应答判定（用户拍板定义）：
 * 任何非空用户回复 = 有效；空回复 / 超时 = 无应答。
 * ask_user 的回注是 string[][]（每个问题一组答案）；只要任一答案去空白后非空即有效。
 */
export function isEffectiveAnswer(answers: string[][] | string[] | null | undefined): boolean {
  if (!answers || answers.length === 0) return false;
  return answers.some((group) => {
    if (typeof group === "string") return group.trim().length > 0;
    return Array.isArray(group) && group.some((a) => typeof a === "string" && a.trim().length > 0);
  });
}

export interface NoCompletionResponseState {
  /** 连续无应答轮数（跨轮延续，不被每轮 boundary 清零）。 */
  unansweredRounds: number;
  /** 本轮是否已问过（D10：每轮最多一次）。 */
  askedThisRound: boolean;
  /** 是否曾建立完成判据提问（区分「没问过」与「问过没答」）。 */
  started: boolean;
}

export function newNoCompletionResponseState(): NoCompletionResponseState {
  return { unansweredRounds: 0, askedThisRound: false, started: false };
}

/**
 * 新回合边界（D10：轮询不阻塞、每轮最多一次、跨轮重问算延续）：
 * 只重置「本轮已问」标记，**不清零 unansweredRounds**（延续同一判据）。
 */
export function onCompletionTurnBoundary(state: NoCompletionResponseState): void {
  state.askedThisRound = false;
}

/** 本轮是否允许提问（D10：每轮最多一次，且未升级为交接卡）。 */
export function canAskThisRound(state: NoCompletionResponseState): boolean {
  return !state.askedThisRound && state.unansweredRounds < NO_COMPLETION_RESPONSE_LIMIT;
}

/** 记录一次提问（置本轮已问标记 + started）。 */
export function markCompletionAsked(state: NoCompletionResponseState): void {
  state.askedThisRound = true;
  state.started = true;
}

/**
 * 记录本轮应答结果：
 * - 有效应答（非空）→ 无应答计数归零（D9 重置）；
 * - 无应答（空回复/超时）→ 计数 +1（跨轮延续）。
 */
export function recordCompletionAnswer(
  state: NoCompletionResponseState,
  answers: string[][] | string[] | null | undefined,
): void {
  if (isEffectiveAnswer(answers)) {
    state.unansweredRounds = 0;
  } else {
    state.unansweredRounds += 1;
  }
}

/** 是否应升级为交接卡（D9：连续无应答达到阈值）。 */
export function shouldHandoffNoCompletion(state: NoCompletionResponseState): boolean {
  return state.unansweredRounds >= NO_COMPLETION_RESPONSE_LIMIT;
}

/**
 * 构造「用户无应答」结构化交接卡：独立 reason code + 卡内记录已问轮数。
 * 复用 HandoffCard 落库/渲染机制（与 doom abort / max_tool_calls 同构），
 * 但 reasonCode 区分，N 账目按 reason 单独归类、不计误杀。
 */
export function buildNoCompletionResponseCard(
  args: { goal: string; askedRounds: number; loopKey?: string | null },
  now = Date.now(),
): HandoffCard {
  const rounds = args.askedRounds;
  return {
    kind: "doom_loop_handoff",
    reasonCode: NO_COMPLETION_REASON_CODE,
    reason:
      `no_completion_response：软目标完成判据连续询问 ${rounds} 轮（阈值 ${NO_COMPLETION_RESPONSE_LIMIT}）无有效应答`,
    attempted: `就「${args.goal.slice(0, 80)}」的完成判据轮询提问 ${rounds} 轮（每轮最多一次，计入 2b 预算）`,
    blocker: `用户未就完成判据给出有效应答（空回复或超时 ${rounds} 次）——非打转中止，属用户选择不回答`,
    suggestion: "用户可发新消息明确完成判据 / 交付物路径，或确认「逐项验收」后继续",
    streak: null,
    loopKey: args.loopKey ?? null,
    softGoal: args.goal,
    stage: "abort",
    at: now,
    diagnostic: `无应答 ${rounds}/${NO_COMPLETION_RESPONSE_LIMIT} 轮，reason=${NO_COMPLETION_REASON_CODE}（正确设计行为，不计误杀）`,
  };
}
