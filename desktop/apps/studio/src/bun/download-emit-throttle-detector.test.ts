import { describe, it, expect } from "bun:test";
import { detectEmitThrottleMs } from "./download-emit-throttle-detector";

describe("detectEmitThrottleMs", () => {
  it("returns 300ms for 0-1 downloads", () => {
    expect(detectEmitThrottleMs(0)).toBe(300);
    expect(detectEmitThrottleMs(1)).toBe(300);
  });

  it("returns 400ms for 2-3 downloads", () => {
    expect(detectEmitThrottleMs(2)).toBe(400);
    expect(detectEmitThrottleMs(3)).toBe(400);
  });

  it("returns 500ms for 4-7 downloads", () => {
    expect(detectEmitThrottleMs(4)).toBe(500);
    expect(detectEmitThrottleMs(7)).toBe(500);
  });

  it("returns 600ms for 8-15 downloads", () => {
    expect(detectEmitThrottleMs(8)).toBe(600);
    expect(detectEmitThrottleMs(15)).toBe(600);
  });

  it("returns 800ms cap for 16+ downloads", () => {
    expect(detectEmitThrottleMs(16)).toBe(800);
    expect(detectEmitThrottleMs(32)).toBe(800);
  });

  it("is monotonically non-decreasing", () => {
    let prev = 0;
    for (let i = 0; i <= 32; i++) {
      const v = detectEmitThrottleMs(i);
      expect(v).toBeGreaterThanOrEqual(prev);
      prev = v;
    }
  });
});
