/**
 * P2 完成证据门**编排层**（W1–W2）：把现成的判定/接线纯函数接进真实运行时数据。
 *
 * 严格隔离（约束④）：
 * - 只读 agent_events / todo 数据，产出 evidenceState 派生值 + D8 审计事件结构；
 * - **不改 todo.status**（不落库、不写 status 枚举）、不改 doom 检测器任何输入；
 * - 本模块无副作用，所有写库（evidenceState 透传、D8 事件落库）由调用方 agent.ts 完成。
 *
 * 数据来源（形态4 铁律：证据必须来自模型不能直接写的通道）：
 * - 命令事实：agent_events 的 tool_end（bash），运行时记录，exitCode 由输出解析；
 * - 产物事实：fs 校验（存在/非空/结构），路径来自已确认提议（预注册）；
 * - 用户确认提议：agent_events 里 kind=completion_evidence 事件（本模块消费其结构）。
 */

import type { AgentEventRow } from "./agent";
import {
  evaluateCompletionEvidence,
  type CommandFact,
  type CompletionEvidenceVerdict,
  type ConfirmedProposal,
} from "./agent-completion-evidence";
import {
  buildConfirmedProposal,
  defaultArtifactPath,
  deriveTodoEvidenceState,
  type TodoEvidenceState,
} from "./agent-completion-evidence-wiring";

/** 一条 completed todo 的证据门判定结果（内存派生，不落库）。 */
export interface TodoEvidenceResult {
  /** todo content（作为身份键，content 是 todo_write 全量覆盖的稳定字段）。 */
  content: string;
  evidenceState: TodoEvidenceState;
  verdict: CompletionEvidenceVerdict;
}

/**
 * 从 agent_events 采集命令事实（bash tool_end，exitCode 由 output 尾部标记解析）。
 * 只认运行时事件；模型无法通过 tool_end 事件伪造（它是运行时写的）。
 *
 * exitCode 解析口径：output 末尾若含 `[exit:N]` 标记则取 N；否则视作 exit 0
 * （与运行时 tool_end 只有成功执行才落 output 的现状一致）。
 */
export function collectCommandFacts(events: ReadonlyArray<AgentEventRow>): CommandFact[] {
  const facts: CommandFact[] = [];
  for (const e of events) {
    if (e.kind !== "tool_end" || e.toolName !== "bash" || e.isError) continue;
    let cmd = "";
    try {
      const args = JSON.parse(e.args ?? "{}") as { command?: string };
      cmd = typeof args.command === "string" ? args.command : "";
    } catch {
      continue;
    }
    if (!cmd) continue;
    const m = /(?:\[exit:(\d+)\])$/.exec((e.output ?? "").trim());
    facts.push({ command: cmd, exitCode: m ? Number(m[1]) : 0 });
  }
  return facts;
}

/**
 * 从 agent_events 采集「已确认提议」。
 * 约定：确认动作落一条 kind=completion_evidence 事件，output 为 JSON，含 confirmed 结构。
 * 只取最后一条（最新确认覆盖旧的）；原文 hash 绑定由 evaluateCompletionEvidence 校验。
 */
export function collectConfirmedProposal(
  events: ReadonlyArray<AgentEventRow>,
): ConfirmedProposal | null {
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i]!;
    if (e.kind !== "completion_evidence") continue;
    try {
      const o = JSON.parse(e.output ?? "{}") as { confirmed?: ConfirmedProposal };
      if (o.confirmed && typeof o.confirmed.proposalHash === "string") return o.confirmed;
    } catch {
      continue;
    }
  }
  return null;
}

/**
 * 采集用户完成确认态（D3 兜底）：最后一条 completion_evidence 事件若标记
 * userCompletionAck=true 则采信。真人在 ask_user 回答产生，模型写不了。
 */
export function collectUserCompletionAck(events: ReadonlyArray<AgentEventRow>): boolean {
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i]!;
    if (e.kind !== "completion_evidence") continue;
    try {
      const o = JSON.parse(e.output ?? "{}") as { userCompletionAck?: boolean };
      if (o.userCompletionAck === true) return true;
    } catch {
      continue;
    }
  }
  return false;
}

/**
 * 对一组 completed todo 跑完成证据门，产出内存派生的 evidenceState。
 * 纯函数：不改 todo.status、不改 doom 输入、不写库。
 *
 * @param todos 已完成（status=completed）的 todo 列表
 * @param events 会话事件（命令事实 / 确认提议 / 用户确认态来源）
 * @param artifactFacts 产物事实（由调用方 fs 校验后注入——编排层不碰 fs，保持可测）
 */
export function evaluateCompletedTodos(args: {
  todos: ReadonlyArray<{ content: string }>;
  events: ReadonlyArray<AgentEventRow>;
  artifactFacts: ReadonlyArray<{
    path: string;
    exists: boolean;
    nonempty: boolean;
    structureOk: boolean;
  }>;
}): TodoEvidenceResult[] {
  const commandFacts = collectCommandFacts(args.events);
  const confirmed = collectConfirmedProposal(args.events);
  const userAck = collectUserCompletionAck(args.events);

  return args.todos.map((todo) => {
    const verdict = evaluateCompletionEvidence({
      currentProposalText: todo.content,
      confirmed,
      modelClaimedCompleted: true,
      userCompletionAck: userAck,
      commandFacts,
      artifactFacts: args.artifactFacts as never,
    });
    return {
      content: todo.content,
      evidenceState: deriveTodoEvidenceState({ todoStatus: "completed", verdict }),
      verdict,
    };
  });
}

// ---------------------------------------------------------------------------
// W3/W4：一次打断的回答 → D8 确认事件 payload（纯函数，可测，不写库）
// ---------------------------------------------------------------------------

/** 标准确认提问的 header（引导模型用这两个 header，askUser 回调据此识别）。 */
export const CONFIRM_HEADER = "交付物确认";
export const CRITERIA_HEADER = "完成判据";

/**
 * 把一次打断的多选回答结构化为 D8 completion_evidence 事件的 output。
 *
 * - 路径回答："确认"→ proposedPath；"改用默认目录"→ defaultArtifactPath；
 *   "我来指定"→ customPath（若有）；其余→ proposedPath。
 * - 完成判据回答："按交付物验收"/"我来逐项确认"→ userCompletionAck=true；
 *   "暂不判定"/无回答→ false（D9 的 N 轮不确认由 doom 交接卡兜底，不在本函数）。
 *
 * 返回 output 供调用方 recordEvent({ kind: "completion_evidence", output }) 落库——
 * 模型无法写该事件（运行时写库），故 W1 的 collectConfirmedProposal 采信它是形态4 合格源。
 */
export function buildD8ConfirmOutput(args: {
  proposalText: string;
  proposedPath: string;
  pathAnswer?: string;
  customPath?: string;
  criteriaAnswer?: string;
}): string {
  const a = (args.pathAnswer ?? "").trim();
  let artifactPath = args.proposedPath || defaultArtifactPath(args.proposalText);
  if (a.includes("默认")) artifactPath = defaultArtifactPath(args.proposalText);
  else if (a.includes("指定") && args.customPath?.trim()) artifactPath = args.customPath.trim();
  const confirmed = buildConfirmedProposal({ proposalText: args.proposalText, artifactPath });
  const c = (args.criteriaAnswer ?? "").trim();
  const userCompletionAck = /按交付物验收|逐项确认|确认完成|可以标完成/.test(c);
  return JSON.stringify({ confirmed, userCompletionAck });
}

