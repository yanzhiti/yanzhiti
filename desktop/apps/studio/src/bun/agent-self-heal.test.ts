/**
 * 失败自愈单测：错误归类、聚类、置信度封顶、建议只采纳一次。
 *
 * 纯逻辑测试，不碰数据库（与 agent-history / agent-compaction 的测试同一约定）。
 */
import { describe, expect, test } from "bun:test";

import {
  CONFIDENCE_CAP,
  ErrorLedger,
  HEAL_THRESHOLD,
  classifyFailure,
  confidenceFor,
  failureFingerprint,
  healingHintText,
  reflect,
} from "./agent-self-heal";

describe("classifyFailure：错误归类", () => {
  test("POSIX 与 Windows 的「命令不存在」都归成 command_not_found", () => {
    expect(classifyFailure("bash: ls: command not found")).toBe("command_not_found");
    // Windows cmd 的原话：这是之前 shell 兜底写死 /bin/zsh 时的典型报错。
    expect(classifyFailure("'ls' is not recognized as an internal or external command")).toBe(
      "command_not_found",
    );
  });

  test("文件不存在、权限、超时、网络各自归类", () => {
    expect(classifyFailure("ENOENT: no such file or directory")).not.toBe("unknown");
    expect(classifyFailure("Error: EACCES: permission denied")).toBe("permission_denied");
    expect(classifyFailure("command timed out after 60s")).toBe("timeout");
    expect(classifyFailure("fetch failed: ECONNREFUSED")).not.toBe("unknown");
  });

  test("认不出来就是 unknown（仍能按工具名聚类）", () => {
    expect(classifyFailure("一些从没见过的报错")).toBe("unknown");
  });
});

describe("failureFingerprint：聚类键", () => {
  test("同工具同类别 → 同一指纹（不同路径也能聚到一起）", () => {
    expect(failureFingerprint("read_file", "ENOENT: /a.ts")).toBe(
      failureFingerprint("read_file", "ENOENT: /b.ts"),
    );
  });

  test("不同类别 → 不同指纹（别把完全不同的错混成一簇）", () => {
    expect(failureFingerprint("bash", "command not found")).not.toBe(
      failureFingerprint("bash", "permission denied"),
    );
  });
});

describe("confidenceFor：随次数增长但封顶", () => {
  test("次数越多越可信", () => {
    expect(confidenceFor(2)).toBeGreaterThan(confidenceFor(1));
  });

  test("重复再多也不超过上限（不能假装确定）", () => {
    expect(confidenceFor(1_000)).toBe(CONFIDENCE_CAP);
    expect(confidenceFor(100)).toBeLessThanOrEqual(CONFIDENCE_CAP);
  });
});

describe("reflect：反思产出建议", () => {
  test("给出根因与具体建议，并带上次数与置信度", () => {
    const candidate = reflect({
      fingerprint: "bash:command_not_found",
      toolName: "bash",
      failureClass: "command_not_found",
      count: 3,
      sample: "ls: command not found",
      lastAt: 1,
    });
    expect(candidate.occurrences).toBe(3);
    expect(candidate.rootCause.length).toBeGreaterThan(0);
    expect(candidate.hint.length).toBeGreaterThan(0);
    expect(candidate.confidence).toBeCloseTo(confidenceFor(3, "command_not_found"));
  });

  test("每个类别都有非空建议（新增类别时别忘了补文案）", () => {
    for (const failureClass of [
      "command_not_found",
      "file_not_found",
      "permission_denied",
      "sandbox_blocked",
      "timeout",
      "network",
      "unknown",
    ] as const) {
      const candidate = reflect({
        fingerprint: `t:${failureClass}`,
        toolName: "t",
        failureClass,
        count: 2,
        sample: "x",
        lastAt: 1,
      });
      expect(candidate.hint.length).toBeGreaterThan(0);
    }
  });
});

describe("ErrorLedger：账本", () => {
  test("一次失败还不到阈值，不给建议（一次只是意外）", () => {
    const ledger = new ErrorLedger();
    ledger.record({ toolName: "bash", message: "ls: command not found" });
    expect(ledger.candidates()).toHaveLength(0);
    expect(ledger.size).toBe(1);
  });

  test("同类失败重复到阈值 → 产出一条建议", () => {
    const ledger = new ErrorLedger();
    ledger.record({ toolName: "bash", message: "ls: command not found" });
    ledger.record({ toolName: "bash", message: "grep: command not found" });
    const candidates = ledger.candidates();
    expect(candidates).toHaveLength(1);
    expect(candidates[0]!.failureClass).toBe("command_not_found");
    expect(candidates[0]!.occurrences).toBe(HEAL_THRESHOLD);
  });

  test("采纳后不再重复提醒（否则每一步都刷同一句话）", () => {
    const ledger = new ErrorLedger();
    ledger.record({ toolName: "bash", message: "ls: command not found" });
    ledger.record({ toolName: "bash", message: "grep: command not found" });
    const first = ledger.candidates();
    for (const candidate of first) ledger.adopt(candidate.fingerprint);
    expect(ledger.candidates()).toHaveLength(0);
  });

  test("不同类别各自成簇，互不影响", () => {
    const ledger = new ErrorLedger();
    ledger.record({ toolName: "bash", message: "ls: command not found" });
    ledger.record({ toolName: "bash", message: "ls: command not found" });
    ledger.record({ toolName: "read_file", message: "EACCES: permission denied" });
    ledger.record({ toolName: "read_file", message: "EACCES: permission denied" });
    expect(ledger.candidates()).toHaveLength(2);
  });
});

describe("healingHintText：注入文案", () => {
  test("没有建议时返回空串（正常路径上一句话都不多说）", () => {
    expect(healingHintText([])).toBe("");
  });

  test("文案带上工具、次数、根因与建议", () => {
    const text = healingHintText([
      {
        fingerprint: "bash:command_not_found",
        toolName: "bash",
        failureClass: "command_not_found",
        rootCause: "命令不存在",
        hint: "换个命令",
        confidence: 0.65,
        occurrences: 2,
        sample: "ls: command not found",
      },
    ]);
    expect(text).toContain("失败自愈");
    expect(text).toContain("bash");
    expect(text).toContain("换个命令");
  });
});
