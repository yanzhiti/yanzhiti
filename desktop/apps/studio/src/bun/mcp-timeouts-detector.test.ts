import { describe, it, expect } from "bun:test";
import { detectMcpTimeouts } from "./mcp-timeouts-detector";

describe("detectMcpTimeouts", () => {
  it("returns defaults for 0-1 connections", () => {
    expect(detectMcpTimeouts(0)).toEqual({ requestMs: 30_000, callMs: 180_000 });
    expect(detectMcpTimeouts(1)).toEqual({ requestMs: 30_000, callMs: 180_000 });
  });

  it("returns extended for 3+ connections", () => {
    expect(detectMcpTimeouts(3)).toEqual({ requestMs: 40_000, callMs: 240_000 });
    expect(detectMcpTimeouts(5)).toEqual({ requestMs: 40_000, callMs: 240_000 });
  });

  it("returns caps for 6+ connections", () => {
    expect(detectMcpTimeouts(6)).toEqual({ requestMs: 60_000, callMs: 300_000 });
    expect(detectMcpTimeouts(10)).toEqual({ requestMs: 60_000, callMs: 300_000 });
  });

  it("never goes below defaults", () => {
    for (let i = 0; i <= 20; i++) {
      const { requestMs, callMs } = detectMcpTimeouts(i);
      expect(requestMs).toBeGreaterThanOrEqual(30_000);
      expect(callMs).toBeGreaterThanOrEqual(180_000);
    }
  });
});
