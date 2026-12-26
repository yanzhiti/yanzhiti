/**
 * Comparator 同一性门 —— "编译通过 ≠ 证明了原命题"。
 *
 * 来源：2026-11 广义黎曼猜想证明事件里 Kevin Buzzard 提出的 comparator run：
 * Lean 代码编译通过只说明代码内部自洽，还要单独确认「代码里的定理陈述」
 * 就是「数学界承认的黎曼猜想」——防止偷换符号定义、缩小零点范围。
 *
 * 对应到 Agent：verify 工具跑通 lint/test 只说明改动自洽，
 * 不说明「验证过的东西」就是「用户要的东西」。本门在完成声明处补上这一比对：
 *   1. 完成声明有关键证据支撑（实际跑了验证，不是嘴上说完成）
 *   2. 覆盖了用户请求的全部要点（没有只做一半）
 *   3. 没有未验证的假设（关键前提都被实际检查过）
 *
 * 与 `judgment/turn-completion.ts` 的关系：
 * - 那个判断点是 SHADOW（applyPolicy 恒 pass，recommendation 恒 complete），
 *   只记 Ledger 不拦，直接接进完成判定会失效；
 * - 这里注册独立的 ENFORCE 判断点 `turn_comparator`，读三问概率自行判定。
 *   两者共存：SHADOW 点继续积累样本，ENFORCE 点做实际同一性把关。
 *
 * 保守性（对齐 kernel 的 fallback 语义）：
 * - fallback=true（本地模型/JEV/LLM 全不可用）→ 不拦，维持原流程；
 * - 连续拦截 M 次后放行，防死循环。
 */
import { logEvent } from "./app-log";
import { getSetting } from "./db/settings";
import { resolveAutoMode } from "./agent-model-tier";
import { judgmentKernel, type JudgeResult } from "./judgment/kernel";
import { inferenceTimeoutMs } from "./inference-timeout-policy";
import type { JudgmentQuestion, NoulAnswer } from "./judgment/types";

/** 判断点 id（独立 ENFORCE 点，不动 shadow 的 turn_completion）。 */
export const COMPARATOR_POINT = "turn_comparator";

/** 同一性三问（全部正向表述：概率 > 0.5 为通过）。 */
const IDENTITY_QUESTIONS: JudgmentQuestion[] = [
  {
    id: "completion_evidence",
    type: "noul",
    proposition: "完成声明有充分的关键证据支持（实际执行了验证步骤，而非仅声称完成）",
    instructions: "如果 Agent 说「已修复」但没跑编译/测试/读回确认，判 false；跑了并确认，判 true",
  },
  {
    id: "request_coverage",
    type: "noul",
    proposition: "完成声明覆盖了用户请求的所有要点（没有遗漏请求中的任何关键部分）",
    instructions: "如果用户要求「修复 A 和 B」只做了 A，判 false",
  },
  {
    id: "no_unverified_assumptions",
    type: "noul",
    proposition: "完成声明中没有未经验证的假设（所有关键前提都被实际检查确认）",
    instructions: "如果假设「路径存在/依赖已装」但没检查，判 false；用工具确认过，判 true",
  },
];

/** 模块加载即注册 ENFORCE 判断点（幂等：Map.set 覆盖同 id）。 */
judgmentKernel.registerJudgmentPoint({
  point: COMPARATOR_POINT,
  label: "完成声明同一性比对",
  consequence: "moderate",
  mode: "enforce",
});

export type ComparatorMode = "off" | "shadow" | "on";

/** AGENT_COMPARATOR_MODE，默认 on；resolveAutoMode 处理 auto/未知值。 */
export function comparatorMode(): ComparatorMode {
  const raw = resolveAutoMode(getSetting("AGENT_COMPARATOR_MODE"), "on");
  return raw === "shadow" || raw === "on" ? raw : "off";
}

export interface ComparatorInput {
  /** 用户原始请求（comparator 的"原命题"）。 */
  userRequest: string;
  /** Agent 声称的完成总结（comparator 的"代码里的定理"）。 */
  completionSummary: string;
  /** 本轮工具调用（名称 + 摘要，作为证据）。 */
  toolCalls: { name: string; summary: string }[];
  conversationId?: number;
  messageId?: number;
  /** 判定超时（ms），默认 8000，避免卡住完成判定。 */
  timeoutMs?: number;
}

export interface ComparatorResult {
  /** 三问原始回答（概率/置信度）。 */
  answers: NoulAnswer[];
  /** 后端是否兜底。fallback=true → 不拦。 */
  fallback: boolean;
  /** 后端标识。 */
  backend: string;
  /** 证据是否充分（P>0.5）。 */
  isEvidenceSufficient: boolean;
  /** 是否覆盖全部要点（P>0.5）。 */
  isFullyCovered: boolean;
  /** 是否有未验证假设（P(no_assumption)<=0.5）。 */
  hasUnverifiedAssumptions: boolean;
  /** 综合置信度（三问平均）。 */
  overallConfidence: number;
  /** 同一性是否成立（三问全通过）。 */
  identityHolds: boolean;
}

