import { describe, expect, it } from "bun:test";
import { detectVerifyMaxTokens } from "./verify-max-tokens-detector";

describe("detectVerifyMaxTokens", () => {
  it("40 句云端返回 2048（匹配原默认值）", () => {
    expect(detectVerifyMaxTokens(40, false)).toBe(2048);
  });
  it("40 句本地降低 25%", () => {
    expect(detectVerifyMaxTokens(40, true)).toBe(1536);
  });
  it("20 句云端", () => {
    expect(detectVerifyMaxTokens(20, false)).toBe(1088);
  });
  it("10 句本地", () => {
    // 10*48+128=608, *0.75=456, floor 512
    expect(detectVerifyMaxTokens(10, true)).toBe(512);
  });
  it("封顶 4096", () => {
    expect(detectVerifyMaxTokens(100, false)).toBe(4096);
  });
  it("下限 512", () => {
    expect(detectVerifyMaxTokens(1, true)).toBe(512);
  });
});
