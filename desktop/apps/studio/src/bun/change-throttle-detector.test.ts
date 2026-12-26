import { describe, expect, it } from "bun:test";
import { DEFAULT_CHANGE_THROTTLE_MS, getChangeThrottleMs } from "./change-throttle-detector";

describe("change-throttle-detector", () => {
  it("默认场景返回基线值", () => {
    expect(getChangeThrottleMs(1, 1)).toBe(DEFAULT_CHANGE_THROTTLE_MS);
  });

  it("监听者多时加大节流", () => {
    expect(getChangeThrottleMs(8, 1)).toBeGreaterThanOrEqual(150);
    expect(getChangeThrottleMs(15, 1)).toBeGreaterThanOrEqual(200);
  });

  it("服务器多时加大节流", () => {
    expect(getChangeThrottleMs(1, 5)).toBeGreaterThanOrEqual(150);
    expect(getChangeThrottleMs(1, 10)).toBeGreaterThanOrEqual(250);
  });

  it("钳位到 [50, 500]", () => {
    expect(getChangeThrottleMs(0, 0)).toBeGreaterThanOrEqual(50);
    expect(getChangeThrottleMs(0, 0)).toBeLessThanOrEqual(500);
    expect(getChangeThrottleMs(1000, 1000)).toBeLessThanOrEqual(500);
  });
});
