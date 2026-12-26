import { describe, it, expect } from "bun:test";
import { detectDefaultParts } from "./download-default-parts-detector";

const MB = 1024 ** 2;
const GB = 1024 ** 3;

describe("detectDefaultParts", () => {
  it("returns 4 for small files", () => {
    expect(detectDefaultParts(0)).toBe(4);
    expect(detectDefaultParts(10 * MB)).toBe(4);
    expect(detectDefaultParts(49 * MB)).toBe(4);
  });

  it("returns 5 for files >= 50MB", () => {
    expect(detectDefaultParts(50 * MB)).toBe(5);
    expect(detectDefaultParts(100 * MB)).toBe(5);
    expect(detectDefaultParts(199 * MB)).toBe(5);
  });

  it("returns 6 for files >= 200MB", () => {
    expect(detectDefaultParts(200 * MB)).toBe(6);
    expect(detectDefaultParts(500 * MB)).toBe(6);
    expect(detectDefaultParts(GB - 1)).toBe(6);
  });

  it("returns 8 cap for files >= 1GB", () => {
    expect(detectDefaultParts(GB)).toBe(8);
    expect(detectDefaultParts(5 * GB)).toBe(8);
    expect(detectDefaultParts(10 * GB)).toBe(8);
  });

  it("is monotonically non-decreasing", () => {
    const sizes = [0, 1, 10 * MB, 50 * MB, 100 * MB, 200 * MB, 500 * MB, GB, 5 * GB];
    let prev = 0;
    for (const s of sizes) {
      const v = detectDefaultParts(s);
      expect(v).toBeGreaterThanOrEqual(prev);
      prev = v;
    }
  });
});
