/**
 * JudgmentKernel —— 判断内核核心模块。
 *
 * 位置：`src/bun/judgment/`（主进程内，不碰 `shared/` 的 electrobun 红线）。
 *
 * 架构（三层分工，对齐 mu / FutureCraft）：
 * - Deterministic Runtime（硬约束/权限/沙箱）→ permissions.ts / agent-sandbox.ts
 * - **Judgment Layer（语义判断·分桶·风险信号·不确定性）→ 这里**
 * - Generative Intelligence（开放推理）→ agent.ts / chat.ts
 *
 * 核心契约：
 *   SystemOneRequest { point, state, questions[] }
 *   → SystemOneResult  { answers[], backend, judgeVersion, latencyMs, fallback }
 *
 * 闭环：Model proposes → Judge evaluates → **Policy permits** → Runtime executes → World verifies
 *
 * 设计原则（从文章提炼）：
 * 1. 模型不拿权限：Judge 只提"判断/证据"，`policy.denies` 与 `agent-alignment-guard` 仍是终判；
 * 2. 概率 = 证据 ≠ 授权：confidence 阈值按动作后果分档；
 * 3. 固定修订与校准参数：judgeVersion 锁模型版本+温度；
 * 4. 先 Shadow 再 ENFORCE：新判断点先只记 Ledger 不拦；
 * 5. 复用不重写：agent_events / 权限 / 沙箱 / 对齐宪章 / KB 排序全部保留。
 *
 * 用法：
 * ```ts
 * import { judgmentKernel } from "./judgment/kernel";
 *
 * const result = await judgmentKernel.judge("tool_risk_gate", {
 *   toolName: "bash",
 *   command: "rm -rf /",
 *   userRequest: "清理临时文件",
 * }, [
 *   { id: "q1", type: "noul", proposition: "用户明确要求执行此命令" },
 * ]);
 * // result.answers[0].probability → 0.1 (低 → 可能不是用户要求的)
 * ```
 */
import { logEvent } from "../app-log";
import { getSetting } from "../db/settings";
import { runBackends } from "./backends";
import { recordJudgment } from "./ledger";
import {
  applyPolicy,
  DEFAULT_THRESHOLDS,
  type JudgmentMode,
  type JudgmentPointConfig,
  type JudgmentPolicyAction,
  type JudgmentQuestion,
  type SystemOneRequest,
  type SystemOneResult,
} from "./types";

// ── 判断点注册表 ─────────────────────────────────────────────────────

const pointRegistry = new Map<string, JudgmentPointConfig>();

/** 注册一个判断点。 */
export function registerJudgmentPoint(config: JudgmentPointConfig): void {
  pointRegistry.set(config.point, config);
}

/** 获取判断点配置，不存在则返回 null。 */
export function getPointConfig(point: string): JudgmentPointConfig | null {
  return pointRegistry.get(point) ?? null;
}

/** 更新判断点模式（运行时切换 Shadow ↔ ENFORCE）。 */
export function setPointMode(point: string, mode: JudgmentMode): void {
  const config = pointRegistry.get(point);
  if (config) {
    config.mode = mode;
  }
}

/** 判断点是否启用。 */
export function isPointEnabled(point: string): boolean {
  const config = pointRegistry.get(point);
  if (!config) return false;
  if (config.enabled === false) return false;
  // 全局开关（settings 里的 AGENT_JUDGMENT_KERNEL）默认开
  const globalSetting = getSetting("AGENT_JUDGMENT_KERNEL");
  if (globalSetting === "off") return false;
  return true;
}

// ── 核心判定 ─────────────────────────────────────────────────────────

export interface JudgeOptions {
  conversationId?: number;
  messageId?: number;
  /** 超时（ms）。 */
  timeoutMs?: number;
}

export interface JudgeResult extends SystemOneResult {
  /** 每个问题的策略动作。 */
  policies: JudgmentPolicyAction[];
}

/**
 * 执行一次判定：拿问题列表 → 选后端 → 应用策略 → 落 Ledger。
 *
 * 这是整个模块的入口。调用方只需要提供判断点 id、上下文状态和问题列表，
 * 内部自动完成：
 * 1. 查判断点配置（模式/阈值/是否启用）；
 * 2. 依次尝试后端（本地模型 → JEV → LLM 兜底 → 规则回退）；
 * 3. 把概率翻译成策略动作（allow/review/deny/pass）；
 * 4. 逐条落 Ledger（无论 SHADOW 还是 ENFORCE 都记）。
 *
 * 返回的 JudgeResult 包含：
 * - answers：每个问题的回答（概率/分布/评分）；
 * - policies：每个问题的策略动作；
 * - backend / judgeVersion / fallback / latencyMs：元数据。
 *
 * 调用方根据 policies 决定是否干预：
 * - "pass" = 不做任何干预，维持原流程；
 * - "allow" = Judge 认为安全/相关/充分，可以自动放行；
 * - "review" = 置信度不够高，走人工复核或回退原目录；
 * - "deny" = Judge 判定高风险/不相关/不充分，但终判仍是硬约束。
 */
