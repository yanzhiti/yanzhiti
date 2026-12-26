/**
 * 执行期里程碑关口 —— 对应 KI（Knowledge Infrastructure）的 L2「分阶段领域协议」。
 *
 * 为什么存在：现有的 ts-write-gate / skills/write-gate 是「写盘门」——只在内容落盘的瞬间
 * 校验。KI 的 L2 是「往下走之前必须验什么，不过关就不许往前」，贯穿整个工作流：
 * 时空一致性、参数范围、守恒、输出边界，每一关都是推进的前置条件。把这道协议补到
 * 执行期，能拦住「每一步写盘都合法、但中间产物在领域上不成立」的静默错误。
 *
 * 边界（fail-closed / 默认不激活）：
 * - 纯函数、零 IO。不写盘、不调用模型、不改任何现有循环行为。
 * - 提供 API 供后续接入 Agent 执行序列；当前阶段只做能力与测试就绪（攒数据期不动核心）。
 * - 检查判定函数接收注入的上下文（领域参数、中间产物）——与 plausibility-gate 的领域参数
 *   注入天然对接：同一个上下文既喂给关口，也喂给合理性判据。
 * - 任一必过检查失败 → BLOCKED（保守）；缺少检查所需的上下文 → 视为失败（fail-closed）。
 */

/** 单个关口检查的判定结果。 */
export type CheckResult = { ok: boolean; reason?: string };

/** 一个关口检查：id 稳定标识，run 是纯判定函数。 */
export type MilestoneCheck<Ctx> = {
  id: string;
  /** 人类可读的「这一关验什么」。 */
  description: string;
  /** 判定函数；返回 ok=false 即阻塞推进。context 由调用方注入（领域参数/中间产物）。 */
  run: (context: Ctx) => CheckResult;
};

/** 一个里程碑：一组必须全部通过的关口。 */
export type Milestone<Ctx> = {
  id: string;
  name: string;
  /** 往下走之前必须全部通过的检查。 */
  requiredChecks: Array<MilestoneCheck<Ctx>>;
};

/** 单个里程碑的评估结果。 */
export type MilestoneEvaluation = {
  milestoneId: string;
  passed: boolean;
  /** 未通过的检查 id（fail-closed 依据）。 */
  failedChecks: string[];
  /** 未通过检查的原因（诊断用）。 */
  reasons: string[];
};

/**
 * 评估单个里程碑：逐项跑必过检查，全部通过才 passed。
 * 检查函数抛异常视为失败（fail-closed），不向外抛。
 */
export function evaluateMilestone<Ctx>(
  milestone: Milestone<Ctx>,
  context: Ctx,
): MilestoneEvaluation {
  const failedChecks: string[] = [];
  const reasons: string[] = [];
  for (const check of milestone.requiredChecks) {
    let result: CheckResult;
    try {
      result = check.run(context);
    } catch (e) {
      result = { ok: false, reason: `检查 ${check.id} 执行异常：${e instanceof Error ? e.message : String(e)}` };
    }
    if (!result.ok) {
      failedChecks.push(check.id);
      reasons.push(result.reason ?? `检查 ${check.id} 未通过`);
    }
  }
  return {
    milestoneId: milestone.id,
    passed: failedChecks.length === 0,
    failedChecks,
    reasons,
  };
}

/** 工作流推进判定结果。 */
export type AdvanceDecision = {
  /** 是否允许推进到下一关。 */
  allow: boolean;
  /** 目标里程碑 id（序列里的下一关）；已是最后一关时为 null。 */
  nextMilestoneId: string | null;
  /** 阻塞原因（来自当前关的评估）。 */
  blockedBy?: MilestoneEvaluation;
};

/**
 * 判断能否从当前里程碑推进到序列里的下一关。
 *
 * @param milestones 有序里程碑序列（按执行顺序）。
 * @param currentId 当前所处里程碑 id。
 * @param context 注入的检查上下文（领域参数/中间产物）。
 *
 * 语义：
 * - currentId 不在序列里 → 阻塞（fail-closed，未知状态不放行）。
 * - 当前关评估未通过 → 阻塞，返回 blockedBy。
 * - 当前关通过且还有下一关 → allow=true，nextMilestoneId=下一关 id。
 * - 当前关是最后一关 → allow=true，nextMilestoneId=null（工作流完成）。
 */
export function advanceWorkflow<Ctx>(
  milestones: readonly Milestone<Ctx>[],
  currentId: string,
  context: Ctx,
): AdvanceDecision {
  const index = milestones.findIndex((m) => m.id === currentId);
  if (index < 0) {
    return { allow: false, nextMilestoneId: null, blockedBy: {
      milestoneId: currentId,
      passed: false,
      failedChecks: ["unknown-milestone"],
      reasons: [`未知里程碑 ${currentId}，拒绝推进`],
    } };
  }
  const current = milestones[index]!;
  const evaluation = evaluateMilestone(current, context);
  if (!evaluation.passed) {
    return { allow: false, nextMilestoneId: null, blockedBy: evaluation };
  }
  const next = milestones[index + 1];
  return { allow: true, nextMilestoneId: next ? next.id : null };
}
