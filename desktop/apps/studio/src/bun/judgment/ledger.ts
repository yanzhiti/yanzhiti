/**
 * Judgment Ledger —— 判断点的逐条落账。
 *
 * 对齐 mu / FutureCraft 的 Shadow + Ledger 模式：
 * - 新判断点先"影子运行"（只记不拦），逐条落账（点/版本/Judge/概率/策略/fallback/延迟）；
 * - 跑够样本再转正（ENFORCE），可以量化"常在哪判错"。
 *
 * 与 `agent_events` 的关系：
 * - `agent_events` 记录"Agent 做了什么"（工具调用、状态变更）；
 * - `judgment_ledger` 记录"Judge 怎么判的"（判断点、概率、策略、后端、延迟）。
 * 两者独立，复用 agent_events 的广播与审计习惯。
 *
 * 表结构见 `judgment_ledger` SQL 迁移；Drizzle schema 见 `db/schema.ts`。
 */
import { db } from "../db";
import { judgmentLedger } from "../db/schema";
import { logEvent } from "../app-log";
import type {
  JudgmentAnswer,
  JudgmentBackend,
  JudgmentPolicyAction,
  SystemOneRequest,
  SystemOneResult,
} from "./types";

// ── Ledger 记录类型 ─────────────────────────────────────────────────

/** 一条 Ledger 记录（与数据库表对应）。 */
export interface LedgerEntry {
  /** 判断点标识。 */
  point: string;
  /** Judge 模型版本。 */
  judgeVersion: string;
  /** 问题版本（问题定义变更时递增）。 */
  questionVersion: string;
  /** 问题 id。 */
  questionId: string;
  /** 原语类型。 */
  primitiveType: "noul" | "choice" | "score";
  /** 回答摘要（概率/分布/评分）。 */
  answer: string;
  /** 校准置信度。 */
  confidence: number;
  /** 策略动作。 */
  policy: JudgmentPolicyAction;
  /** 后端标识。 */
  backend: JudgmentBackend;
  /** 是否来自兜底链路。 */
  fallback: boolean;
  /** 延迟（ms）。 */
  latencyMs: number;
  /** 上下文指纹（短哈希）。 */
  stateDigest: string;
  /** 会话 id（可选，审计用）。 */
  conversationId?: number;
  /** 消息 id（可选）。 */
  messageId?: number;
}

// ── 写入 ────────────────────────────────────────────────────────────

/** 把一次 Judgment 调用的结果落账。 */
export function recordJudgment(
  request: SystemOneRequest,
  result: SystemOneResult,
  policies: JudgmentPolicyAction[],
  conversationId?: number,
  messageId?: number,
): void {
  const stateDigest = digestState(request.state);
  const entries: LedgerEntry[] = [];
  for (let i = 0; i < result.answers.length; i++) {
    const answer = result.answers[i]!;
    const question = request.questions[i];
    if (!question) continue;
    entries.push({
      point: request.point,
      judgeVersion: result.judgeVersion,
      questionVersion: "1.0",
      questionId: question.id,
      primitiveType: question.type,
      answer: serializeAnswer(answer),
      confidence: answer.confidence,
      policy: policies[i] ?? "pass",
      backend: result.backend,
      fallback: result.fallback,
      latencyMs: result.latencyMs,
      stateDigest,
      conversationId,
      messageId,
    });
  }

  // 批量写入（失败不阻塞调用方 —— Ledger 落账失败不是业务失败）。
  try {
    for (const entry of entries) {
      db.insert(judgmentLedger)
        .values({
          point: entry.point,
          judgeVersion: entry.judgeVersion,
          questionVersion: entry.questionVersion,
          questionId: entry.questionId,
          primitiveType: entry.primitiveType,
          answer: entry.answer,
          confidence: entry.confidence,
          policy: entry.policy,
          backend: entry.backend,
          fallback: entry.fallback ? 1 : 0,
          latencyMs: entry.latencyMs,
          stateDigest: entry.stateDigest,
          conversationId: entry.conversationId ?? null,
          messageId: entry.messageId ?? null,
        })
        .run();
    }
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "judgment.ledger.write_failed",
      message: e instanceof Error ? e.message : String(e),
    });
  }
}

