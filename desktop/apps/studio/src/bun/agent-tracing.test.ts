import { describe, it, expect } from "bun:test";

describe("agent-tracing", () => {
  it("startTrace/endTrace 写入 trace 表", async () => {
    const { startTrace, endTrace, getTraceTree } = await import("./agent-tracing");
    const trace = startTrace({ conversationId: 1, model: "test-model" });
    expect(trace.traceId).toBeTruthy();
    expect(trace.rootSpanId).toBeTruthy();

    endTrace(trace, { status: "completed", tokenInput: 100, tokenOutput: 50 });

    const tree = getTraceTree(trace.traceId);
    expect(tree.trace).not.toBeNull();
    expect(tree.trace?.status).toBe("completed");
    expect(tree.trace?.tokenInput).toBe(100);
    expect(tree.spans.length).toBeGreaterThan(0);
  });

  it("startSpan/endSpan 写入 span 表", async () => {
    const { startTrace, endTrace, startSpan, endSpan, getTraceTree } =
      await import("./agent-tracing");
    const trace = startTrace({});
    const span = startSpan(trace, {
      kind: "tool_call",
      name: "read_file",
      inputDigest: { path: "/tmp" },
    });
    expect(span.spanId).toBeTruthy();
    expect(span.parentSpanId).toBe(trace.rootSpanId);

    endSpan(span, { status: "ok", outputDigest: "file content" });
    endTrace(trace, { status: "completed" });

    const tree = getTraceTree(trace.traceId);
    expect(tree.spans.length).toBe(2);
    const toolSpan = tree.spans.find((s) => s.name === "read_file");
    expect(toolSpan?.status).toBe("ok");
  });

  it("addCausalEdge + getCausalPath 回溯根因", async () => {
    const { startTrace, endTrace, startSpan, endSpan, addCausalEdge, getCausalPath } =
      await import("./agent-tracing");
    const trace = startTrace({});
    const decisionSpan = startSpan(trace, { kind: "decision", name: "orchestration" });
    const toolSpan = startSpan(trace, {
      kind: "tool_call",
      name: "bash",
      parentSpanId: decisionSpan.spanId,
    });
    endSpan(decisionSpan, { status: "ok" });
    endSpan(toolSpan, { status: "error", outputDigest: "command failed" });
    addCausalEdge(trace.traceId, decisionSpan.spanId, toolSpan.spanId, "decided");
    endTrace(trace, { status: "error" });

    const path = getCausalPath(toolSpan.spanId);
    expect(path.length).toBe(2);
    expect(path[0]!.spanId).toBe(toolSpan.spanId);
    expect(path[1]!.spanId).toBe(decisionSpan.spanId);
  });

  it("listRecentTraces 按时间倒序", async () => {
    const { startTrace, endTrace, listRecentTraces } = await import("./agent-tracing");
    const t1 = startTrace({});
    endTrace(t1, { status: "completed" });
    const t2 = startTrace({});
    endTrace(t2, { status: "completed" });

    const traces = listRecentTraces(10);
    expect(traces.length).toBeGreaterThanOrEqual(2);
    expect(traces[0]!.startedAt).toBeGreaterThanOrEqual(traces[1]!.startedAt);
  });
});