export async function judge(
  point: string,
  state: Record<string, string>,
  questions: JudgmentQuestion[],
  options?: JudgeOptions,
): Promise<JudgeResult> {
  // 判断点未注册或未启用 → 直接 pass
  const config = pointRegistry.get(point);
  if (!config || !isPointEnabled(point)) {
    return makePassResult(questions);
  }

  const thresholds = config.thresholds ?? DEFAULT_THRESHOLDS[config.consequence];

  const request: SystemOneRequest = {
    point,
    state,
    questions,
    timeoutMs: options?.timeoutMs,
  };

  const startTime = Date.now();
  const { answers, backend, judgeVersion, fallback } = await runBackends(request);
  const latencyMs = Date.now() - startTime;

  const result: SystemOneResult = {
    answers:
      answers.length === questions.length
        ? answers
        : questions.map((q) => {
            const idx = answers.findIndex((a) => a.id === q.id);
            return idx >= 0 ? answers[idx]! : makePassAnswer(q);
          }),
    backend,
    judgeVersion,
    latencyMs,
    fallback,
  };

  // 应用策略
  const policies: JudgmentPolicyAction[] = result.answers.map((answer) => {
    if (fallback) return "pass";
    return applyPolicy(answer.confidence, thresholds, config.mode);
  });

  // 落 Ledger
  recordJudgment(request, result, policies, options?.conversationId, options?.messageId);

  // 日志（SHADOW 或首次 ENFORCE 都记，方便回看）
  logEvent({
    level: "info",
    source: "agent",
    event: `judgment.${point}`,
    message: `backend=${backend} fallback=${fallback} policies=${policies.join(",")} latency=${latencyMs}ms`,
  });

  return { ...result, policies };
}

// ── 预定义判断点 ─────────────────────────────────────────────────────

/**
 * 注册规划中定义的判断点。
 *
 * 对应文档 §3.2 / §3.3 的判断点：
 * - tool_risk_gate：工具调用语义风险门
 * - compaction_relevance：上下文压缩按目标语义筛选
 * - rag_sufficiency：RAG 充分性判断
 * - rag_verification：RAG 结论验证
 * - memory_worth：记忆值不值得长期记
 * - turn_completion：Agent 自检闭环
 *
 * 全部默认 SHADOW 模式（只记不拦），跑够样本再转 ENFORCE。
 */
export function registerBuiltinPoints(): void {
  // §3.2.1 工具调用语义风险门
  registerJudgmentPoint({
    point: "tool_risk_gate",
    label: "工具调用语义风险门",
    consequence: "severe",
    mode: "shadow",
  });

  // §3.2.2 上下文压缩按目标语义筛选
  registerJudgmentPoint({
    point: "compaction_relevance",
    label: "上下文压缩语义筛选",
    consequence: "moderate",
    mode: "shadow",
  });

  // §3.2.3 RAG 充分性
  registerJudgmentPoint({
    point: "rag_sufficiency",
    label: "RAG 充分性判断",
    consequence: "moderate",
    mode: "shadow",
  });

  // §3.2.3 RAG 验证
  registerJudgmentPoint({
    point: "rag_verification",
    label: "RAG 结论验证",
    consequence: "moderate",
    mode: "shadow",
  });

  // §3.3.1 记忆 worth
  registerJudgmentPoint({
    point: "memory_worth",
    label: "记忆价值评分",
    consequence: "trivial",
    mode: "shadow",
  });

  // §3.3.2 Agent 自检闭环
  registerJudgmentPoint({
    point: "turn_completion",
    label: "Agent 自检闭环",
    consequence: "moderate",
    mode: "shadow",
  });
}

// ── 辅助 ────────────────────────────────────────────────────────────

function makePassResult(questions: JudgmentQuestion[]): JudgeResult {
  return {
    answers: questions.map(makePassAnswer),
    backend: "rule_fallback",
    judgeVersion: "n/a",
    latencyMs: 0,
    fallback: true,
    policies: questions.map(() => "pass" as JudgmentPolicyAction),
  };
}

function makePassAnswer(q: JudgmentQuestion): SystemOneResult["answers"][number] {
  switch (q.type) {
    case "noul":
      return { id: q.id, type: "noul", probability: 0.5, confidence: 0 };
    case "choice":
      return {
        id: q.id,
        type: "choice",
        distribution: Object.fromEntries(q.candidates.map((c) => [c.id, 1 / q.candidates.length])),
        topId: q.candidates[0]?.id ?? "",
        confidence: 0,
      };
    case "score":
      return { id: q.id, type: "score", value: q.scale[0]?.value ?? 0, confidence: 0 };
  }
}

// ── 导出 ────────────────────────────────────────────────────────────

/** 模块级单例。 */
export const judgmentKernel = {
  judge,
  registerJudgmentPoint,
  registerBuiltinPoints,
  getPointConfig,
  setPointMode,
  isPointEnabled,
};

// 应用启动时注册内置判断点
registerBuiltinPoints();
