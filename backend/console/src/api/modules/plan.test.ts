/**
 * 行为规范（M1-W1）：subscribePlanUpdates 必须走统一 stream() 客户端，
 * 不再直连 fetch。SSE 行号解析与 3s 重连逻辑保持不变。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { subscribePlanUpdates } from "./plan";
import type { PlanStateResponse } from "./plan";

vi.mock("@/api/request", () => ({
  request: vi.fn(),
  upload: vi.fn(),
  stream: vi.fn(),
}));

import { stream } from "@/api/request";

function sseResponse(chunks: string[]): Response {
  const encoder = new TextEncoder();
  let i = 0;
  return {
    body: new ReadableStream({
      pull(controller) {
        if (i < chunks.length) {
          controller.enqueue(encoder.encode(chunks[i++]));
        } else {
          controller.close();
        }
      },
    }),
  } as unknown as Response;
}

const samplePlan: PlanStateResponse = {
  id: "p1",
  name: "Plan",
  description: "",
  expected_outcome: "",
  state: "in_progress",
  subtasks: [],
  created_at: null,
  finished_at: null,
  outcome: null,
};

describe("subscribePlanUpdates", () => {
  beforeEach(() => vi.mocked(stream).mockReset());
  afterEach(() => vi.clearAllMocks());

  it("parses plan_update SSE events and calls onUpdate", async () => {
    vi.mocked(stream).mockResolvedValue(
      sseResponse([
        `data: ${JSON.stringify({ type: "plan_update", plan: samplePlan, session_id: "s1" })}\n\n`,
      ]),
    );
    const calls: Array<{ p: PlanStateResponse | null; sid: string | undefined }> =
      [];
    const unsub = subscribePlanUpdates((p: any, sid: any) => calls.push({ p, sid }));
    await vi.waitFor(() => expect(calls.length).toBe(1));
    expect(calls[0]).toEqual({ p: samplePlan, sid: "s1" });
    unsub();
  });

  it("calls stream with /plan/stream path", async () => {
    vi.mocked(stream).mockResolvedValue(sseResponse([]));
    const unsub = subscribePlanUpdates(() => {});
    await vi.waitFor(() => expect(stream).toHaveBeenCalled());
    expect(stream).toHaveBeenCalledWith(
      "/plan/stream",
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
    unsub();
  });

  it("ignores non-data lines and parse errors", async () => {
    vi.mocked(stream).mockResolvedValue(
      sseResponse([
        `: comment\n`,
        `data: not-json\n\n`,
        `data: ${JSON.stringify({ type: "plan_update", plan: null, session_id: undefined })}\n\n`,
      ]),
    );
    const calls: Array<{ p: PlanStateResponse | null; sid: string | undefined }> =
      [];
    const unsub = subscribePlanUpdates((p: any, sid: any) => calls.push({ p, sid }));
    await vi.waitFor(() => expect(calls.length).toBe(1));
    expect(calls[0]).toEqual({ p: null, sid: undefined });
    unsub();
  });

  it("reconnects after stream error and delivers subsequent events", async () => {
    vi.mocked(stream)
      .mockRejectedValueOnce(new Error("connect failed"))
      .mockResolvedValueOnce(
        sseResponse([
          `data: ${JSON.stringify({ type: "plan_update", plan: null, session_id: "s2" })}\n\n`,
        ]),
      );
    const calls: Array<{ p: PlanStateResponse | null; sid: string | undefined }> =
      [];
    const onError = vi.fn();
    const unsub = subscribePlanUpdates((p: any, sid: any) => calls.push({ p, sid }), onError);
    await vi.waitFor(() => expect(calls.length).toBe(1), { timeout: 5000 });
    expect(onError).toHaveBeenCalled();
    unsub();
  });

  it("unsubscribe stops further reconnect attempts", async () => {
    vi.mocked(stream).mockResolvedValue(
      sseResponse([
        `data: ${JSON.stringify({ type: "plan_update", plan: null, session_id: "s1" })}\n\n`,
      ]),
    );
    const calls: Array<{ p: PlanStateResponse | null; sid: string | undefined }> =
      [];
    const unsub = subscribePlanUpdates((p: any, sid: any) => calls.push({ p, sid }));
    await vi.waitFor(() => expect(calls.length).toBe(1));
    unsub();
    const streamCallCount = vi.mocked(stream).mock.calls.length;
    await new Promise((r) => setTimeout(r, 50));
    expect(vi.mocked(stream).mock.calls.length).toBe(streamCallCount);
  });
});
