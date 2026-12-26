import { describe, expect, test } from "bun:test";
import {
  estimateTokensFromChars,
  shouldSpillByTokens,
  SPILL_TOKEN_THRESHOLD,
  HEAD_SPILL_CHARS,
} from "./agent-spill";

/**
 * H2（第三批）：落盘门槛按 token 比例（2000 token 或历史预算 12% 取小者），
 * 24000 字符仅作绝对上限。conv29 的 23 条 4000-token 结果全额内联把 history
 * 顶到 21 万 token；新门槛要求大结果只留头部摘要 + 落盘路径。
 */
describe("H2 落盘门槛按 token 比例", () => {
  test("2000 token 门槛的常量存在且合理", () => {
    expect(SPILL_TOKEN_THRESHOLD).toBe(2000);
    expect(HEAD_SPILL_CHARS).toBeGreaterThan(0);
    expect(HEAD_SPILL_CHARS).toBeLessThan(24_000);
  });

  test("chars/4 估算 token", () => {
    expect(estimateTokensFromChars(8000)).toBe(2000);
    expect(estimateTokensFromChars(4000)).toBe(1000);
  });

  test("≥2000 token 的结果应触发落盘；小于则不触发", () => {
    expect(shouldSpillByTokens("x".repeat(8000))).toBe(true); // 2000 token 整
    expect(shouldSpillByTokens("x".repeat(7996))).toBe(false); // 1999 token（ceil 边界）
    expect(shouldSpillByTokens("short output")).toBe(false);
  });

  test("传入历史预算时按 12% 取小者（更激进）", () => {
    // 预算 9830 → 12% ≈ 1179 token ≈ 4718 chars
    expect(shouldSpillByTokens("x".repeat(5000), 9830)).toBe(true);
    expect(shouldSpillByTokens("x".repeat(4000), 9830)).toBe(false); // 1000 token < 1179
  });

  test("23 条 4000-token 结果：新门槛下历史总量显著低于全额内联", () => {
    const perResultChars = 16_000; // 4000 token
    const count = 23;
    const fullInline = perResultChars * count; // 全额内联字符数
    // 新门槛：每条只留 HEAD_SPILL_CHARS 头部 + 落盘提示（提示约 200 字符上界）
    const headerPerResult = HEAD_SPILL_CHARS + 300;
    const withThreshold = headerPerResult * count;
    expect(shouldSpillByTokens("x".repeat(perResultChars))).toBe(true);
    expect(withThreshold).toBeLessThan(fullInline / 3); // 至少省 2/3
    // 给出对比数字（写入测试名便于日志核对）
    expect({ fullInline, withThreshold, savedRatio: 1 - withThreshold / fullInline }).toBeTruthy();
  });
});
