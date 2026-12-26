import { describe, it, expect } from "bun:test";
import { detectStaleThresholdMs } from "./watchdog-stale-threshold-detector";

describe("detectStaleThresholdMs", () => {
  it("returns 35s for running status", () => {
    expect(detectStaleThresholdMs("running")).toBe(35_000);
  });

  it("returns 35s for shutdown status", () => {
    expect(detectStaleThresholdMs("shutdown")).toBe(35_000);
  });

  it("returns 60s for suspended status", () => {
    expect(detectStaleThresholdMs("suspended")).toBe(60_000);
  });
});
