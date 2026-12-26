import { describe, it, expect } from "bun:test";
import { detectFileAttempts } from "./download-file-attempts-detector";

const MB = 1024 ** 2;
const GB = 1024 ** 3;

describe("detectFileAttempts", () => {
  it("returns 2 for unknown or small files", () => {
    expect(detectFileAttempts(0)).toBe(2);
    expect(detectFileAttempts(null)).toBe(2);
    expect(detectFileAttempts(undefined)).toBe(2);
    expect(detectFileAttempts(50 * MB)).toBe(2);
    expect(detectFileAttempts(99 * MB)).toBe(2);
  });

  it("returns 3 for files >= 100MB", () => {
    expect(detectFileAttempts(100 * MB)).toBe(3);
    expect(detectFileAttempts(500 * MB)).toBe(3);
    expect(detectFileAttempts(GB - 1)).toBe(3);
  });

  it("returns 4 for files >= 1GB", () => {
    expect(detectFileAttempts(GB)).toBe(4);
    expect(detectFileAttempts(2 * GB)).toBe(4);
    expect(detectFileAttempts(5 * GB - 1)).toBe(4);
  });

  it("returns 5 cap for files >= 5GB", () => {
    expect(detectFileAttempts(5 * GB)).toBe(5);
    expect(detectFileAttempts(10 * GB)).toBe(5);
    expect(detectFileAttempts(50 * GB)).toBe(5);
  });

  it("is monotonically non-decreasing with size", () => {
    const sizes = [0, 1, 50 * MB, 100 * MB, 500 * MB, GB, 2 * GB, 5 * GB, 10 * GB];
    let prev = 0;
    for (const s of sizes) {
      const v = detectFileAttempts(s);
      expect(v).toBeGreaterThanOrEqual(prev);
      prev = v;
    }
  });
});
