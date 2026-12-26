import { describe, expect, it } from "bun:test";
import { detectGuiLaunchWaitMs } from "./gui-launch-wait-detector";

describe("detectGuiLaunchWaitMs", () => {
  it("4核无超时 = 20s（默认）", () => {
    expect(detectGuiLaunchWaitMs({ cpuCores: 4, hadPriorTimeout: false })).toBe(20_000);
  });

  it("8核无超时 = 15s（快机器）", () => {
    expect(detectGuiLaunchWaitMs({ cpuCores: 8, hadPriorTimeout: false })).toBe(15_000);
  });

  it("2核无超时 = 30s（慢机器）", () => {
    expect(detectGuiLaunchWaitMs({ cpuCores: 2, hadPriorTimeout: false })).toBe(30_000);
  });

  it("4核有超时 = 25s", () => {
    expect(detectGuiLaunchWaitMs({ cpuCores: 4, hadPriorTimeout: true })).toBe(25_000);
  });

  it("2核有超时 = 35s", () => {
    expect(detectGuiLaunchWaitMs({ cpuCores: 2, hadPriorTimeout: true })).toBe(35_000);
  });

  it("不低于下限 10s", () => {
    expect(detectGuiLaunchWaitMs({ cpuCores: 32, hadPriorTimeout: false })).toBeGreaterThanOrEqual(
      10_000,
    );
  });

  it("不超过上限 60s", () => {
    expect(detectGuiLaunchWaitMs({ cpuCores: 1, hadPriorTimeout: true })).toBeLessThanOrEqual(
      60_000,
    );
  });

  it("核多等待短", () => {
    const slow = detectGuiLaunchWaitMs({ cpuCores: 2, hadPriorTimeout: false });
    const fast = detectGuiLaunchWaitMs({ cpuCores: 16, hadPriorTimeout: false });
    expect(fast).toBeLessThan(slow);
  });
});