// ── 查询（用于分析） ─────────────────────────────────────────────────

/** 查询某判断点的最近 N 条记录。 */
export function queryLedger(point: string, limit = 100): LedgerEntry[] {
  try {
    const rows = db.select().from(judgmentLedger).limit(limit).all();
    // 过滤是运行时做的（drizzle 不支持 .where on point 直接编译）—— 用原生更清晰
    const filtered = rows.filter((r) => r.point === point);
    return filtered.map(rowToEntry);
  } catch {
    return [];
  }
}

/** 统计某判断点的错误率（fallback 率 + 低置信率）。 */
export function judgmentStats(point: string): {
  total: number;
  fallbackRate: number;
  avgConfidence: number;
  lowConfidenceRate: number;
  policyDistribution: Record<string, number>;
} {
  try {
    const rows = db
      .select()
      .from(judgmentLedger)
      .all()
      .filter((r) => r.point === point);
    const total = rows.length;
    if (total === 0) {
      return {
        total: 0,
        fallbackRate: 0,
        avgConfidence: 0,
        lowConfidenceRate: 0,
        policyDistribution: {},
      };
    }
    const fallbackCount = rows.filter((r) => r.fallback === 1).length;
    const lowConfCount = rows.filter((r) => r.confidence < 0.5).length;
    const avgConf = rows.reduce((sum, r) => sum + (r.confidence ?? 0), 0) / total;
    const policyDist: Record<string, number> = {};
    for (const r of rows) {
      const p = r.policy ?? "pass";
      policyDist[p] = (policyDist[p] ?? 0) + 1;
    }
    return {
      total,
      fallbackRate: fallbackCount / total,
      avgConfidence: avgConf,
      lowConfidenceRate: lowConfCount / total,
      policyDistribution: policyDist,
    };
  } catch {
    return {
      total: 0,
      fallbackRate: 0,
      avgConfidence: 0,
      lowConfidenceRate: 0,
      policyDistribution: {},
    };
  }
}

// ── 辅助 ────────────────────────────────────────────────────────────

function digestState(state: Record<string, string>): string {
  // 简短哈希：取 state 的 SHA-256 前 16 字符
  const text = JSON.stringify(
    Object.entries(state)
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([k, v]) => `${k}=${v}`),
  );
  // 简单非加密哈希（够用于去重/指纹，不需要加密强度）
  let hash = 0;
  for (let i = 0; i < text.length; i++) {
    hash = ((hash << 5) - hash + text.charCodeAt(i)) | 0;
  }
  return Math.abs(hash).toString(16).padStart(8, "0");
}

function serializeAnswer(answer: JudgmentAnswer): string {
  switch (answer.type) {
    case "noul":
      return `P=${answer.probability.toFixed(3)}`;
    case "choice":
      return `top=${answer.topId};${JSON.stringify(answer.distribution)}`;
    case "score":
      return `v=${answer.value}`;
  }
}

function rowToEntry(row: typeof judgmentLedger.$inferSelect): LedgerEntry {
  return {
    point: row.point,
    judgeVersion: row.judgeVersion,
    questionVersion: row.questionVersion,
    questionId: row.questionId,
    primitiveType: row.primitiveType as "noul" | "choice" | "score",
    answer: row.answer,
    confidence: row.confidence,
    policy: row.policy as JudgmentPolicyAction,
    backend: row.backend as JudgmentBackend,
    fallback: row.fallback === 1,
    latencyMs: row.latencyMs,
    stateDigest: row.stateDigest,
    conversationId: row.conversationId ?? undefined,
    messageId: row.messageId ?? undefined,
  };
}
