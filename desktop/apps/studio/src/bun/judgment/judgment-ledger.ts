import { db } from "../db";
import { judgmentLedger } from "../db/schema";
import { logEvent } from "../app-log";

export interface LedgerEntry {
  point: string;
  judgeVersion: string;
  questionVersion?: string;
  questionId: string;
  primitiveType: "noul" | "choice" | "score";
  answer: string;
  confidence: number;
  policy: "allow" | "review" | "deny" | "pass";
  backend: string;
  fallback: boolean;
  latencyMs: number;
  stateDigest: string;
  conversationId?: number;
  messageId?: number;
}

export function recordJudgment(entry: LedgerEntry): void {
  try {
    db.insert(judgmentLedger)
      .values({
        point: entry.point,
        judgeVersion: entry.judgeVersion,
        questionVersion: entry.questionVersion ?? "1.0",
        questionId: entry.questionId,
        primitiveType: entry.primitiveType,
        answer: entry.answer,
        confidence: entry.confidence,
        policy: entry.policy,
        backend: entry.backend,
        fallback: entry.fallback ? 1 : 0,
        latencyMs: entry.latencyMs,
        stateDigest: entry.stateDigest,
        conversationId: entry.conversationId,
        messageId: entry.messageId,
      })
      .run();
  } catch (e) {
    logEvent({
      level: "error",
      source: "agent",
      event: "judgment_ledger_write_failed",
      message: `判断账本写入失败：${e instanceof Error ? e.message : String(e)}`,
      detail: { error: String(e) },
    });
  }
}

export function queryLedger(point?: string, limit = 50): LedgerEntry[] {
  const rows = db
    .select()
    .from(judgmentLedger)
    .all()
    .sort((a, b) => (b.createdAt ?? 0) - (a.createdAt ?? 0));
  const filtered = point ? rows.filter((r) => r.point === point) : rows;
  return filtered.slice(0, limit).map((r) => ({
    point: r.point,
    judgeVersion: r.judgeVersion,
    questionVersion: r.questionVersion,
    questionId: r.questionId,
    primitiveType: r.primitiveType,
    answer: r.answer,
    confidence: r.confidence,
    policy: r.policy,
    backend: r.backend,
    fallback: r.fallback === 1,
    latencyMs: r.latencyMs,
    stateDigest: r.stateDigest,
    conversationId: r.conversationId ?? undefined,
    messageId: r.messageId ?? undefined,
  }));
}
