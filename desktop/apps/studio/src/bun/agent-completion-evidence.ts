/**
 * P2 完成证据门（核心判定，纯函数无副作用）。
 *
 * 病根：软目标（如「梳理 X」）没有完成判据，todo completed 由模型自填——
 * 「完成」完全由模型自证。本模块把「完成」改成**外部可验证**：证据必须来自
 * 模型不能直接写的通道（agent_events 运行时事实 / 真人确认 / 预注册产物）。
 *
 * 证据等级：构造数据单测（③），验收判定逻辑，不依赖 app.log 重建。
 *
 * 拍板取值：D1=(a) 约定路径文档；D2=(a) 程序校验+用户确认兜底；
 * D3=(a) ask_user→结构化交接卡；D5=(a) 预注册命令 exit0 + 预注册产物 + 用户确认，
 * 拒自填/临场命令；D7=(b) 模型提议+用户确认（固定目录作默认值）；D8=(a) 独立事件留痕。
 *
 * 两类确认严格区分（避免混淆导致形态4 漏洞）：
 * - **提议确认 ConfirmedProposal**：用户对「路径/命令提议」的确认，绑定原文 hash——
 *   是完成判定的**前提**（约束①），本身不构成「已完成」。
 * - **完成确认 userCompletionAck**：用户显式说「这项可以标完成」——D3 兜底，
 *   是完成**依据**之一；由 ask_user 的真人回答产生，模型写不了。
 *
 * 约束①：提议确认绑定原文 hash，模型事后改动即失效、需重新确认——堵住
 * 「提议 A → 用户确认 → 改成早已写好的 B → 证据门看到已确认放行」这个形态4 新入口。
 * 约束④：本模块只读事实、产出判定，**不改写任何 todo status、不触碰 doom 检测器输入**。
 */

import { createHash } from "node:crypto";

/** 完成依据来源（进 verdict，供 D8 独立事件与 N 账目取证）。 */
export type CompletionEvidenceSource =
  | "preregistered_command_exit0"
  | "preregistered_artifact"
  | "user_completion_ack";

/** 用户「提议确认」时留痕的、被绑定原文的提议（hash + 路径 + 预注册命令）。 */
export interface ConfirmedProposal {
  /** 提议原文（模型给出的 todo content 中「路径/命令」声明）的 sha256 短 hash。 */
  proposalHash: string;
  /** 约定交付物路径（D1=(a)，相对 workspace）；确认后不可改。 */
  artifactPath: string;
  /** 预注册验证命令；确认后不可改；无命令的软目标为 undefined。 */
  verifyCommand?: string;
}

/** 来自 agent_events 的运行时命令事实——模型无法写库，故不可伪造（形态4 合格源）。 */
export interface CommandFact {
  command: string;
  exitCode: number;
}

/** 来自接线层 fs 校验的产物事实（存在/非空/结构，由外部过程读盘产生）。 */
export interface ArtifactFact {
  path: string;
  exists: boolean;
  nonempty: boolean;
  /** 约定的验收小节是否齐备（D1=(a)：如「结论/范围/关键发现」）。 */
  structureOk: boolean;
}

export interface CompletionEvidenceInput {
  /** 当前 todo content 里的完成声明——模型可编辑，判定时必须与已确认 hash 比对。 */
  currentProposalText: string;
  /** 已确认并留痕的「提议」；null = 从未确认提议（前提不成立，直接判不出）。 */
  confirmed: ConfirmedProposal | null;
  /** 模型自填的 completed——**永不算证据**，仅用于反向断言与 UI 派生。 */
  modelClaimedCompleted: boolean;
  /** D3 兜底：用户显式确认完成（真人回答，模型写不了）；无则 false。 */
  userCompletionAck: boolean;
  /** 运行时记录的命令事实集合（查 agent_events）。 */
  commandFacts: CommandFact[];
  /** 产物事实集合（接线层 fs 校验注入）。 */
  artifactFacts: ArtifactFact[];
}

export interface CompletionEvidenceVerdict {
  /** 是否证据充分、可判完成。 */
  complete: boolean;
  /** 采纳的完成依据（可多条）。 */
  evidence: CompletionEvidenceSource[];
  /** 人类可读判定说明（进 D8 事件 detail）。 */
  reason: string;
  /** 提议确认是否仍有效（原文未被改动）——完成判定的前提。 */
  confirmationValid: boolean;
}

/** 与 doom-loop shortHash 同口径：sha256 前 8 位，仅做身份绑定，不进日志正文。 */
export function proposalHash(text: string): string {
  return createHash("sha256").update(text).digest("hex").slice(0, 8);
}

