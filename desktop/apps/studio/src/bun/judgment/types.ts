/**
 * JudgmentKernel 类型定义 —— 三类 typed 决策原语（noul / choice / score）。
 *
 * 对齐 mu / Liquid d1 / Jev 的核心抽象：Agent 里大量"小判断"不该要么写死规则、
 * 要么反复调大模型 —— 它们应该被抽象成一层快速、廉价、校准过的"判断内核"，
 * 由程序拿着它的输出去做分支。
 *
 * 三类原语：
 * - noul   ：是/否概率（单次前向 → P(true)），适合"是否相关 / 是否充分 / 该不该执行"；
 * - choice ：多选项分布（P(option_i)），适合"选哪个工具 / 继续搜还是生成回答"；
 * - score  ：有序评分（标量 + 置信度），适合"内容质量分 / 相关度分"。
 *
 * 设计原则（从文章提炼）：
 * 1. 概率 = 证据 ≠ 授权：confidence 阈值按动作后果分档，不由模型小数位决定；
 * 2. 固定修订与校准参数：judgeVersion 锁模型版本+温度，升级=显式变更；
 * 3. 先 Shadow 再 ENFORCE：新判断点先只记 Ledger 不拦，跑够样本再转正；
 * 4. 复用不重写：权限/沙箱/对齐宪章仍是最终闸门，Judge 只"提判断/给证据"。
 */

// ── 原语类型 ────────────────────────────────────────────────────────

/** 决策原语类型：noul（是/否）/ choice（多选）/ score（评分）。 */
export type PrimitiveType = "noul" | "choice" | "score";

// ── 问题定义 ────────────────────────────────────────────────────────

/** noul 问题：判定一个命题为真的概率。 */
export interface NoulQuestion {
  id: string;
  type: "noul";
  /** 要判定的命题（自然语言陈述）。 */
  proposition: string;
  /** 判定指引（给 Judge 的上下文/标准说明）。 */
  instructions?: string;
}

/** choice 问题：在有限候选集中选一个，给出概率分布。 */
export interface ChoiceQuestion {
  id: string;
  type: "choice";
  /** 选择场景描述。 */
  prompt: string;
  /** 候选项：id 由调用方定义，text 是给 Judge 看的描述。 */
  candidates: { id: string; text: string }[];
  /** 选择指引（可选）。 */
  instructions?: string;
}

/** score 问题：对目标打一个有序评分。 */
export interface ScoreQuestion {
  id: string;
  type: "score";
  /** 评分对象描述。 */
  target: string;
  /** 评分量表（如 1-5），分数按顺序对应 descriptions。 */
  scale: { value: number; description: string }[];
  /** 评分指引（可选）。 */
  instructions?: string;
}

/** 联合类型：一个问题可以是三种原语之一。 */
export type JudgmentQuestion = NoulQuestion | ChoiceQuestion | ScoreQuestion;

// ── 回答定义 ────────────────────────────────────────────────────────

/** noul 回答：P(true) + 置信度。 */
export interface NoulAnswer {
  id: string;
  type: "noul";
  /** 命题为真的概率（0~1）。 */
  probability: number;
  /** 校准置信度（0~1）。 */
  confidence: number;
}

/** choice 回答：每个候选 id → 概率 + 置信度。 */
export interface ChoiceAnswer {
  id: string;
  type: "choice";
  /** 每个候选 id → 概率（0~1，总和 ≈ 1）。 */
  distribution: Record<string, number>;
  /** 首选候选 id（概率最大者）。 */
  topId: string;
  /** 校准置信度（= 最大概率）。 */
  confidence: number;
}

/** score 回答：标量评分 + 置信度。 */
export interface ScoreAnswer {
  id: string;
  type: "score";
  /** 评分值（在 scale 范围内）。 */
  value: number;
  /** 校准置信度（0~1）。 */
  confidence: number;
}

/** 联合类型：一个回答对应一种原语。 */
export type JudgmentAnswer = NoulAnswer | ChoiceAnswer | ScoreAnswer;

// ── 请求 / 响应 ──────────────────────────────────────────────────────

/**
 * System-1 请求：把若干问题打包一次评估（减少推理轮次）。
 *
 * state 是调用方提供的上下文键值对（任务目标、约束、工具名等），
 * 不假定结构 —— 后端按自己的能力消费。
 */
