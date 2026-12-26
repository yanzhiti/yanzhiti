import { describe, expect, it } from "bun:test";
import { detectVideoTimeoutMs } from "./video-timeout-detector";

describe("detectVideoTimeoutMs", () => {
  it("短提示（<500）返回 600s", () => {
    expect(detectVideoTimeoutMs(0)).toBe(600_000);
    expect(detectVideoTimeoutMs(100)).toBe(600_000);
    expect(detectVideoTimeoutMs(499)).toBe(600_000);
  });

  it("长提示（≥500）返回 900s", () => {
    expect(detectVideoTimeoutMs(500)).toBe(900_000);
    expect(detectVideoTimeoutMs(1000)).toBe(900_000);
  });

  it("永不低于默认 600s", () => {
    for (const n of [0, 100, 500, 1000]) {
      expect(detectVideoTimeoutMs(n)).toBeGreaterThanOrEqual(600_000);
    }
  });
});
