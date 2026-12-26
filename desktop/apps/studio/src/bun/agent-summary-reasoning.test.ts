import { describe, expect, test } from "bun:test";
import {
  summarizeHistory,
  AGENT_SUMMARY_REASONING_RESERVE,
  summaryBudgetWithReserve,
  isReasoningExhausted,
} from "./agent-summary";

/**
 * 第四批（H4 落地 / 根因 X1+G1）：摘要引擎被 reasoning 饿死修复。
 * 背景：completeSimple({maxTokens}) 无 reasoning 配置，thinking 非 off 时 reasoning
 * 从 maxTokens 扣（实测 8192 预算 reasoning 吃 8187、正文 0）→ 空摘要 → 熔断。
 */
describe("I1 摘要预算扩容（reasoning reserve）", () => {
  test("默认 reserve = 8192", () => {
    expect(AGENT_SUMMARY_REASONING_RESERVE).toBe(8192);
  });

  test("预算 = base + reserve（可配）", () => {
    expect(summaryBudgetWithReserve(16384)).toBe(24576);
    expect(summaryBudgetWithReserve(2048, 4096)).toBe(6144);
    expect(summaryBudgetWithReserve(16384, 0)).toBe(16384);
  });

  test("集成：mock reasoning 吃满预算（正文 0），扩容后正文非空", async () => {
    // 模型按 maxTokens 消耗：reasoning 吃掉 (maxTokens - 500)，正文留 500。
    // 旧代码 base=1000 时 reasoning=500<90%，但正文仍有——这里直接模拟"reasoning 固定吃 8192"：
    // 只有预算 >8192 才有正文空间。新代码 base+reserve 才满足。
    const calls: number[] = [];
    const models = {
      completeSimple: async (
        _m: unknown,
        _o: unknown,
        settings: { maxTokens: number },
      ) => {
        calls.push(settings.maxTokens);
        const reasoning = 8192;
        const text = settings.maxTokens > reasoning + 200 ? "## 目标\n已扩容出正文" : "";
        return {
          content: [{ type: "text", text }],
          usage: { input: 100, output: Math.min(settings.maxTokens, reasoning + 200), reasoning: Math.min(reasoning, settings.maxTokens) },
        } as never;
      },
    } as never;
    const history = [{ role: "user", content: [{ type: "text", text: "任务" }] }];
    const outcome = await summarizeHistory({
      messages: history as never,
      cut: 1,
      models,
      model: { name: "fake" } as never,
      maxTokens: 2048,
      reasoningReserve: 8192,
    });
    expect(outcome).toMatchObject({ ok: true });
    // 首次预算应为 base+reserve=10240，>8192+200 → 有正文
    expect(calls[0]).toBe(10240);
  });
});

describe("I2 空正文分级：预算耗尽 vs 模型失败", () => {
  test("reasoning 占比 ≥90% 判为预算耗尽", () => {
    expect(isReasoningExhausted({ output: 8192, reasoning: 8187 }, 8192)).toBe(true);
    expect(isReasoningExhausted({ output: 1000, reasoning: 950 }, 1000)).toBe(true); // 95%
    expect(isReasoningExhausted({ output: 1000, reasoning: 500 }, 1000)).toBe(false); // 50%
    expect(isReasoningExhausted(undefined, 1000)).toBe(false);
    expect(isReasoningExhausted({ output: 0, reasoning: 0 }, 1000)).toBe(false);
  });

  test("集成：首次空（预算耗尽）+ 加倍后成功 → 不消耗熔断计数", async () => {
    const calls: number[] = [];
    const models = {
      completeSimple: async (_m: unknown, _o: unknown, settings: { maxTokens: number }) => {
        calls.push(settings.maxTokens);
        if (calls.length === 1) {
          // 首次：reasoning 吃满预算，正文空
          return {
            content: [{ type: "text", text: "" }],
            usage: { input: 100, output: settings.maxTokens, reasoning: settings.maxTokens },
          } as never;
        }
        // 加倍后成功
        return {
          content: [{ type: "text", text: "## 目标\n恢复成功" }],
          usage: { input: 100, output: 300, reasoning: 50 },
        } as never;
      },
    } as never;
    const history = [{ role: "user", content: [{ type: "text", text: "任务" }] }];
    const outcome = await summarizeHistory({
      messages: history as never,
      cut: 1,
      models,
      model: { name: "fake" } as never,
      maxTokens: 1000,
      reasoningReserve: 0, // 隔离 I1，只测 I2 的分级重试
    });
    expect(outcome).toMatchObject({ ok: true, summary: "## 目标\n恢复成功" });
    // 预算耗尽 → 加倍重试（2000），不是 1.5×
    expect(calls[0]).toBe(1000);
    expect(calls[1]).toBe(2000);
  });
});
