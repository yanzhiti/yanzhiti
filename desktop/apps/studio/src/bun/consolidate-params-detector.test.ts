import { describe, it, expect } from "bun:test";
import { detectConsolidateParams } from "./consolidate-params-detector";

describe("detectConsolidateParams", () => {
  it("returns defaults for small memory count", () => {
    expect(detectConsolidateParams(0)).toEqual({ scanLimit: 2000, candidateLimit: 200 });
    expect(detectConsolidateParams(1000)).toEqual({ scanLimit: 2000, candidateLimit: 200 });
    expect(detectConsolidateParams(1999)).toEqual({ scanLimit: 2000, candidateLimit: 200 });
  });

  it("returns extended for 2000+ memories", () => {
    expect(detectConsolidateParams(2000)).toEqual({ scanLimit: 4000, candidateLimit: 300 });
    expect(detectConsolidateParams(3999)).toEqual({ scanLimit: 4000, candidateLimit: 300 });
  });

  it("returns further extended for 4000+ memories", () => {
    expect(detectConsolidateParams(4000)).toEqual({ scanLimit: 8000, candidateLimit: 300 });
    expect(detectConsolidateParams(4999)).toEqual({ scanLimit: 8000, candidateLimit: 300 });
  });

  it("returns caps for 8000+ memories", () => {
    expect(detectConsolidateParams(8000)).toEqual({ scanLimit: 10000, candidateLimit: 500 });
    expect(detectConsolidateParams(20000)).toEqual({ scanLimit: 10000, candidateLimit: 500 });
  });

  it("candidateLimit bumps at 5000", () => {
    expect(detectConsolidateParams(5000).candidateLimit).toBe(400);
    expect(detectConsolidateParams(7999).candidateLimit).toBe(400);
  });

  it("never goes below defaults", () => {
    for (let i = 0; i <= 20000; i += 1000) {
      const { scanLimit, candidateLimit } = detectConsolidateParams(i);
      expect(scanLimit).toBeGreaterThanOrEqual(2000);
      expect(candidateLimit).toBeGreaterThanOrEqual(200);
    }
  });
});
