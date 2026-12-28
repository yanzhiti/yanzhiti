import { describe, expect, test } from "bun:test";

import { explainRsiDecision, sanitizeRsiText } from "./rsi-gate-explanation";

/**
 * Issue #18：自进化页面门禁解释与健康度来源必须可见，且绝不泄露密钥 / 本机绝对路径。
 */
describe("RSI 门禁解释脱敏", () => {
  test("脱敏密钥、令牌与 Windows / Unix 绝对路径", () => {
    const raw =
      'adopt failed at C:\\Users\\LML\\secret\\patch.ts with sk-abcdef123456 and Bearer tok_123456, token=ghp_1234567890, see file:///D:/GIT/private/a.ts or /home/lml/.ssh/id_rsa';
    const safe = sanitizeRsiText(raw);
    expect(safe).not.toContain("C:\\Users");
    expect(safe).not.toContain("sk-abcdef123456");
    expect(safe).not.toContain("Bearer tok_123456");
    expect(safe).not.toContain("ghp_1234567890");
    expect(safe).not.toContain("file:///D:/GIT");
    expect(safe).not.toContain("/home/lml");
    expect(safe).toContain("[path]");
    expect(safe).toContain("[REDACTED]");
    expect(safe.length).toBeLessThanOrEqual(160);
  });

  test("拒绝原因与门禁明细可见，健康度来源标注出处", () => {
    const explanation = explainRsiDecision({
      adopted: false,
      reason: "候选补丁未通过测试",
      machineReason: "pytest regression in C:\\repo\\tests\\a.test.ts",
      score: 0.42,
      benchmarkScore: 3,
      benchmarkTotal: 7,
      confidence: 0.8,
      llmShouldAdopt: true,
      machineShouldAdopt: false,
      gates: [
        { name: "syntax", ok: true, reason: "ok" },
        { name: "pytest", ok: false, reason: "failed with api_key=sk-secret123" },
      ],
    });
    expect(explanation.reason).toContain("pytest regression");
    expect(explanation.reason).not.toContain("C:\\repo");
    expect(explanation.gates).toHaveLength(2);
    expect(explanation.gates[1]!.ok).toBe(false);
    expect(explanation.gates[1]!.reason).not.toContain("sk-secret123");
    expect(explanation.healthSources.join(" | ")).toContain("健康分 0.42");
    expect(explanation.healthSources.join(" | ")).toContain("机器门禁综合评分");
    expect(explanation.healthSources.join(" | ")).toContain("基准测试 3/7");
    expect(explanation.healthSources.join(" | ")).toContain("置信度 80%");
    expect(explanation.healthSources.join(" | ")).toContain("机器门禁结论：拒绝");
    expect(explanation.healthSources.join(" | ")).toContain("模型建议：采纳");
    expect(explanation.healthSources.join(" | ")).toContain("门禁通过 1/2 项");
  });

  test("采纳原因与缺省文案", () => {
    const adopted = explainRsiDecision({ adopted: true, machineReason: "12 gates passed" });
    expect(adopted.reason).toBe("12 gates passed");
    expect(adopted.gates).toEqual([]);
    expect(adopted.healthSources).toEqual([]);

    const empty = explainRsiDecision(null);
    expect(empty.reason).toBe("");
    expect(empty.healthSources).toEqual([]);

    const fallback = explainRsiDecision({ adopted: false });
    expect(fallback.reason).toContain("机器门禁未通过");
  });
});
