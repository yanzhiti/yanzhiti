import { describe, expect, it } from "bun:test";
import { detectInteractionTimeoutMs } from "./interaction-timeout-detector";

describe("detectInteractionTimeoutMs", () => {
  it("简单请求（<200）返回 600s", () => {
    expect(detectInteractionTimeoutMs(0)).toBe(600_000);
    expect(detectInteractionTimeoutMs(100)).toBe(600_000);
    expect(detectInteractionTimeoutMs(199)).toBe(600_000);
  });

  it("复杂请求（≥200）返回 900s", () => {
    expect(detectInteractionTimeoutMs(200)).toBe(900_000);
    expect(detectInteractionTimeoutMs(500)).toBe(900_000);
  });
});
