import { describe, expect, it } from "bun:test";
import { detectMemoryGraphExtractTimeout } from "./memory-graph-extract-timeout-detector";

describe("detectMemoryGraphExtractTimeout", () => {
  it("短记忆（<500）返回 20s", () => {
    expect(detectMemoryGraphExtractTimeout(100)).toBe(20_000);
    expect(detectMemoryGraphExtractTimeout(499)).toBe(20_000);
  });

  it("中等记忆（500-1999）返回 30s", () => {
    expect(detectMemoryGraphExtractTimeout(500)).toBe(30_000);
    expect(detectMemoryGraphExtractTimeout(1000)).toBe(30_000);
    expect(detectMemoryGraphExtractTimeout(1999)).toBe(30_000);
  });

  it("长记忆（2000-4999）返回 45s", () => {
    expect(detectMemoryGraphExtractTimeout(2000)).toBe(45_000);
    expect(detectMemoryGraphExtractTimeout(3000)).toBe(45_000);
    expect(detectMemoryGraphExtractTimeout(4999)).toBe(45_000);
  });

  it("很长记忆（≥5000）返回 60s", () => {
    expect(detectMemoryGraphExtractTimeout(5000)).toBe(60_000);
    expect(detectMemoryGraphExtractTimeout(10000)).toBe(60_000);
  });
});
