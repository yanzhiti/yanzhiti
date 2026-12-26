import { describe, expect, it } from "bun:test";
import { detectTripleTimeout } from "./triple-timeout-detector";

describe("detectTripleTimeout", () => {
  it("单块（≤1）返回 30s", () => {
    expect(detectTripleTimeout(1)).toBe(30_000);
  });

  it("2-3 块返回 60s（默认）", () => {
    expect(detectTripleTimeout(2)).toBe(60_000);
    expect(detectTripleTimeout(3)).toBe(60_000);
  });

  it("4+ 块返回 90s", () => {
    expect(detectTripleTimeout(4)).toBe(90_000);
    expect(detectTripleTimeout(8)).toBe(90_000);
  });
});