export interface SystemOneRequest {
  /** 判断点标识（如 "tool_risk_gate" / "compaction_relevance"）。 */
  point: string;
  /** 上下文状态（键值对）。 */
  state: Record<string, string>;
  /** 本次要问的问题列表。 */
  questions: JudgmentQuestion[];
  /** 超时（ms），后端自行钳位。 */
  timeoutMs?: number;
}

/**
 * System-1 响应：每个问题一个回答，外加元数据。
 *
 * fallback 标识本次结果是否来自兜底后端（规则/默认值）——
 * 调用方据此决定是否走人工复核或维持原流程。
 */
export interface SystemOneResult {
  /** 每个问题的回答，与 request.questions 一一对应。 */
  answers: JudgmentAnswer[];
  /** 判定后端标识：local_model / llm_fallback / rule_fallback / jev。 */
  backend: JudgmentBackend;
  /** Judge 模型版本（固定修订标识，升级时显式变更）。 */
  judgeVersion: string;
  /** 本次总耗时（ms）。 */
  latencyMs: number;
  /** 是否来自兜底链路（true = 结果可信度打折，调用方应维持原流程）。 */
  fallback: boolean;
}

// ── 后端与模式 ──────────────────────────────────────────────────────

/** 判定后端类型。 */
export type JudgmentBackend = "local_model" | "jev" | "llm_fallback" | "rule_fallback";

/** 判断点运行模式：SHADOW（只记不拦）/ ENFORCE（按策略采用）。 */
export type JudgmentMode = "shadow" | "enforce";

/**
 * 判断点策略：把概率翻译成动作。
 *
 * - allow   ：放行（Judge 认为安全 / 相关 / 充分）；
 * - review  ：人工复核（置信度不够高，走原流程的 ask 路径）；
 * - deny    ：拒绝（Judge 判定高风险 / 不相关 / 不充分，但 deny 只是"信号"
 *   终判仍是 permissions.ts / alignment-guard 的硬约束）；
 * - pass    ：维持原流程（Shadow 模式或 fallback 时）。
 */
export type JudgmentPolicyAction = "allow" | "review" | "deny" | "pass";

/** 按动作后果分档的置信度阈值。 */
export interface ConfidenceThresholds {
  /** 高于此阈值 → allow（自动放行）。 */
  autoAllow: number;
  /** 低于此阈值 → 维持原流程（pass），不做任何干预。 */
  reviewFloor: number;
  /** 介于两者之间 → review（走人工/原流程）。 */
  // reviewFloor < confidence < autoAllow → review
}

/** 动作后果等级（风险来自后果，不来自模型小数位）。 */
export type ConsequenceLevel = "trivial" | "moderate" | "severe" | "catastrophic";

/** 默认阈值表（按后果等级分档）。 */
export const DEFAULT_THRESHOLDS: Record<ConsequenceLevel, ConfidenceThresholds> = {
  trivial: { autoAllow: 0.6, reviewFloor: 0.3 },
  moderate: { autoAllow: 0.75, reviewFloor: 0.4 },
  severe: { autoAllow: 0.85, reviewFloor: 0.5 },
  catastrophic: { autoAllow: 0.95, reviewFloor: 0.6 },
};

/**
 * 把概率 + 置信度翻译成策略动作。
 *
 * 核心原则：概率 = 证据 ≠ 授权。Judge 只提"判断/证据"，
 * `permissions.ts` 的 `policy.denies` 与 `agent-alignment-guard` 的
 * 硬约束仍是最终闸门。
 */
export function applyPolicy(
  confidence: number,
  thresholds: ConfidenceThresholds,
  mode: JudgmentMode,
): JudgmentPolicyAction {
  if (mode === "shadow") return "pass";
  if (confidence >= thresholds.autoAllow) return "allow";
  if (confidence < thresholds.reviewFloor) return "pass";
  return "review";
}

// ── 判断点注册 ──────────────────────────────────────────────────────

/**
 * 判断点定义：每个"小判断"注册一个 point，带自己的阈值和模式。
 *
 * 注册后可通过 `judgmentKernel.judge(point, state, questions)` 调用，
 * 内部自动查 Ledger、选后端、应用策略。
 */
export interface JudgmentPointConfig {
  /** 判断点标识。 */
  point: string;
  /** 显示名（日志/审计用）。 */
  label: string;
  /** 动作后果等级。 */
  consequence: ConsequenceLevel;
  /** 运行模式。 */
  mode: JudgmentMode;
  /** 自定义阈值（覆盖默认）。 */
  thresholds?: ConfidenceThresholds;
  /** 是否启用（false = 直接 pass，不调后端）。 */
  enabled?: boolean;
}
