/**
 * KI 执行期关口统一接线适配层（agent 执行链路的接入点）。
 *
 * 把两个 KI 借鉴能力接进 Agent 主循环的 onToolCall 钩子：
 * - 点2 静默错误判据：对工具调用产物的数值字段跑 plausibility-gate，产出诊断（症状）。
 * - 点1 执行期里程碑：对调用方提供的里程碑序列做 fail-closed 推进判定。
 *
 * 攒数据期稳态（关键设计）：
 * - 开关 AGENT_KI_GATES_MODE 默认 off —— 关闭时所有函数立即返回空结果，零行为改变。
 * - shadow 模式：只产出诊断供调用方 logEvent 记录，不阻断、不改工具结果。
 * - on 模式：调用方可据 `blocked` 决定是否拦截；本模块自身永不抛错、永不改数据。
 * - 默认无领域参数注入 → plausibility 判据全部跳过（无 numericRange/unit/conservation/bounds
 *   时不产生失败），因此刚接上时对现有工具链完全透明。
 *
 * 领域参数由调用方按需注入（EDA 的电气约束、BMS 的电池参数等）——与文章的
 * 「上面 Agent 可换、下面模型可换、中间协议不变」同构。
 */
import { getSetting } from "./db/settings";
import {
  runPlausibilityChecks,
  DEFAULT_PLAUSIBILITY_CHECKS,
  type Artifact,
  type DomainParams,
  type PlausibilityCheck,
  type PlausibilityReport,
} from "./plausibility-gate";
import {
  advanceWorkflow,
  evaluateMilestone,
  type Milestone,
  type MilestoneEvaluation,
  type AdvanceDecision,
} from "./workflow-milestone-gate";

export type KIGatesMode = "off" | "shadow" | "on";

/** 读取 KI 关口模式；缺省/非法值一律 off（fail-closed）。 */
export function kiGatesMode(): KIGatesMode {
  const raw = getSetting("AGENT_KI_GATES_MODE");
  return raw === "shadow" || raw === "on" ? raw : "off";
}

type ObserveToolCallInputBase = {
  /** 工具名（诊断上下文用）。 */
  toolName: string;
  /** 工具产出的数值产物；无法提取数值时传 null，判据整体跳过。 */
  artifact: Artifact | null;
  /** 领域参数；缺省为空（判据全跳过）。 */
  params?: DomainParams;
  /** 自定义判据集；缺省用内置四关口。 */
  checks?: readonly PlausibilityCheck[];
};

/** 工具调用观测输入。modeOverride 仅供测试注入，生产不传。 */
export type ObserveToolCallInput = ObserveToolCallInputBase & { modeOverride?: KIGatesMode };

/** 工具调用观测结果。 */
export type ObserveToolCallResult = {
  mode: KIGatesMode;
  /** 是否运行了判据（off 或 artifact=null 时为 false）。 */
  evaluated: boolean;
  /** 合理性报告（evaluated=true 时有值）。 */
  report?: PlausibilityReport;
  /** 是否存在静默错误症状（判据失败）。 */
  suspicious: boolean;
};

const DISABLED_OBSERVE: ObserveToolCallResult = { mode: "off", evaluated: false, suspicious: false };

/**
 * 从工具结果里保守提取数值产物。仅当结果文本整体就是一个数值时产出 artifact，
 * 避免从大段文本里误抓数字造成误报。提取不到返回 null（判据整体跳过）。
 * 纯函数，零 IO。
 */
export function extractNumericArtifact(result: unknown): Artifact | null {
  let text: string;
  if (result && typeof result === "object") {
    const content = (result as { content?: { type?: string; text?: string }[] }).content;
    if (!Array.isArray(content)) return null;
    text = content
      .map((c) => (typeof c?.text === "string" ? c.text : ""))
      .filter(Boolean)
      .join("\n")
      .trim();
  } else if (typeof result === "number" || typeof result === "string") {
    text = String(result).trim();
  } else {
    return null;
  }
  // 整体必须是纯数值（可带负号/小数点），否则不提取
  if (!/^-?\d+(?:\.\d+)?$/.test(text)) return null;
  const value = Number(text);
  return Number.isFinite(value) ? { value } : null;
}

/**
 * 在 onToolCall 钩子里观测工具产物。
 * - 关闭 / 无数值产物 → 直接返回，零开销。
 * - 判据异常被 runPlausibilityChecks 内部捕获；这里再包一层双保险，绝不向外抛。
 */
export function observeToolCall(input: ObserveToolCallInput): ObserveToolCallResult {
  const mode = input.modeOverride ?? kiGatesMode();
  if (mode === "off" || input.artifact === null) return { ...DISABLED_OBSERVE, mode };
  try {
    const report = runPlausibilityChecks(
      input.artifact,
      input.params ?? {},
      input.checks ?? DEFAULT_PLAUSIBILITY_CHECKS,
    );
    return { mode, evaluated: true, report, suspicious: !report.ok };
  } catch {
    return { mode, evaluated: false, suspicious: false };
  }
}

/** 里程碑推进输入（调用方提供领域里程碑序列与上下文）。modeOverride 仅供测试注入。 */
export type CheckMilestoneInput<Ctx> = {
  milestones: readonly Milestone<Ctx>[];
  currentId: string;
  context: Ctx;
  modeOverride?: KIGatesMode;
};

/** 里程碑推进结果。 */
export type CheckMilestoneResult = {
  mode: KIGatesMode;
  evaluated: boolean;
  currentEvaluation?: MilestoneEvaluation;
  advance?: AdvanceDecision;
  /** 当前关是否未通过（on 模式下调用方可据此拦截推进）。 */
  blocked: boolean;
};

/** 单里程碑评估（不推进），供只想看当前关诊断的调用方使用。 */
export function evaluateCurrentMilestone<Ctx>(
  input: CheckMilestoneInput<Ctx>,
): { mode: KIGatesMode; evaluated: boolean; evaluation?: MilestoneEvaluation } {
  const mode = input.modeOverride ?? kiGatesMode();
  if (mode === "off") return { mode, evaluated: false };
  try {
    const milestone = input.milestones.find((m) => m.id === input.currentId);
    if (!milestone) return { mode, evaluated: false };
    return { mode, evaluated: true, evaluation: evaluateMilestone(milestone, input.context) };
  } catch {
    return { mode, evaluated: false };
  }
}

/**
 * 判断能否推进到下一关（fail-closed）。关闭时 evaluated=false、blocked=false。
 */
export function checkMilestoneAdvance<Ctx>(input: CheckMilestoneInput<Ctx>): CheckMilestoneResult {
  const mode = input.modeOverride ?? kiGatesMode();
  if (mode === "off") return { mode, evaluated: false, blocked: false };
  try {
    const advance = advanceWorkflow(input.milestones, input.currentId, input.context);
    return {
      mode,
      evaluated: true,
      advance,
      blocked: !advance.allow,
    };
  } catch {
    return { mode, evaluated: false, blocked: false };
  }
}
