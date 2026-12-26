import type { DestructiveRecognitionResult } from "./delete-safety-recognizer";
import {
  recordDestructiveAudit,
  type DestructiveOpDescription,
  type UserDecision,
} from "./delete-safety-audit";
import { moveToTrash } from "./trash";
import { createReviewItem } from "./agent-hitl-panel";
import { logEvent } from "./app-log";
import { randomUUID } from "node:crypto";

export type ConfirmReply = "once" | "session" | "workspace" | "deny";

export interface OrchestrateConfirmResult {
  decision: UserDecision;
  trashEntryId?: string;
  auditId: string;
  degradedFromAlways?: boolean;
}

export function orchestrateConfirm(input: {
  recognition: DestructiveRecognitionResult;
  description: DestructiveOpDescription;
  conversationId: number;
  workspace: string;
  reply: ConfirmReply;
  confirmRequestId?: string;
}): OrchestrateConfirmResult {
  const { recognition, description, conversationId, workspace, reply } = input;

  let effectiveReply = reply;
  let degradedFromAlways = false;
  if (recognition.riskLevel === "high" && effectiveReply === "workspace") {
    effectiveReply = "once";
    degradedFromAlways = true;
  }

  const decision: UserDecision =
    effectiveReply === "deny"
      ? "reject"
      : effectiveReply === "session"
        ? "session_always"
        : effectiveReply === "workspace"
          ? "always"
          : "once_allow";

  const itemId = randomUUID();
  try {
    createReviewItem({
      itemId,
      kind: "destructive_delete",
      conversationId,
      risk: recognition.riskLevel ?? "medium",
      context: { opType: description.opType, targetPath: description.targetPath },
      // HITL timeout 语义是绝对截止时刻（getOverdueItems 按 timeout < now 判超期），
      // 传相对时长会让审核项创建即超期。
      timeout: Date.now() + 120000,
    });
  } catch (e) {
    logEvent({
      level: "warn",
      source: "delete-safety",
      event: "hitl_register_failed",
      message: e instanceof Error ? e.message : String(e),
    });
  }

  let trashEntryId: string | undefined;
  if (effectiveReply !== "deny" && recognition.recoverable) {
    for (const path of recognition.affectedPaths) {
      try {
        const trashResult = moveToTrash(path, {
          source: "delete-safety",
          workspaceRoot: workspace,
        });
        if (trashResult.ok && !trashEntryId) {
          trashEntryId = trashResult.value.id;
        }
      } catch {
        // 回收站转换失败不阻塞，审计仍记录
      }
    }
  }

  const auditId = recordDestructiveAudit({
    description,
    conversationId,
    confirmRequestId: input.confirmRequestId ?? itemId,
    decision,
    rollbackPointer: trashEntryId,
  });

  return { decision, trashEntryId, auditId, degradedFromAlways };
}
