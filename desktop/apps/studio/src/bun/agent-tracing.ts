/**
 * Agent 追踪与因果图 API —— 自建轻量分布式追踪 + 因果回溯。
 *
 * 对齐 Langfuse/Phoenix（文档 P2 第 12 条），但自建而非引入外部 SDK：
 * - 文档实测结论："五大可观测工具因果回溯全不及格，事件账本+因果图自建不可替代"
 * - 避免重依赖（Langfuse SDK + 自托管服务），复用现有 SQLite
 * - 与 agent_events/agent_decisions 互补：events 记"做了什么"，traces/spans 记"因果结构"
 *
 * 用法：
 *   const trace = startTrace({ conversationId, messageId, model });
 *   const span = startSpan(trace, { kind: "tool_call", name: "read_file", parentSpanId });
 *   endSpan(span, { status: "ok", outputDigest });
 *   addCausalEdge(trace.traceId, fromSpanId, toSpanId, "caused");
 *   endTrace(trace, { status: "completed", tokenInput, tokenOutput });
 *
 * 查询：
 *   getTraceTree(traceId) → trace + spans 树
 *   getCausalPath(spanId) → 回溯根因的因果链
 */
import { randomUUID } from "crypto";
import { db } from "./db";
import {
  agentTraces,
  agentSpans,
  agentCausalEdges,
  type AgentTraceRow,
  type AgentSpanRow,
} from "./db/schema";
import { eq, desc, and } from "drizzle-orm";
import { logEvent } from "./app-log";

export type TraceHandle = {
  traceId: string;
  rootSpanId: string;
  startedAt: number;
};

export type SpanHandle = {
  traceId: string;
  spanId: string;
  parentSpanId: string | null;
  startedAt: number;
};

const MAX_DIGEST_LEN = 500;

function truncateDigest(s: unknown): string | null {
  if (s == null) return null;
  const str = typeof s === "string" ? s : JSON.stringify(s);
  return str.length > MAX_DIGEST_LEN ? str.slice(0, MAX_DIGEST_LEN) + "…[truncated]" : str;
}

/** 启动一个 trace（一次 runAgentTurn）。 */
export function startTrace(opts: {
  conversationId?: number;
  messageId?: number;
  parentTraceId?: string;
  subagentId?: string;
  model?: string;
}): TraceHandle {
  const traceId = randomUUID();
  const rootSpanId = randomUUID();
  const now = Date.now();
  try {
    db.insert(agentTraces)
      .values({
        traceId,
        conversationId: opts.conversationId,
        messageId: opts.messageId,
        parentTraceId: opts.parentTraceId,
        subagentId: opts.subagentId,
        model: opts.model,
        startedAt: now,
        status: "running",
      })
      .run();
    // 根 span（代表整个 trace 的生命周期）
    db.insert(agentSpans)
      .values({
        traceId,
        spanId: rootSpanId,
        parentSpanId: null,
        kind: "llm_call",
        name: "runAgentTurn",
        startedAt: now,
        status: "running",
      })
      .run();
  } catch (err) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "tracing.start_trace_failed",
      message: err instanceof Error ? err.message : String(err),
    });
  }
  return { traceId, rootSpanId, startedAt: now };
}

/** 结束一个 trace。 */
export function endTrace(
  handle: TraceHandle,
  opts: {
    status: "completed" | "error" | "cancelled";
    error?: string;
    tokenInput?: number;
    tokenOutput?: number;
    tokenCacheRead?: number;
  },
): void {
  const now = Date.now();
  try {
    db.update(agentTraces)
      .set({
        endedAt: now,
        status: opts.status,
        error: opts.error,
        tokenInput: opts.tokenInput,
        tokenOutput: opts.tokenOutput,
        tokenCacheRead: opts.tokenCacheRead,
      })
      .where(eq(agentTraces.traceId, handle.traceId))
      .run();
    // 结束根 span
    db.update(agentSpans)
      .set({
        endedAt: now,
        status: opts.status === "completed" ? "ok" : "error",
      })
      .where(and(eq(agentSpans.traceId, handle.traceId), eq(agentSpans.spanId, handle.rootSpanId)))
      .run();
  } catch (err) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "tracing.end_trace_failed",
      message: err instanceof Error ? err.message : String(err),
    });
  }
}

/** 启动一个 span。parentSpanId 为空则挂到 trace 的根 span 下。 */
export function startSpan(
  trace: TraceHandle,
  opts: {
    kind:
      | "llm_call"
      | "tool_call"
      | "decision"
      | "subagent_spawn"
      | "compaction"
      | "context_transform";
    name: string;
    parentSpanId?: string | null;
    inputDigest?: unknown;
    metadata?: Record<string, unknown>;
  },
): SpanHandle {
  const spanId = randomUUID();
  const parentSpanId = opts.parentSpanId ?? trace.rootSpanId;
  const now = Date.now();
  try {
    db.insert(agentSpans)
      .values({
        traceId: trace.traceId,
        spanId,
        parentSpanId,
        kind: opts.kind,
        name: opts.name,
        startedAt: now,
        status: "running",
        inputDigest: truncateDigest(opts.inputDigest),
        metadata: opts.metadata ? JSON.stringify(opts.metadata) : null,
      })
      .run();
  } catch (err) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "tracing.start_span_failed",
      message: err instanceof Error ? err.message : String(err),
    });
  }
  return { traceId: trace.traceId, spanId, parentSpanId, startedAt: now };
}

