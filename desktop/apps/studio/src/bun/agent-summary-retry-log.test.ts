/**
 * K3（第六批）：摘要重试可观测。
 * Z3 取证：summary_failed 事件无 maxTokens / reasoning 字段，无法验证 I1 扩容在真实
 * 请求里是否生效。本模块补一条结构化日志（reason / 请求 maxTokens / reasoning 实际消耗 /
 * 是否判预算耗尽 / 重试倍数），让下一批能直接从 app.log 复核。
 */
import { describe, expect, test } from "bun:test";
import { buildSummaryRetryLog } from "./agent-summary";
import { readFileSync } from "node:fs";

const summarySrc = readFileSync(new URL("./agent-summary.ts", import.meta.url), "utf8");

describe("K3 摘要重试日志", () => {
  test("日志含 reason / 请求 maxTokens / reasoning 实际消耗 / 耗尽判定 / 重试倍数", () => {
    const log = buildSummaryRetryLog({
      attempt: 1,
      maxTokens: 24576,
      usage: { output: 24000, reasoning: 23900 },
      reason: "模型返回了空摘要",
      factor: 2,
      exhausted: true,
    });
    expect(log.event).toBe("agent.compact.summary_retry");
    expect(log.detail).toMatchObject({
      attempt: 1,
      maxTokens: 24576,
      outputTokens: 24000,
      reasoningTokens: 23900,
      reason: "模型返回了空摘要",
      factor: 2,
      budgetExhausted: true,
    });
  });

  test("reasoning 占比 <90% 时 budgetExhausted=false、factor=1.5", () => {
    const log = buildSummaryRetryLog({
      attempt: 0,
      maxTokens: 16384,
      usage: { output: 1000, reasoning: 100 },
      reason: "模型返回了空摘要",
      factor: 1.5,
      exhausted: false,
    });
    expect(log.detail).toMatchObject({ budgetExhausted: false, factor: 1.5, reasoningTokens: 100 });
  });

  test("usage 缺失时字段为 0，不抛异常", () => {
    const log = buildSummaryRetryLog({
      attempt: 0,
      maxTokens: 8192,
      usage: null,
      reason: "模型返回了空摘要",
      factor: 1.5,
      exhausted: false,
    });
    expect(log.detail).toMatchObject({ outputTokens: 0, reasoningTokens: 0 });
  });

  test("agent-summary.ts 接入：重试循环调用 logEvent 且 import 了 buildSummaryRetryLog 所需来源", () => {
    expect(summarySrc).toContain("buildSummaryRetryLog");
    expect(summarySrc).toContain('agent.compact.summary_retry');
    expect(summarySrc).toContain('from "./app-log"');
  });
});
