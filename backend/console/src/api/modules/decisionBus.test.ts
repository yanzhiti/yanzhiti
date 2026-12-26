import { describe, it, expect, vi, beforeEach } from "vitest";

// Mock request.ts — decisionBus.ts must call the bare request(path, options)
// function. Regression guard: an earlier version called request.get/.post/.delete
// (an axios-like shape that request.ts never had), which threw TypeError at runtime.
vi.mock("../request", () => ({
  request: vi.fn(),
}));

import {
  listDAGs,
  getDAG,
  saveDAG,
  deleteDAG,
  executeDAG,
  getBusStatus,
  getEconomyState,
  getRSIFortressStatus,
  type DAGDefinition,
} from "./decisionBus";
import { request } from "../request";

const requestMock = vi.mocked(request);

beforeEach(() => {
  requestMock.mockReset();
  requestMock.mockResolvedValue(undefined as unknown as never);
});

describe("decisionBus api", () => {
  it("listDAGs issues a plain GET via request()", async () => {
    await listDAGs();
    expect(requestMock).toHaveBeenCalledExactlyOnceWith("/decision-bus/dags");
  });

  it("getDAG encodes the dag id in the path", async () => {
    await getDAG("my dag/1");
    expect(requestMock).toHaveBeenCalledExactlyOnceWith(
      "/decision-bus/dags/my%20dag%2F1",
    );
  });

  it("saveDAG posts JSON body", async () => {
    const dag = {
      dag_id: "d1",
      name: "Demo",
      nodes: [],
      edges: [],
    } as DAGDefinition;
    await saveDAG(dag);
    expect(requestMock).toHaveBeenCalledExactlyOnceWith("/decision-bus/dags", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(dag),
    });
  });

  it("deleteDAG issues DELETE", async () => {
    await deleteDAG("d1");
    expect(requestMock).toHaveBeenCalledExactlyOnceWith(
      "/decision-bus/dags/d1",
      { method: "DELETE" },
    );
  });

  it("executeDAG posts the input payload", async () => {
    await executeDAG("d1", { foo: "bar" });
    expect(requestMock).toHaveBeenCalledExactlyOnceWith(
      "/decision-bus/dags/d1/execute",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ input: { foo: "bar" } }),
      },
    );
  });

  it("status/economy/rsi-fortress are plain GETs", async () => {
    await getBusStatus();
    await getEconomyState();
    await getRSIFortressStatus();
    expect(requestMock.mock.calls.map((c) => c[0])).toEqual([
      "/decision-bus/status",
      "/decision-bus/economy",
      "/decision-bus/rsi-fortress",
    ]);
  });
});
