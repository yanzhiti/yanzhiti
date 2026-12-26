/**
 * 2c-②：摘要熔断半开探针的可观测性测试（只加观测，不改熔断策略 / 摘要逻辑）。
 *
 * 证据等级：纯构造（人工构造 SummaryCircuitHost + 源码接线断言，非 app.log 重建）。
 * 验收点：① 空摘要原始返回值截断字段存在且有界；② 每次探针记结构化事件
 *（failCount + rawSummary）；③ 探针判定必须在 recordSummaryFailure 之前（时序陷阱）。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import {
  SUMMARY_CIRCUIT_THRESHOLD,
  SUMMARY_CIRCUIT_COOLDOWN,
  summaryCircuitHalfOpenProbe,
  summaryCircuitOpen,
  type SummaryCircuitHost,
} from "./agent-summary-circuit";
import { SUMMARY_RAW_RETURN_MAX_CHARS, type SummarizeOutcome } from "./agent-summary";

const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf-8");
const summarySrc = readFileSync(new URL("./agent-summary.ts", import.meta.url), "utf-8");

describe("2c-② 空摘要原始返回值：截断字段有界", () => {
  test("截断常量存在且合理（200 字符），失败返回类型带 rawSummary 可选字段", () => {
    expect(SUMMARY_RAW_RETURN_MAX_CHARS).toBe(200);
    // 类型层：SummarizeOutcome 的失败分支能携带 rawSummary（构造一个验证字段可用）
    const failed: SummarizeOutcome = { ok: false, reason: "模型返回了空摘要", rawSummary: "   " };
    if (!failed.ok) expect(failed.rawSummary).toBe("   ");
  });

  test("空摘要分支用 slice 截断存储原始返回值（源码接线断言）", () => {
    expect(summarySrc).toContain("rawSummary: String(summary ?? \"\").slice(0, SUMMARY_RAW_RETURN_MAX_CHARS)");
    // 判定逻辑未改：仍是 !summary
    expect(summarySrc).toContain("if (!summary)");
  });
});

describe("2c-② 探针事件接线（成/败配对可追踪）", () => {
  test("失败分支记 summary_failed 含 failCount + rawSummary + isProbe", () => {
    expect(agentSrc).toContain('event: "agent.compact.summary_failed"');
    const failedBlock = agentSrc.slice(
      agentSrc.indexOf('event: "agent.compact.summary_failed"'),
      agentSrc.indexOf('event: "agent.compact.summary_failed"') + 700,
    );
    expect(failedBlock).toContain("failCount: host.summaryFailCount");
    expect(failedBlock).toContain("rawSummary: outcome.rawSummary");
    expect(failedBlock).toContain("isProbe: wasProbe");
  });

  test("探针失败单独记 summary_probe_failed 结构化事件（含 failCount + rawSummary）", () => {
    expect(agentSrc).toContain('event: "agent.compact.summary_probe_failed"');
    const probeBlock = agentSrc.slice(
      agentSrc.indexOf('event: "agent.compact.summary_probe_failed"'),
      agentSrc.indexOf('event: "agent.compact.summary_probe_failed"') + 500,
    );
    expect(probeBlock).toContain("failCount: host.summaryFailCount");
    expect(probeBlock).toContain("rawSummary");
    expect(probeBlock).toContain("circuitStillOpen");
  });
});

describe("2c-② 探针判定时序陷阱（必须在 recordSummaryFailure 之前）", () => {
  test("failCount=6 放行探针，+1 变 7 后不再满足——事后判定会漏标", () => {
    const before: SummaryCircuitHost = { summaryFailCount: 6 };
    expect(summaryCircuitOpen(before)).toBe(true);
    expect(summaryCircuitHalfOpenProbe(before)).toBe(true); // 冷却到点，放行探针

    // 模拟 recordSummaryFailure(host) 之后
    const after: SummaryCircuitHost = { summaryFailCount: 7 };
    expect(summaryCircuitOpen(after) && summaryCircuitHalfOpenProbe(after)).toBe(false);
    // 这正是「wasProbe 必须在 +1 前判定」的原因
  });

  test("源码：wasProbe 判定在 recordSummaryFailure 调用之前", () => {
    const failIdx = agentSrc.indexOf('event: "agent.compact.summary_failed"');
    const region = agentSrc.slice(failIdx - 600, failIdx);
    const wasProbeIdx = region.indexOf("const wasProbe =");
    const recordFailIdx = region.indexOf("recordSummaryFailure(host)");
    expect(wasProbeIdx).toBeGreaterThan(-1);
    expect(recordFailIdx).toBeGreaterThan(wasProbeIdx); // wasProbe 在前
  });
});