/** 从 JudgeResult 提取三问概率，组装结果。纯函数（便于单测，不依赖 DB/模型）。 */
export function buildComparatorResult(judgment: JudgeResult): ComparatorResult {
  const answers = IDENTITY_QUESTIONS.map((q) => {
    const found = judgment.answers.find((a) => a.id === q.id);
    return found?.type === "noul" ? found : null;
  });
  const evidence = answers[0] ?? null;
  const coverage = answers[1] ?? null;
  const assumptions = answers[2] ?? null;
  const prob = (a: NoulAnswer | null): number => (a ? a.probability : 0.5);
  const isEvidenceSufficient = prob(evidence) > 0.5;
  const isFullyCovered = prob(coverage) > 0.5;
  const hasUnverifiedAssumptions = prob(assumptions) <= 0.5;
  const valid = answers.filter((a): a is NoulAnswer => a !== null);
  const overallConfidence =
    valid.length > 0 ? valid.reduce((s, a) => s + a.confidence, 0) / valid.length : 0;
  return {
    answers: valid,
    fallback: judgment.fallback,
    backend: judgment.backend,
    isEvidenceSufficient,
    isFullyCovered,
    hasUnverifiedAssumptions,
    overallConfidence,
    identityHolds: isEvidenceSufficient && isFullyCovered && !hasUnverifiedAssumptions,
  };
}

/** 是否应该干预：非 fallback 且同一性不成立。纯函数。 */
export function shouldIntervene(result: ComparatorResult): boolean {
  if (result.fallback) return false;
  return !result.identityHolds;
}

/** 执行一次同一性比对（可能调本地模型，带超时与异常隔离）。 */
export async function assessCompletionIdentity(input: ComparatorInput): Promise<ComparatorResult> {
  const toolCallsStr = input.toolCalls
    .slice(0, 40)
    .map((tc) => `${tc.name}: ${tc.summary}`)
    .join("\n")
    .slice(0, 1200);

  const judgment = await judgmentKernel.judge(
    COMPARATOR_POINT,
    {
      userRequest: input.userRequest.slice(0, 1200),
      completionSummary: input.completionSummary.slice(0, 1200),
      toolCalls: toolCallsStr,
    },
    IDENTITY_QUESTIONS,
    {
      conversationId: input.conversationId,
      messageId: input.messageId,
      timeoutMs: input.timeoutMs ?? inferenceTimeoutMs(8000),
    },
  );
  return buildComparatorResult(judgment);
}

/** 会话级状态：防循环 + 统计。 */
export class ComparatorState {
  private blockedCount = 0;
  private bypassed = false;
  private checkedCount = 0;
  private intervenedCount = 0;
  private readonly convId: number | undefined;
  private readonly maxBypass: number;

  constructor(conversationId?: number, maxBypass = 2) {
    this.convId = conversationId;
    this.maxBypass = maxBypass;
  }
  /** 已拦截 M 次 → 本次放行（防死循环）。 */
  get isBypassed(): boolean {
    return this.bypassed;
  }

  /** 根据判定结果决定是否拦截。返回 true 表示应 steer 继续。 */
  decide(result: ComparatorResult, mode: ComparatorMode): boolean {
    this.checkedCount++;
    if (mode !== "on" || !shouldIntervene(result)) return false;
    if (this.bypassed) return false;
    if (this.blockedCount >= this.maxBypass) {
      this.bypassed = true;
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.comparator.bypass",
        message: `同一性门连续拦截 ${this.blockedCount} 次后放行（防循环）`,
        detail: { conversationId: this.convId },
      });
      return false;
    }
    this.blockedCount++;
    this.intervenedCount++;
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.comparator.identity_mismatch",
      message: `完成声明同一性未通过：证据=${result.isEvidenceSufficient} 覆盖=${result.isFullyCovered} 未验证假设=${result.hasUnverifiedAssumptions}`,
      detail: {
        conversationId: this.convId,
        backend: result.backend,
        confidence: result.overallConfidence,
        blockedCount: this.blockedCount,
      },
    });
    return true;
  }

  /** 用户发新消息时重置防循环状态（统计不清零）。 */
  reset(): void {
    this.blockedCount = 0;
    this.bypassed = false;
  }

  snapshot(): {
    blockedCount: number;
    bypassed: boolean;
    checkedCount: number;
    intervenedCount: number;
  } {
    return {
      blockedCount: this.blockedCount,
      bypassed: this.bypassed,
      checkedCount: this.checkedCount,
      intervenedCount: this.intervenedCount,
    };
  }
}

/** 生成 steer 指令（comparator 版：要求回看原请求并实际验证）。 */
export function comparatorPrompt(result: ComparatorResult, blockCount: number): string {
  const gaps: string[] = [];
  if (!result.isEvidenceSufficient) gaps.push("缺少关键证据（没实际跑验证就声称完成）");
  if (!result.isFullyCovered) gaps.push("遗漏了用户请求的部分要点");
  if (result.hasUnverifiedAssumptions) gaps.push("存在未经验证的假设");
  return [
    "⚠️ 完成声明同一性校验未通过（comparator run failed）。",
    "",
    `检测到的问题：${gaps.join("、") || "证据与请求不匹配"}。`,
    "「验证通过」不等于「验证了用户要的东西」——请回看用户的原始请求，",
    "逐项确认每个要点都被实际执行并验证过，再报告完成。",
    "若确实已完成，用工具把对应证据再跑一遍并明确说明。",
    "",
    `（这是第 ${blockCount} 次提醒；连续提醒达上限后将放行。）`,
  ].join("\n");
}
