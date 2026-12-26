import { describe, expect, it } from "bun:test";
import { getMirrorMaxParallel } from "./mirror-max-parallel-detector";

describe("mirror-max-parallel-detector", () => {
  it("0源→1", () => {
    expect(getMirrorMaxParallel(0)).toBe(1);
  });

  it("1源→1", () => {
    expect(getMirrorMaxParallel(1)).toBe(1);
  });

  it("2源→2", () => {
    expect(getMirrorMaxParallel(2)).toBe(2);
  });

  it("3源→2", () => {
    expect(getMirrorMaxParallel(3)).toBe(2);
  });

  it("4源→3", () => {
    expect(getMirrorMaxParallel(4)).toBe(3);
  });

  it("10源→3", () => {
    expect(getMirrorMaxParallel(10)).toBe(3);
  });
});
