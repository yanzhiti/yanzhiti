/**
 * RSI 自进化引擎 — 共享类型契约。
 *
 * 移植自 YANZHITI07 `auto_evolve/engine`（L1 代码自改 + L2 策略优化 +
 * L3 架构搜索 + APEX 资产管线），按本项目的 TypeScript/Bun 体系重写。
 *
 * 约定：所有模块 no_raise（失败返回 discriminated union），不抛到调用方；
 * 所有路径以仓库根为基准的 posix 相对路径表示，落盘前经过边界校验。
 */

/** RSI 8 态状态机（IDLE→OBSERVING→REFLECTING→PROPOSING→VALIDATING→ADOPTING→SLEEPING→IDLE）。 */
export type RsiPhase =
  | "idle"
  | "observing"
  | "reflecting"
  | "proposing"
  | "validating"
  | "adopting"
  | "sleeping"
  | "halted";

export type Severity = "info" | "low" | "medium" | "high";

/** 观测阶段发现的弱点/改进机会。 */
export interface Weakness {
  id: string;
  source: string;
  /** 目标文件（仓库相对路径）或功能名。 */
  target: string;
  description: string;
  severity: Severity;
  evidence: string;
  suggestedDirection?: string;
  createdAt: string;
}

/** LLM 可生成的动作类型。 */
export type ActionType =
  | "modify_source_diff"
  | "improve_own_code"
  | "update_config"
  | "update_prompt"
  | "add_retry_rule"
  | "create_skill"
  | "enhance_observation"
  | "architecture_change";

/** 采纳前的改进候选。 */
export interface Proposal {
  id: string;
  action: ActionType;
  target: string;
  params: Record<string, unknown>;
  reason: string;
  confidence: number;
  /** 模型自评「本条提案能否通过验证门」（AHE 编辑契约账本的预测侧，仅审计不改裁决）。 */
  shouldAdopt?: boolean;
  source?: string;
  round?: number;
}

/** 单道验证门结果。 */
export interface GateResult {
  name: string;
  ok: boolean;
  reason: string;
}

/** 一次源码落地的结果。 */
export interface EvolutionResult {
  ok: boolean;
  round: number;
  file?: string;
  gates: GateResult[];
  reason: string;
  rollbackPerformed: boolean;
  testsPassed: number;
  testsTotal: number;
  elapsedMs: number;
  score: number;
  /** true=autoLand 关闭时只产出候选补丁、未落地源码。并入 candidates 不计入 adopted。 */
  candidateOnly?: boolean;
  /** 机器四件套裁决（true=机器认定可采纳）。 */
  machineShouldAdopt?: boolean;
  /** 机器裁决原因码（machine_verified_* / fitness_no_lift:* / …）。 */
  machineReason?: string;
  /** 首个拦路门/规则 ID（M-DIFF-SIZE / M-COMPLEXITY / MACHINE_GATE / …），供自适应门控统计。 */
  ruleId?: string;
  /** 本轮基准分（0 = 未评测）与分母（评测项数），供 champion 合入门比较。 */
  benchmarkScore?: number;
  benchmarkTotal?: number;
}

/** 一轮 RSI 循环的汇总。 */
export interface CycleResult {
  ok: boolean;
  round: number;
  phase: RsiPhase;
  observations: Weakness[];
  proposals: Proposal[];
  /** 真正落地并通过验证的改动（autoLand=1）。 */
  adopted: EvolutionResult[];
  /** 只产出候选补丁、未落地源码（autoLand=0）。 */
  candidates: EvolutionResult[];
  rejected: EvolutionResult[];
  reason: string;
  elapsedMs: number;
  metrics: Record<string, number>;
}

/** 可复用经验（历史模式注入 prompt，避免重复犯错）。 */
export interface Experience {
  pattern: string;
  applicableWhen: string;
  evidence: string;
  failureBoundary: string;
}

/** 谱系/存档条目。 */
export interface ArchiveEntry {
  id: string;
  round: number;
  file: string;
  action: ActionType;
  reason: string;
  adopted: boolean;
  score: number;
  gates: GateResult[];
  experience?: Experience;
  parent?: string;
  timestamp: string;
  /** LLM 自评「可采纳」（编辑契约账本的预测侧，只审计不改裁决）。 */
  llmShouldAdopt?: boolean;
  /** 机器四件套裁决（true=机器认定可采纳）。 */
  machineShouldAdopt?: boolean;
  /** 机器裁决原因码。 */
  machineReason?: string;
  /** 提案置信度（Brier 预测侧）。 */
  confidence?: number;
  /** 本轮基准分（0/缺省 = 未评测）。 */
  benchmarkScore?: number;
  /** 本轮基准分的分母（评测项数），用于分母可比性判断。 */
  benchmarkTotal?: number;
}

/** 路由层级（规则 / 轻 / 重 / 本地兜底）。 */
export type ModelTier = "rule" | "light" | "heavy" | "local";

/** L0–L4 进化权限层。 */
export type EvolutionLevel = "L0" | "L1" | "L2" | "L3" | "L4";

/** APEX 缺口类型。 */
export type GapType = "NEW_CAPABILITY" | "PROGRAM_DEGRADED" | "COMPOSITE_MISSING" | "NONE";

/** no_raise 风格的工具返回。 */
export type RsiResult<T> = { ok: true; data: T } | { ok: false; reason: string };

/** 本地模型端点描述。 */
export interface ModelEndpoint {
  baseUrl: string;
  model: string;
  apiKey: string;
  /** 发现来源：控制 socket / 设置 DB / 端口探测 / 显式配置。 */
  source: string;
}

/** 反馈事件（D1 工具失败 / A1 用户评分 / B1 压缩）。 */
export interface FeedbackEvent {
  id: string;
  kind: "tool_failure" | "user_rating" | "compaction" | "adoption" | "rejection" | "candidate";
  target: string;
  detail: string;
  rating?: number;
  timestamp: string;
}

/** 飞轮健康度快照（供 CLI / RPC / 仪表盘）。 */
export interface FlywheelSnapshot {
  running: boolean;
  phase: RsiPhase;
  round: number;
  totalCycles: number;
  adopted: number;
  rejected: number;
  rollbackCount: number;
  skillsExtracted: number;
  openCandidates: number;
  model: { available: boolean; source: string; model: string };
  levels: Record<EvolutionLevel, number>;
  budget: Record<string, number>;
  sandboxRoots: string[];
  /** AHE 编辑契约账本统计（自评 vs 机器裁决）。 */
  editContract?: Record<string, number | null>;
  /** 自适应门控治理器快照。 */
  governor?: {
    params: Record<string, number>;
    zeroAdoptStreak: number;
    guidance: string;
    enabled: boolean;
    lastAdjustments: Array<{ why: string; direction: number; changed: Record<string, [number, number]> }>;
  };
  /** 当前 champion（champion 合入门基准）。 */
  champion?: { entryId: string; file: string; benchmarkScore: number; benchmarkTotal: number; timestamp: string } | null;
  /** 进化锚点（本仓原创回归锁）活跃条数。 */
  anchors?: number;
  /** 失败账本概览（动作指纹 / blocked 签名 / blocked 目标）。 */
  failures?: { total: number; blockedSignatures: number; blockedTargets: number };
  /** 真实任务队列概览。 */
  taskQueue?: { total: number; pending: number; inProgress: number; resolved: number; failed: number };
  /** 能力工坊（Feature Foundry）账本概览。 */
  foundry?: { adopted: number; rejected: number };
}
