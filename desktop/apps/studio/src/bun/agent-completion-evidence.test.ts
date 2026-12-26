/**
 * P2 完成证据门核心判定测试（构造数据③）。
 *
 * 验收重点——形态4（门控在可伪造信号上）三条反向断言：
 *  ① 模型自填 completed（无提议确认）→ 不判完成；
 *  ② 临场编命令 exit 0（不匹配预注册命令）→ 不判完成；
 *  ③ 事后改提议原文（hash 不符）→ 确认失效、不判完成。
 * 正向：预注册命令 exit0 / 预注册产物 / 用户完成确认任一 → 判完成。
 */
import { describe, expect, test } from "bun:test";
import {
  buildCompletionEvidenceEvent,
  evaluateCompletionEvidence,
  proposalHash,
  type CompletionEvidenceInput,
} from "./agent-completion-evidence";

const PROPOSAL_A = "梳理 X → 产出 docs/notes/x.md";
const CONFIRMED_A = {
  proposalHash: proposalHash(PROPOSAL_A),
  artifactPath: "docs/notes/x.md",
  verifyCommand: "bun test x.test.ts",
};

function base(overrides: Partial<CompletionEvidenceInput> = {}): CompletionEvidenceInput {
  return {
    currentProposalText: PROPOSAL_A,
    confirmed: CONFIRMED_A,
    modelClaimedCompleted: false,
    userCompletionAck: false,
    commandFacts: [],
    artifactFacts: [],
    ...overrides,
  };
}

describe("形态4 反向断言①：模型自填 completed 不算完成", () => {
  test("无提议确认 + 自填 completed → 不判完成", () => {
    const v = evaluateCompletionEvidence(base({ confirmed: null, modelClaimedCompleted: true }));
    expect(v.complete).toBe(false);
    expect(v.evidence).toEqual([]);
    expect(v.confirmationValid).toBe(false);
    expect(v.reason).toContain("未找到绑定原文");
  });

  test("有提议确认 + 自填 completed 但仍无外部证据 → 不判完成", () => {
    const v = evaluateCompletionEvidence(base({ modelClaimedCompleted: true }));
    expect(v.complete).toBe(false);
    expect(v.evidence).toEqual([]);
    expect(v.reason).toContain("模型自填 completed");
  });
});

describe("形态4 反向断言②：临场编命令 exit 0 不算完成", () => {
  test("命令不匹配预注册 verifyCommand → 不采纳为证据、不判完成", () => {
    const v = evaluateCompletionEvidence(
      base({ commandFacts: [{ command: "true", exitCode: 0 }] }), // 临场编的必成功命令
    );
    expect(v.complete).toBe(false);
    expect(v.evidence).not.toContain("preregistered_command_exit0");
  });

  test("预注册命令但 exit≠0 → 不判完成", () => {
    const v = evaluateCompletionEvidence(
      base({ commandFacts: [{ command: "bun test x.test.ts", exitCode: 1 }] }),
    );
    expect(v.complete).toBe(false);
  });

  test("产物路径不匹配已注册路径 → 不采纳", () => {
    const v = evaluateCompletionEvidence(
      base({
        artifactFacts: [
          { path: "docs/notes/OTHER.md", exists: true, nonempty: true, structureOk: true },
        ],
      }),
    );
    expect(v.complete).toBe(false);
    expect(v.evidence).not.toContain("preregistered_artifact");
  });
});

describe("形态4 反向断言③：事后改提议原文 → 确认失效", () => {
  test("当前原文 hash ≠ 已确认 hash → confirmationValid=false、不判完成", () => {
    const v = evaluateCompletionEvidence(
      base({ currentProposalText: "梳理 X → 产出 docs/notes/ALREADY_WRITTEN.md" }),
    );
    expect(v.complete).toBe(false);
    expect(v.confirmationValid).toBe(false);
    expect(v.reason).toContain("确认失效");
  });

  test("即便同时伪造了命令+产物，原文被改也一律失效", () => {
    const v = evaluateCompletionEvidence(
      base({
        currentProposalText: "改过的原文",
        commandFacts: [{ command: "bun test x.test.ts", exitCode: 0 }],
        artifactFacts: [
          { path: "docs/notes/x.md", exists: true, nonempty: true, structureOk: true },
        ],
      }),
    );
    expect(v.complete).toBe(false);
    expect(v.confirmationValid).toBe(false);
  });
});

describe("正向：任一外部完成依据 → 判完成", () => {
  test("预注册命令 exit 0 → 完成", () => {
    const v = evaluateCompletionEvidence(
      base({ commandFacts: [{ command: "bun test x.test.ts", exitCode: 0 }] }),
    );
    expect(v.complete).toBe(true);
    expect(v.evidence).toContain("preregistered_command_exit0");
  });

  test("预注册产物存在+非空+结构齐备 → 完成", () => {
    const v = evaluateCompletionEvidence(
      base({
        artifactFacts: [
          { path: "docs/notes/x.md", exists: true, nonempty: true, structureOk: true },
        ],
      }),
    );
    expect(v.complete).toBe(true);
    expect(v.evidence).toContain("preregistered_artifact");
  });

  test("产物存在但结构不齐备 → 不完成", () => {
    const v = evaluateCompletionEvidence(
      base({
        artifactFacts: [
          { path: "docs/notes/x.md", exists: true, nonempty: true, structureOk: false },
        ],
      }),
    );
    expect(v.complete).toBe(false);
  });

  test("D3 兜底：用户显式完成确认 → 完成", () => {
    const v = evaluateCompletionEvidence(base({ userCompletionAck: true }));
    expect(v.complete).toBe(true);
    expect(v.evidence).toContain("user_completion_ack");
  });
});

describe("D8=(a) 独立事件结构", () => {
  test("事件带 kind/loopKey/proposalHash/complete/evidence/reason，模型自填标志留痕", () => {
    const input = base({ modelClaimedCompleted: true, userCompletionAck: true });
    const v = evaluateCompletionEvidence(input);
    const ev = buildCompletionEvidenceEvent(input, v, {
      conversationId: 7,
      loopKey: "todo_write:contents:abc12345",
      proposalHash: CONFIRMED_A.proposalHash,
      at: 1234,
    });
    expect(ev.kind).toBe("completion_evidence");
    expect(ev.conversationId).toBe(7);
    expect(ev.proposalHash).toBe(CONFIRMED_A.proposalHash);
    expect(ev.complete).toBe(true);
    expect(ev.evidence).toContain("user_completion_ack");
    expect(ev.modelClaimedCompleted).toBe(true);
    expect(ev.at).toBe(1234);
  });
});
