/**
 * Agent 完成率（真实成功指标）的落库与统计。
 *
 * 文章里强调的代理指标陷阱：只看「生成速度 / token 数 / 没崩」会高估能力。
 * 这里把每轮助手消息的机器可读收尾状态（ok / empty / aborted / error）落库，
 * 才能算出真实的完成率（ok / 总轮次），并按模型 / 引擎 / 日期横向对比。
 *
 * 落库点在 agent.ts 收尾处的 recordAgentOutcome 调用；统计由 RPC
 * getAgentOutcomeStats 取用，前端在 Agent 页渲染「完成率」看板。
 */

import { desc, eq, gte, sql } from "drizzle-orm";
import { db } from "./db";
import { agentOutcomes } from "./db/schema";
import { logEvent } from "./app-log";

export type AgentOutcomeKind = "ok" | "empty" | "aborted" | "error";

/** 落库一轮 Agent 助手消息的收尾状态。失败不影响主流程（吞掉并记录日志）。 */
export function recordAgentOutcome(input: {
  conversationId: number;
  turnId: number;
  model: string;
  engine: string | null;
  mode: string | null;
  outcome: AgentOutcomeKind;
  detail: string | null;
  durationMs: number | null;
}): void {
  try {
    db.insert(agentOutcomes)
      .values({
        conversationId: input.conversationId,
        turnId: input.turnId,
        model: input.model,
        engine: input.engine,
        mode: input.mode,
        outcome: input.outcome,
        detail: input.detail,
        durationMs: input.durationMs,
      })
      .run();
  } catch (e) {
    logEvent({
      level: "error",
      source: "agent",
      event: "agent.outcome.record_failed",
      message: e instanceof Error ? e.message : String(e),
    });
  }
}

export type AgentOutcomeStats = {
  /** 统计窗口内的总轮次。 */
  total: number;
  /** 各 outcome 计数。 */
  byOutcome: Record<AgentOutcomeKind, number>;
  /** 真实完成率 = ok / total（0~1，无数据时 0）。 */
  completionRate: number;
  /** 各模型的 ok / total，便于看哪个模型最「能办事」。 */
  byModel: { model: string; ok: number; total: number }[];
  /** 各引擎的 ok / total（云端为 "cloud"）。 */
  byEngine: { engine: string; ok: number; total: number }[];
  /** 最近 N 天每日 ok / total，画趋势用。 */
  daily: { date: string; ok: number; total: number }[];
};

const EMPTY_BY_OUTCOME: Record<AgentOutcomeKind, number> = {
  ok: 0,
  empty: 0,
  aborted: 0,
  error: 0,
};

export function getAgentOutcomeStats(days = 30): AgentOutcomeStats {
  const since = Date.now() - days * 24 * 60 * 60 * 1000;
  const window = gte(agentOutcomes.createdAt, since);

  const totalRow = db
    .select({ c: sql<number>`count(*)` })
    .from(agentOutcomes)
    .where(window)
    .get();
  const total = Number(totalRow?.c ?? 0);

  const outcomeRows = db
    .select({
      outcome: agentOutcomes.outcome,
      c: sql<number>`count(*)`,
    })
    .from(agentOutcomes)
    .where(window)
    .groupBy(agentOutcomes.outcome)
    .all();
  const byOutcome: Record<AgentOutcomeKind, number> = { ...EMPTY_BY_OUTCOME };
  for (const r of outcomeRows) {
    if (r.outcome in byOutcome) byOutcome[r.outcome as AgentOutcomeKind] = Number(r.c);
  }

  const completionRate = total > 0 ? byOutcome.ok / total : 0;

  const modelRows = db
    .select({
      model: agentOutcomes.model,
      ok: sql<number>`sum(CASE WHEN ${agentOutcomes.outcome} = 'ok' THEN 1 ELSE 0 END)`,
      total: sql<number>`count(*)`,
    })
    .from(agentOutcomes)
    .where(window)
    .groupBy(agentOutcomes.model)
    .orderBy(desc(sql`count(*)`))
    .all();
  const byModel = modelRows.map((r) => ({
    model: r.model,
    ok: Number(r.ok),
    total: Number(r.total),
  }));

  const engineRows = db
    .select({
      engine: sql<string>`coalesce(${agentOutcomes.engine}, 'cloud')`,
      ok: sql<number>`sum(CASE WHEN ${agentOutcomes.outcome} = 'ok' THEN 1 ELSE 0 END)`,
      total: sql<number>`count(*)`,
    })
    .from(agentOutcomes)
    .where(window)
    .groupBy(sql`coalesce(${agentOutcomes.engine}, 'cloud')`)
    .all();
  const byEngine = engineRows.map((r) => ({
    engine: r.engine,
    ok: Number(r.ok),
    total: Number(r.total),
  }));

  const dailyRows = db
    .select({
      date: sql<string>`strftime('%Y-%m-%d', datetime(${agentOutcomes.createdAt} / 1000, 'unixepoch'))`,
      ok: sql<number>`sum(CASE WHEN ${agentOutcomes.outcome} = 'ok' THEN 1 ELSE 0 END)`,
      total: sql<number>`count(*)`,
    })
    .from(agentOutcomes)
    .where(window)
    .groupBy(sql`strftime('%Y-%m-%d', datetime(${agentOutcomes.createdAt} / 1000, 'unixepoch'))`)
    .orderBy(sql`strftime('%Y-%m-%d', datetime(${agentOutcomes.createdAt} / 1000, 'unixepoch'))`)
    .all();
  const daily = dailyRows.map((r) => ({
    date: r.date,
    ok: Number(r.ok),
    total: Number(r.total),
  }));

  return { total, byOutcome, completionRate, byModel, byEngine, daily };
}

/** 仅供测试 / 清理用：删除某会话的 outcome 记录。 */
export function deleteAgentOutcomesForConversation(conversationId: number): void {
  try {
    db.delete(agentOutcomes).where(eq(agentOutcomes.conversationId, conversationId)).run();
  } catch (e) {
    logEvent({
      level: "error",
      source: "agent",
      event: "agent.outcome.delete_failed",
      message: e instanceof Error ? e.message : String(e),
    });
  }
}
