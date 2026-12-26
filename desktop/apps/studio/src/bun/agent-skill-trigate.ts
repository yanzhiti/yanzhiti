/**
 * 技能采纳三票门禁（comparator 启示：验证器也要被验证）。
 *
 * 三票：
 * 1. 行为票（behavioralVerified）：LLM-as-Judge 虚拟测试；
 * 2. 语义票（semanticVerdict）：因果主张审计，valid / invalid / pending；
 * 3. 可执行票（executionAvailable / executionPassed）：HarnessPro 沙箱真跑。
 *
 * fail-closed 规则：
 * - 行为票 false → 拒；
 * - 语义票 invalid / pending → 拒（pending = 模型不可用，更难采纳而非放行）；
 * - 可执行票 available && !passed → 拒（真实命令跑挂了，行为票的"通过"是盲目乐观）；
 * - 可执行票 unavailable（技能无 bash 命令）→ 不否决（避免误杀纯文本技能）。
 *
 * 与 dualGate 的关系：triGate 是其严格超集，保留 dualGate 签名供旧调用方，
 * 新采纳链统一走 triGate。
 */
import type { SemanticAuditResult } from "./agent-skill-semantic-audit";

export interface TriGateInput {
  behavioralVerified: boolean;
  semantic: SemanticAuditResult;
  execution: {
    available: boolean;
    passed: boolean;
  };
}

export interface TriGateResult {
  accepted: boolean;
  reason: string;
  /** 被哪张票否决（null = 全通过）。 */
  blockedBy: "behavioral" | "semantic" | "execution" | null;
}

export function triGate(input: TriGateInput): TriGateResult {
  if (!input.behavioralVerified) {
    return { accepted: false, reason: "行为验证未通过", blockedBy: "behavioral" };
  }
  if (input.semantic.verdict === "invalid") {
    return {
      accepted: false,
      reason: `语义审计未通过：${input.semantic.reason}`,
      blockedBy: "semantic",
    };
  }
  if (input.semantic.verdict === "pending") {
    return {
      accepted: false,
      reason: `语义审计无法判定（fail-closed）：${input.semantic.reason}`,
      blockedBy: "semantic",
    };
  }
  // 可执行票：不可用时降级（技能无可跑命令），可用但失败则一票否决。
  if (input.execution.available && !input.execution.passed) {
    return {
      accepted: false,
      reason: "可执行验证未通过（沙箱真实命令失败）",
      blockedBy: "execution",
    };
  }
  return {
    accepted: true,
    reason: "三票门禁通过（行为有效 + 语义有效 + 可执行票未否决）",
    blockedBy: null,
  };
}
