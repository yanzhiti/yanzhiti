/**
 * P2 完成证据门接线层测试（IMPL-2，构造数据③）。
 *
 * 验收：①「待确认」是派生显示态、不改 status 枚举；②一次打断合并 D7+D3；
 * ③确认绑定提议原文 hash；④默认路径。doom 检测器输入不在本文件范围（由 doom 102/0 复测保证）。
 */
import { describe, expect, test } from "bun:test";
import { proposalHash } from "./agent-completion-evidence";
import {
  DEFAULT_EVIDENCE_DIR,
  buildCombinedAskUserQuestions,
  buildConfirmedProposal,
  defaultArtifactPath,
  deriveTodoEvidenceState,
} from "./agent-completion-evidence-wiring";

describe("派生显示态：待确认不改 status 枚举", () => {
  test("completed 无证据 → pending（UI 显示待确认，status 仍 completed）", () => {
    expect(deriveTodoEvidenceState({ todoStatus: "completed" })).toBe("pending");
    expect(deriveTodoEvidenceState({ todoStatus: "completed", verdict: null })).toBe("pending");
  });

  test("completed + 外部证据通过 → verified", () => {
    const verdict = {
      complete: true,
      evidence: ["preregistered_artifact" as const],
      reason: "ok",
      confirmationValid: true,
    };
    expect(deriveTodoEvidenceState({ todoStatus: "completed", verdict })).toBe("verified");
  });

  test("completed + 证据判不出 → pending；非 completed → unknown（按原 status 显示）", () => {
    const verdict = { complete: false, evidence: [], reason: "no", confirmationValid: true };
    expect(deriveTodoEvidenceState({ todoStatus: "completed", verdict })).toBe("pending");
    expect(deriveTodoEvidenceState({ todoStatus: "in_progress", verdict })).toBe("unknown");
    expect(deriveTodoEvidenceState({ todoStatus: "pending" })).toBe("unknown");
  });
});

describe("一次打断（约束②）：D7 路径确认 + D3 完成判据合并为一组提问", () => {
  const qs = buildCombinedAskUserQuestions({
    goal: "梳理 apps/studio 源码分层",
    proposedPath: "docs/work-notes/source-layers.md",
    verifyCommand: "bun test source.test.ts",
  });

  test("同时含路径提议确认问与完成判据问（两个问题，一次 ask_user）", () => {
    expect(qs.length).toBe(2);
    expect(qs[0]!.header).toBe("交付物确认");
    expect(qs[1]!.header).toBe("完成判据");
  });

  test("确认问绑定建议路径与验证命令（原文入问句，供确认绑 hash）", () => {
    expect(qs[0]!.question).toContain("docs/work-notes/source-layers.md");
    expect(qs[0]!.question).toContain("bun test source.test.ts");
    expect(qs[0]!.question).toContain("改动路径需重新确认");
  });

  test("每问都带具体选项（对齐 ask_user 偏好）", () => {
    expect(qs.every((q) => q.options.length >= 2)).toBe(true);
  });
});

describe("确认绑定提议原文 hash（约束①）", () => {
  test("确认记录绑定 proposalText 的 hash，原文变则 hash 变", () => {
    const text = "梳理 X → 产出 docs/notes/x.md";
    const c = buildConfirmedProposal({
      proposalText: text,
      artifactPath: "docs/notes/x.md",
      verifyCommand: "bun test x.test.ts",
    });
    expect(c.proposalHash).toBe(proposalHash(text));
    expect(c.proposalHash).not.toBe(proposalHash(text + "（改）"));
    expect(c.verifyCommand).toBe("bun test x.test.ts");
  });

  test("无验证命令的软目标不写 verifyCommand 字段", () => {
    const c = buildConfirmedProposal({ proposalText: "梳理 Y", artifactPath: "docs/y.md" });
    expect(c.verifyCommand).toBeUndefined();
  });
});

describe("默认交付物路径（D7=(b) 固定目录默认值）", () => {
  test("落在默认目录下，文件名由目标 slug 化", () => {
    const p = defaultArtifactPath("梳理 apps/studio 源码分层");
    expect(p.startsWith(`${DEFAULT_EVIDENCE_DIR}/`)).toBe(true);
    expect(p.endsWith(".md")).toBe(true);
  });
});
