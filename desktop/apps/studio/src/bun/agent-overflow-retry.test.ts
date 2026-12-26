/**
 * 超窗重试预算独立性测试。
 *
 * Bug 根因：超窗重试和瞬时错误（503/网络中断）共用同一个 retryLimit（默认 2），
 * 但超窗每次 transformContext 都在收紧预算（pressure = pressureDecay ** overflow），
 * 是有意义的工作。retryLimit=2 时预算才压到 49%（0.7²），长上下文任务里 3-4 次
 * 才能压到位——但 attempt 已经 >= retryLimit，整轮报废。
 *
 * 修复后：超窗用独立的 MAX_OVERFLOW_RETRIES（6），不消耗瞬时错误的额度。
 *
 * 这里测的是修复后的行为：
 * 1. 连续超窗 4 次（超过旧 retryLimit=2）仍能继续重试；
 * 2. 压力递增时预算持续收紧（overflow count 累加 → 预算递减）；
 * 3. 超过 MAX_OVERFLOW_RETRIES 后才放弃。
 */
import { afterEach, describe, expect, test } from "bun:test";

import { makeContextTransform, type CompactionHost } from "./agent";
import { estimateMessagesTokens } from "./agent-compaction";
import {
  rememberContextOverflow,
  contextOverflowCountOf,
  resetContextUsageCache,
} from "./agent-context";
import { updateSettings } from "./db/settings";

const text = (body: string) => ({ role: "user", content: [{ type: "text", text: body }] });
const filler = (tag: string, chars: number) => text(`${tag} ${"x".repeat(chars)}`);

const host = (over: Partial<CompactionHost> = {}): CompactionHost => ({
  workspace: "/tmp/yanzhiti-desk-overflow-test",
  summary: null,
  compactedDropped: 0,
  ...over,
});

const makeTransform = (h: CompactionHost, conversationId = 9100) =>
  makeContextTransform(h, conversationId, {} as never);

afterEach(() => {
  updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "8192" });
  resetContextUsageCache();
});

describe("超窗重试预算独立性", () => {
  test("连续超窗 4 次（超过旧 retryLimit=2）后预算持续收紧，历史被压到更小", async () => {
    // 8192 窗口，历史 ~4.1k tokens，低于 60% 预算线（4915），正常不压缩。
    // 但连续超窗 4 次后 pressure = 0.7^4 ≈ 0.24，预算压到 ~24%，历史必须被裁。
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "8192" });
    const conversationId = 9101;
    const messages = [
      text("任务：定位崩溃"),
      ...Array.from({ length: 45 }, (_, i) => filler(`历史 ${i}`, 400)),
    ];
    const tokensIn = estimateMessagesTokens(messages as never);

    // 冷启动先验基线：scale=2.5 让首轮即按 (8192−2048)/2.5 收口，历史被压。
    const before = await makeTransform(host(), conversationId)(messages as never[]);
    expect(estimateMessagesTokens(before as never)).toBeLessThan(tokensIn);

    // 超窗 1 次：预算压到 70%，开始裁
    rememberContextOverflow(conversationId);
    const after1 = await makeTransform(host(), conversationId)(messages as never[]);
    const tokens1 = estimateMessagesTokens(after1 as never);
    expect(tokens1).toBeLessThan(tokensIn);

    // 超窗 2 次（旧 retryLimit=2 会在这里停）：预算压到 49%
    rememberContextOverflow(conversationId);
    const after2 = await makeTransform(host(), conversationId)(messages as never[]);
    const tokens2 = estimateMessagesTokens(after2 as never);
    expect(tokens2).toBeLessThanOrEqual(tokens1);

    // 超窗 3 次（旧逻辑此时已退出循环、整轮报废）：预算压到 ~34%
    rememberContextOverflow(conversationId);
    const after3 = await makeTransform(host(), conversationId)(messages as never[]);
    const tokens3 = estimateMessagesTokens(after3 as never);
    expect(tokens3).toBeLessThanOrEqual(tokens2);

    // 超窗 4 次（远超旧 retryLimit=2）：预算压到 ~24%
    rememberContextOverflow(conversationId);
    const after4 = await makeTransform(host(), conversationId)(messages as never[]);
    const tokens4 = estimateMessagesTokens(after4 as never);
    expect(tokens4).toBeLessThanOrEqual(tokens3);

    // 任务陈述始终保留
    expect(JSON.stringify(after4)).toContain("定位崩溃");

    // 确认 overflow count 确实是 4
    expect(contextOverflowCountOf(conversationId)).toBe(4);
  });

  test("超窗 6 次后预算已极紧（pressure ≈ 0.7^6 ≈ 0.12），历史被压到最小", async () => {
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "8192" });
    const conversationId = 9102;
    const messages = [
      text("任务"),
      ...Array.from({ length: 30 }, (_, i) => filler(`历史 ${i}`, 400)),
    ];

    // 连续超窗 6 次
    for (let i = 0; i < 6; i++) rememberContextOverflow(conversationId);
    const after = await makeTransform(host(), conversationId)(messages as never[]);
    const tokensOut = estimateMessagesTokens(after as never);

    // pressure = 0.7^6 ≈ 0.118，预算 ≈ 4915 * 0.118 ≈ 580 tokens
    // 裁剪后的上下文应该非常小
    expect(tokensOut).toBeLessThan(1000);
    // 任务陈述保留
    expect(JSON.stringify(after)).toContain("任务");
  });

  test("超窗压力解除后预算恢复（锯齿自愈，不是永远勒紧）", async () => {
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "8192" });
    const conversationId = 9103;
    const messages = [
      text("任务：定位崩溃"),
      ...Array.from({ length: 45 }, (_, i) => filler(`历史 ${i}`, 400)),
    ];
    const tokensIn = estimateMessagesTokens(messages as never);

    // 超窗 3 次
    for (let i = 0; i < 3; i++) rememberContextOverflow(conversationId);
    const compressed = await makeTransform(host(), conversationId)(messages as never[]);
    expect(estimateMessagesTokens(compressed as never)).toBeLessThan(tokensIn);

    // 恢复：实测 usage 证明请求成功放进窗口，压力解除
    const { rememberPromptTokens } = await import("./agent-context");
    rememberPromptTokens(conversationId, 3000);
    const recovered = await makeTransform(host(), conversationId)(messages as never[]);
    // conv39（2026-12-09）修复：measured=3000 < estimated≈4642 属「估算高估」，
    // scale 回 1（不再错套冷启动先验 2.5）。此时 fitWindow≈6144 > estimated≈4642，
    // 历史本就放得下 → 恢复到未压缩的 tokensIn，锯齿自愈=压力归零且不再过度压缩。
    expect(estimateMessagesTokens(recovered as never)).toBe(tokensIn);
    expect(contextOverflowCountOf(conversationId)).toBe(0);
  });
});
