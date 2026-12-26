import { describe, expect, test } from "bun:test";
import { triGate, type TriGateInput } from "./agent-skill-trigate";
import type { SemanticAuditResult } from "./agent-skill-semantic-audit";

function semantic(verdict: SemanticAuditResult["verdict"]): SemanticAuditResult {
  return {
    skillId: "test-skill",
    verdict,
    claims: [],
    reason: verdict === "pending" ? "模型不可用" : verdict === "invalid" ? "因果链断裂" : "ok",
    elapsedMs: 0,
  };
}

function input(overrides: Partial<TriGateInput> = {}): TriGateInput {
  return {
    behavioralVerified: true,
    semantic: semantic("valid"),
    execution: { available: false, passed: false },
    ...overrides,
  };
}

describe("agent-skill-trigate — 三票 fail-closed 门禁", () => {
  test("三票通过（无可跑命令）→ 采纳", () => {
    const g = triGate(input());
    expect(g.accepted).toBe(true);
    expect(g.blockedBy).toBe(null);
  });

  test("可执行票通过 → 采纳", () => {
    const g = triGate(input({ execution: { available: true, passed: true } }));
    expect(g.accepted).toBe(true);
  });

  test("行为票未通过 → 拒（blockedBy=behavioral）", () => {
    const g = triGate(input({ behavioralVerified: false }));
    expect(g.accepted).toBe(false);
    expect(g.blockedBy).toBe("behavioral");
  });

  test("语义票 invalid → 拒，即使行为票通过", () => {
    const g = triGate(input({ semantic: semantic("invalid") }));
    expect(g.accepted).toBe(false);
    expect(g.blockedBy).toBe("semantic");
  });

  test("语义票 pending → 拒（fail-closed，模型不可用不算通过）", () => {
    const g = triGate(input({ semantic: semantic("pending") }));
    expect(g.accepted).toBe(false);
    expect(g.blockedBy).toBe("semantic");
  });

  test("可执行票可用但未通过 → 拒（blockedBy=execution）", () => {
    const g = triGate(input({ execution: { available: true, passed: false } }));
    expect(g.accepted).toBe(false);
    expect(g.blockedBy).toBe("execution");
  });

  test("可执行票不可用（无 bash 命令）→ 降级不否决", () => {
    const g = triGate(input({ execution: { available: false, passed: false } }));
    expect(g.accepted).toBe(true);
  });

  test("多票同时失败 → 按优先级报第一张否决票（行为 > 语义 > 可执行）", () => {
    const g = triGate(
      input({
        behavioralVerified: false,
        semantic: semantic("invalid"),
        execution: { available: true, passed: false },
      }),
    );
    expect(g.blockedBy).toBe("behavioral");
  });
});
