/**
 * 组织任务的状态机（纯数据 + 纯函数，主进程与 webview 共用）。
 *
 * 放在 shared 的原因：主进程（org-tasks）与界面（org-manage-view）必须看到同一张迁移表。
 * 各写一份迟早会漂移——界面给出的选项后端不认，或者后端放行了界面以为走不通的路。
 * 这里不能 import 任何带数据库 / Node 依赖的模块。
 */
export const ORG_TASK_STATUSES = [
  "pending",
  "in_progress",
  "awaiting_review",
  "completed",
  "failed",
] as const;

export type OrgTaskFlowStatus = (typeof ORG_TASK_STATUSES)[number];

/** 运行时校验状态字符串：RPC 与跨机调用方传来的都是不可信输入。 */
export function isOrgTaskStatus(value: unknown): value is OrgTaskFlowStatus {
  return typeof value === "string" && (ORG_TASK_STATUSES as readonly string[]).includes(value);
}

/**
 * 允许的状态迁移：
 *
 *   pending → in_progress → awaiting_review → completed
 *      │            │      └─────── ↺ ────────┘
 *      └────────────┴────────── failed ◄────────
 *
 * - pending 不能直接完成：必须先有人认领，任务才有负责人；
 * - awaiting_review 可退回 in_progress（验收不通过）；
 * - completed / failed 是终态。
 */
const ALLOWED_TRANSITIONS: Record<OrgTaskFlowStatus, readonly OrgTaskFlowStatus[]> = {
  pending: ["failed"],
  in_progress: ["awaiting_review", "completed", "failed"],
  awaiting_review: ["in_progress", "completed", "failed"],
  completed: [],
  failed: [],
};

/** 某状态下还能流转到哪些状态（界面据此生成下拉选项）。 */
export function nextOrgTaskStatuses(from: OrgTaskFlowStatus): readonly OrgTaskFlowStatus[] {
  return ALLOWED_TRANSITIONS[from];
}

export function isOrgTaskTerminal(status: OrgTaskFlowStatus): boolean {
  return ALLOWED_TRANSITIONS[status].length === 0;
}

export function canTransitionOrgTask(from: OrgTaskFlowStatus, to: OrgTaskFlowStatus): boolean {
  return ALLOWED_TRANSITIONS[from].includes(to);
}