/** 结束一个 span。 */
export function endSpan(
  handle: SpanHandle,
  opts: {
    status: "ok" | "error";
    outputDigest?: unknown;
    metadata?: Record<string, unknown>;
  },
): void {
  const now = Date.now();
  try {
    const existing = db.select().from(agentSpans).where(eq(agentSpans.spanId, handle.spanId)).get();
    let mergedMeta: string | null;
    if (opts.metadata) {
      let prevMeta: Record<string, unknown> = {};
      if (existing?.metadata) {
        try {
          prevMeta = JSON.parse(existing.metadata);
        } catch {
          prevMeta = {};
        }
      }
      mergedMeta = JSON.stringify({ ...prevMeta, ...opts.metadata });
    } else {
      mergedMeta = existing?.metadata ?? null;
    }
    db.update(agentSpans)
      .set({
        endedAt: now,
        status: opts.status,
        outputDigest: truncateDigest(opts.outputDigest),
        metadata: mergedMeta,
      })
      .where(eq(agentSpans.spanId, handle.spanId))
      .run();
  } catch (err) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "tracing.end_span_failed",
      message: err instanceof Error ? err.message : String(err),
    });
  }
}

/** 加一条因果边。 */
export function addCausalEdge(
  traceId: string,
  fromSpanId: string,
  toSpanId: string,
  relation: "caused" | "decided" | "triggered" | "recovered" | "prevented",
): void {
  try {
    db.insert(agentCausalEdges)
      .values({
        traceId,
        fromSpanId,
        toSpanId,
        relation,
      })
      .run();
  } catch (err) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "tracing.add_edge_failed",
      message: err instanceof Error ? err.message : String(err),
    });
  }
}

/** 查询 trace 树（trace + 所有 span 按 parent 关系组织）。 */
export function getTraceTree(traceId: string): {
  trace: AgentTraceRow | null;
  spans: AgentSpanRow[];
  edges: { fromSpanId: string; toSpanId: string; relation: string }[];
} {
  try {
    const trace =
      db.select().from(agentTraces).where(eq(agentTraces.traceId, traceId)).get() ?? null;
    const spans = db.select().from(agentSpans).where(eq(agentSpans.traceId, traceId)).all();
    const edgeRows = db
      .select()
      .from(agentCausalEdges)
      .where(eq(agentCausalEdges.traceId, traceId))
      .all();
    return {
      trace,
      spans,
      edges: edgeRows.map((e) => ({
        fromSpanId: e.fromSpanId,
        toSpanId: e.toSpanId,
        relation: e.relation,
      })),
    };
  } catch (err) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "tracing.get_tree_failed",
      message: err instanceof Error ? err.message : String(err),
    });
    return { trace: null, spans: [], edges: [] };
  }
}

/**
 * 因果回溯：从给定 span 出发，沿因果边回溯根因。
 * 返回从叶到根的 span 链（第一个是输入 span，最后一个是根因）。
 */
export function getCausalPath(spanId: string, maxDepth = 10): AgentSpanRow[] {
  const safeDepth = Math.max(1, Math.min(50, Math.trunc(maxDepth) || 10));
  try {
    const path: AgentSpanRow[] = [];
    let currentId: string | null = spanId;
    const visited = new Set<string>();
    for (let i = 0; i < safeDepth && currentId; i++) {
      if (visited.has(currentId)) break;
      visited.add(currentId);
      const span = db.select().from(agentSpans).where(eq(agentSpans.spanId, currentId)).get();
      if (!span) break;
      path.push(span);
      // 找"导致"currentId 的上游 span（from_span_id → to_span_id = currentId）
      const edge = db
        .select()
        .from(agentCausalEdges)
        .where(eq(agentCausalEdges.toSpanId, currentId))
        .get();
      currentId = edge?.fromSpanId ?? null;
    }
    return path;
  } catch (err) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "tracing.get_causal_path_failed",
      message: err instanceof Error ? err.message : String(err),
    });
    return [];
  }
}

/** 列出最近 traces（供前端追踪面板展示）。 */
export function listRecentTraces(limit = 50): AgentTraceRow[] {
  const safeLimit = Math.max(1, Math.min(500, Math.trunc(limit) || 50));
  try {
    return db
      .select()
      .from(agentTraces)
      .orderBy(desc(agentTraces.startedAt))
      .limit(safeLimit)
      .all();
  } catch {
    return [];
  }
}
