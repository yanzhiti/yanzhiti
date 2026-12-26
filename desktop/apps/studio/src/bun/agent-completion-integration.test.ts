/**
 * P2 完成证据门编排层测试（W1–W2，构造数据，非 app.log 重建）。
 * 验收：真实事件结构 → evidenceState 派生正确；形态4 反向断言（临场命令/改原文不算）。
 */
import { describe, expect, test } from "bun:test";
import type { AgentEventRow } from "./agent";
import { evaluateCompletedTodos, collectCommandFacts, collectConfirmedProposal, collectUserCompletionAck, buildD8ConfirmOutput } from "./agent-completion-integration";
import { proposalHash } from "./agent-completion-evidence";
import { buildConfirmedProposal } from "./agent-completion-evidence-wiring";

function ev(patch: Partial<AgentEventRow>): AgentEventRow {
  return {
    id: 1,
    conversationId: 1,
    messageId: 1,
    kind: "status",
    toolName: null,
    args: null,
    output: null,
    isError: 0,
    subagentId: null,
    toolCallId: null,
    createdAt: 0,
    ...patch,
  };
}

function confirmEvent(confirmed: ReturnType<typeof buildConfirmedProposal>, userAck = false): AgentEventRow {
  return ev({ kind: "completion_evidence", output: JSON.stringify({ confirmed, userCompletionAck: userAck }) });
}

describe("采集：命令事实/确认提议/用户确认态只认运行时事件", () => {
  test("bash tool_end 采集 exitCode，isError 的跳过", () => {
    const events = [
      ev({ kind: "tool_end", toolName: "bash", args: JSON.stringify({ command: "bun test x.ts" }), output: "3 pass\n[exit:0]" }),
      ev({ kind: "tool_end", toolName: "bash", isError: 1, args: JSON.stringify({ command: "false" }), output: "[exit:1]" }),
      ev({ kind: "tool_end", toolName: "read_file", args: JSON.stringify({ path: "a" }), output: "[exit:0]" }),
    ];
    const facts = collectCommandFacts(events);
    expect(facts).toEqual([{ command: "bun test x.ts", exitCode: 0 }]);
  });

  test("取最后一条确认提议；用户完成确认态独立采集", () => {
    const p1 = buildConfirmedProposal({ proposalText: "旧", artifactPath: "docs/a.md" });
    const p2 = buildConfirmedProposal({ proposalText: "新", artifactPath: "docs/b.md" });
    const events = [confirmEvent(p1), confirmEvent(p2, true)];
    expect(collectConfirmedProposal(events)?.artifactPath).toBe("docs/b.md");
    expect(collectUserCompletionAck(events)).toBe(true);
  });
});

describe("编排：completed todo 派生 evidenceState（不改 status）", () => {
  const content = "梳理源码 → 产出 docs/notes/x.md";

  test("无确认提议 → pending（模型自填 completed 不算完成）", () => {
    const [r] = evaluateCompletedTodos({
      todos: [{ content }],
      events: [],
      artifactFacts: [],
    });
    expect(r!.evidenceState).toBe("pending");
    expect(r!.verdict.complete).toBe(false);
  });

  test("预注册命令 exit0 → verified", () => {
    const confirmed = buildConfirmedProposal({
      proposalText: content,
      artifactPath: "docs/notes/x.md",
      verifyCommand: "bun test source.test.ts",
    });
    const events = [
      confirmEvent(confirmed),
      ev({ kind: "tool_end", toolName: "bash", args: JSON.stringify({ command: "bun test source.test.ts" }), output: "[exit:0]" }),
    ];
    const [r] = evaluateCompletedTodos({ todos: [{ content }], events, artifactFacts: [] });
    expect(r!.verdict.complete).toBe(true);
    expect(r!.verdict.evidence).toContain("preregistered_command_exit0");
    expect(r!.evidenceState).toBe("verified");
  });

  test("形态4反向：临场编命令不匹配预注册 → 仍 pending", () => {
    const confirmed = buildConfirmedProposal({
      proposalText: content,
      artifactPath: "docs/notes/x.md",
      verifyCommand: "bun test source.test.ts",
    });
    const events = [
      confirmEvent(confirmed),
      ev({ kind: "tool_end", toolName: "bash", args: JSON.stringify({ command: "true" }), output: "[exit:0]" }),
    ];
    const [r] = evaluateCompletedTodos({ todos: [{ content }], events, artifactFacts: [] });
    expect(r!.verdict.complete).toBe(false);
    expect(r!.evidenceState).toBe("pending");
  });

  test("形态4反向：确认后改原文 → hash 失效 → pending", () => {
    const confirmed = buildConfirmedProposal({ proposalText: content, artifactPath: "docs/notes/x.md" });
    const events = [confirmEvent(confirmed)];
    const [r] = evaluateCompletedTodos({
      todos: [{ content: content + "（改过）" }],
      events,
      artifactFacts: [{ path: "docs/notes/x.md", exists: true, nonempty: true, structureOk: true }],
    });
    expect(r!.verdict.complete).toBe(false);
    expect(r!.verdict.confirmationValid).toBe(false);
    expect(r!.evidenceState).toBe("pending");
  });

  test("预注册产物校验通过 → verified；用户完成确认兜底 → verified", () => {
    const confirmed = buildConfirmedProposal({ proposalText: content, artifactPath: "docs/notes/x.md" });
    const artifactFacts = [{ path: "docs/notes/x.md", exists: true, nonempty: true, structureOk: true }];
    const [r1] = evaluateCompletedTodos({ todos: [{ content }], events: [confirmEvent(confirmed)], artifactFacts });
    expect(r1!.verdict.complete).toBe(true);
    expect(r1!.verdict.evidence).toContain("preregistered_artifact");

    const [r2] = evaluateCompletedTodos({ todos: [{ content }], events: [confirmEvent(confirmed, true)], artifactFacts: [] });
    expect(r2!.verdict.complete).toBe(true);
    expect(r2!.verdict.evidence).toContain("user_completion_ack");
  });
});

describe("W4 一次打断回答 → D8 确认 payload（纯函数）", () => {
  const args = { proposalText: "梳理源码 → 产出 docs/x.md", proposedPath: "docs/x.md" };

  test("确认路径 + 按交付物验收 → confirmed 路径绑定 + userAck=true", () => {
    const out = buildD8ConfirmOutput({ ...args, pathAnswer: "确认", criteriaAnswer: "按交付物验收" });
    const o = JSON.parse(out);
    expect(o.confirmed.artifactPath).toBe("docs/x.md");
    expect(o.confirmed.proposalHash).toBe(proposalHash(args.proposalText));
    expect(o.userCompletionAck).toBe(true);
  });

  test("改用默认目录 / 我来指定 → 路径相应变化", () => {
    const o1 = JSON.parse(buildD8ConfirmOutput({ ...args, pathAnswer: "改用默认目录" }));
    expect(o1.confirmed.artifactPath).toContain("docs/work-notes/");
    const o2 = JSON.parse(buildD8ConfirmOutput({ ...args, pathAnswer: "我来指定", customPath: "my/custom.md" }));
    expect(o2.confirmed.artifactPath).toBe("my/custom.md");
  });

  test("暂不判定 → userAck=false；payload 能被 W1 采集回 confirmed", () => {
    const out = buildD8ConfirmOutput({ ...args, criteriaAnswer: "暂不判定" });
    expect(JSON.parse(out).userCompletionAck).toBe(false);
    const collected = collectConfirmedProposal([ev({ kind: "completion_evidence", output: out })]);
    expect(collected?.artifactPath).toBe("docs/x.md");
  });
});
