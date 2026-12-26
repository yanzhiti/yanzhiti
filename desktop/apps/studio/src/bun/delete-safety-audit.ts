import { db as defaultDb } from "./db";
import { deleteSafetyAudit, type DeleteSafetyAuditRow } from "./db/schema";
import { restoreTrashItem } from "./trash";
import { logEvent } from "./app-log";
import { eq, and, gte, lte, desc } from "drizzle-orm";
import type { DestructiveOpType, RiskLevel } from "./delete-safety-recognizer";

export type UserDecision = "once_allow" | "session_always" | "always" | "reject" | "timeout";

export interface DestructiveOpDescription {
  opType: DestructiveOpType;
  targetPath: string;
  affectedCount: number;
  estimatedSizeBytes: number;
  riskLevel: RiskLevel;
  recoverable: boolean;
  willLoseWhat: string;
  sourceInstruction: string;
}

type AuditDb = typeof defaultDb;
let auditDb: AuditDb = defaultDb;
export function _setAuditDb(newDb: AuditDb): void {
  auditDb = newDb;
}

const SECRET_PATTERN =
  /(?:secret|password|passwd|token|api[_-]?key|access[_-]?key|credential)\s*[=:]\s*\S+/gi;

function sanitizeInstruction(text: string): string {
  const redacted = text.replace(SECRET_PATTERN, (m) => {
    const eqIdx = m.search(/[=:]/);
    return eqIdx >= 0 ? m.slice(0, eqIdx + 1) + " [REDACTED]" : "[REDACTED]";
  });
  return redacted.slice(0, 500);
}

export function recordDestructiveAudit(input: {
  description: DestructiveOpDescription;
  conversationId?: number;
  confirmRequestId?: string;
  decision: UserDecision;
  rollbackPointer?: string;
  anomalyFlag?: "wal_not_checkpointed" | "cross_drive_partial";
}): string {
  const desc = input.description;
  const sanitized = sanitizeInstruction(desc.sourceInstruction);
  try {
    const rows = auditDb
      .insert(deleteSafetyAudit)
      .values({
        conversationId: input.conversationId ?? null,
        confirmRequestId: input.confirmRequestId ?? null,
        opType: desc.opType,
        targetPath: desc.targetPath,
        riskLevel: desc.riskLevel,
        decision: input.decision,
        rollbackPointer: input.rollbackPointer ?? null,
        anomalyFlag: input.anomalyFlag ?? null,
        sourceInstruction: sanitized,
      })
      .returning()
      .all();
    return String(rows[0]!.id);
  } catch (e) {
    logEvent({
      level: "warn",
      source: "delete-safety",
      event: "audit_write_failed",
      message: e instanceof Error ? e.message : String(e),
    });
    return "";
  }
}

export function queryDestructiveAudit(filter: {
  conversationId?: number;
  opType?: DestructiveOpType;
  decision?: UserDecision;
  since?: number;
  until?: number;
  limit?: number;
}): DeleteSafetyAuditRow[] {
  const conditions = [];
  if (filter.conversationId !== undefined) {
    conditions.push(eq(deleteSafetyAudit.conversationId, filter.conversationId));
  }
  if (filter.opType !== undefined) {
    conditions.push(eq(deleteSafetyAudit.opType, filter.opType));
  }
  if (filter.decision !== undefined) {
    conditions.push(eq(deleteSafetyAudit.decision, filter.decision));
  }
  if (filter.since !== undefined) {
    conditions.push(gte(deleteSafetyAudit.createdAt, filter.since));
  }
  if (filter.until !== undefined) {
    conditions.push(lte(deleteSafetyAudit.createdAt, filter.until));
  }

  const limit = filter.limit ?? 100;
  if (conditions.length > 0) {
    return auditDb
      .select()
      .from(deleteSafetyAudit)
      .where(and(...conditions))
      .orderBy(desc(deleteSafetyAudit.createdAt))
      .limit(limit)
      .all();
  }
  return auditDb
    .select()
    .from(deleteSafetyAudit)
    .orderBy(desc(deleteSafetyAudit.createdAt))
    .limit(limit)
    .all();
}

export async function rollbackDestructiveOp(
  auditId: string,
): Promise<{ ok: true; restoredPath: string } | { ok: false; error: string }> {
  const id = Number(auditId);
  if (!Number.isFinite(id)) {
    return { ok: false, error: "无效的审计记录 ID" };
  }

  const rows = auditDb.select().from(deleteSafetyAudit).where(eq(deleteSafetyAudit.id, id)).all();
  const row = rows[0];
  if (!row) {
    return { ok: false, error: "审计记录不存在" };
  }
  if (!row.rollbackPointer) {
    return { ok: false, error: "该操作无回滚指针，无法回滚" };
  }

  const result = restoreTrashItem(row.rollbackPointer);
  if (result.ok) {
    return { ok: true, restoredPath: result.value };
  }
  return { ok: false, error: "该操作的可恢复条目已过期清理，无法回滚" };
}
