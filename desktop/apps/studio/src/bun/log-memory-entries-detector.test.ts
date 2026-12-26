import { describe, it, expect } from "bun:test";
import { detectMaxMemoryEntries } from "./log-memory-entries-detector";

describe("detectMaxMemoryEntries", () => {
  it("returns 2000 for small buffer", () => {
    expect(detectMaxMemoryEntries(0)).toBe(2000);
    expect(detectMaxMemoryEntries(1000)).toBe(2000);
    expect(detectMaxMemoryEntries(1999)).toBe(2000);
  });

  it("returns 3000 when length >= 2000", () => {
    expect(detectMaxMemoryEntries(2000)).toBe(3000);
    expect(detectMaxMemoryEntries(2999)).toBe(3000);
  });

  it("returns 4000 when length >= 3000", () => {
    expect(detectMaxMemoryEntries(3000)).toBe(4000);
    expect(detectMaxMemoryEntries(3999)).toBe(4000);
  });

  it("returns 5000 cap when length >= 4000", () => {
    expect(detectMaxMemoryEntries(4000)).toBe(5000);
    expect(detectMaxMemoryEntries(10000)).toBe(5000);
  });

  it("is monotonically non-decreasing", () => {
    let prev = 0;
    for (let i = 0; i <= 5000; i += 100) {
      const v = detectMaxMemoryEntries(i);
      expect(v).toBeGreaterThanOrEqual(prev);
      prev = v;
    }
  });
});
