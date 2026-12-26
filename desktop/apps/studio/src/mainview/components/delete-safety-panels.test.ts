import { describe, test, expect, mock } from "bun:test";

mock.module("@lib/rpc", () => ({
  rpcClient: new Proxy(
    {},
    {
      get: () => async () => ({ ok: true }),
    },
  ),
}));

const { DeleteSafetyAuditPanel } = await import("./delete-safety-audit-panel");
const { TrashConfigPanel } = await import("./trash-config-panel");

describe("T9 面板集成", () => {
  test("DeleteSafetyAuditPanel 是函数", () => {
    expect(typeof DeleteSafetyAuditPanel).toBe("function");
  });

  test("TrashConfigPanel 是函数", () => {
    expect(typeof TrashConfigPanel).toBe("function");
  });
});