/**
 * 判定完成证据是否充分。纯函数：只读输入、不改任何状态。
 *
 * 判定顺序（fail-closed）：
 * 1. 从未确认提议 → 前提不成立，判不出（反向断言①：模型自填 completed 无确认也不完成）。
 * 2. 提议确认绑定失效（当前原文 hash ≠ 已确认 hash）→ 判不出、要求重确认（反向断言③）。
 * 3. 前提成立后再采纳完成依据：预注册命令 exit0 / 预注册产物 / 用户显式完成确认。
 *    - 命令必须匹配已注册的 verifyCommand，产物必须匹配已注册的 artifactPath——
 *      模型临场编的命令/自写的任意路径文件都不匹配（反向断言②）。
 * 4. 至少一条完成依据才判完成；仅有提议确认（哪怕模型自填 completed）不算完成。
 */
export function evaluateCompletionEvidence(input: CompletionEvidenceInput): CompletionEvidenceVerdict {
  const fail = (reason: string, confirmationValid: boolean): CompletionEvidenceVerdict => ({
    complete: false,
    evidence: [],
    reason,
    confirmationValid,
  });

  // 1. 提议确认是前提：无确认 → 判不出（自填 completed 也不算）。
  if (!input.confirmed) {
    return fail("未找到绑定原文的用户确认，完成判据未建立", false);
  }

  // 2. 约束①：确认绑定提议原文——事后改动即失效。
  const currentHash = proposalHash(input.currentProposalText);
  if (currentHash !== input.confirmed.proposalHash) {
    return fail(
      `提议原文已改动（当前 ${currentHash} ≠ 已确认 ${input.confirmed.proposalHash}），确认失效，需重新确认`,
      false,
    );
  }

  // 3. 前提成立，采纳完成依据。
  const evidence: CompletionEvidenceSource[] = [];
  const reasons: string[] = [];

  // 3a. 预注册命令 exit 0——命令必须匹配确认时注册的那个，临场编造的不算。
  if (input.confirmed.verifyCommand) {
    const matched = input.commandFacts.some(
      (f) => f.command === input.confirmed!.verifyCommand && f.exitCode === 0,
    );
    if (matched) {
      evidence.push("preregistered_command_exit0");
      reasons.push(`预注册命令 exit 0：${input.confirmed.verifyCommand}`);
    }
  }

  // 3b. 预注册产物——路径必须匹配确认时注册的那个，且存在/非空/结构齐备。
  const artifact = input.artifactFacts.find((f) => f.path === input.confirmed!.artifactPath);
  if (artifact && artifact.exists && artifact.nonempty && artifact.structureOk) {
    evidence.push("preregistered_artifact");
    reasons.push(`预注册产物校验通过：${input.confirmed.artifactPath}`);
  }

  // 3c. D3 兜底：用户显式完成确认（真人回答）。
  if (input.userCompletionAck) {
    evidence.push("user_completion_ack");
    reasons.push("用户显式确认完成");
  }

  // 4. 至少一条完成依据才判完成。
  if (evidence.length === 0) {
    return fail(
      input.modelClaimedCompleted
        ? "模型自填 completed，但无预注册命令/产物/用户完成确认等外部证据，不判完成"
        : "提议确认有效，但尚无外部完成证据（命令/产物/用户确认），不判完成",
      true,
    );
  }

  return {
    complete: true,
    evidence,
    reason: reasons.join("；"),
    confirmationValid: true,
  };
}

/** D8=(a)：完成证据门的独立审计事件结构（落库由接线层调用 recordEvent 完成）。 */
export interface CompletionEvidenceEvent {
  kind: "completion_evidence";
  conversationId: number;
  loopKey: string;
  proposalHash: string;
  complete: boolean;
  evidence: CompletionEvidenceSource[];
  reason: string;
  modelClaimedCompleted: boolean;
  at: number;
}

export function buildCompletionEvidenceEvent(
  input: Pick<CompletionEvidenceInput, "modelClaimedCompleted">,
  verdict: CompletionEvidenceVerdict,
  ctx: { conversationId: number; loopKey: string; proposalHash: string; at?: number },
): CompletionEvidenceEvent {
  return {
    kind: "completion_evidence",
    conversationId: ctx.conversationId,
    loopKey: ctx.loopKey,
    proposalHash: ctx.proposalHash,
    complete: verdict.complete,
    evidence: verdict.evidence,
    reason: verdict.reason,
    modelClaimedCompleted: input.modelClaimedCompleted,
    at: ctx.at ?? Date.now(),
  };
}
