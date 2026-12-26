import { describe, expect, it } from "bun:test";
import { DEFAULT_HOOK_MAX_OUTPUT_BYTES, getHookMaxOutputBytes } from "./hook-output-bytes-detector";

describe("hook-output-bytes-detector", () => {
  it("默认场景返回基线值", () => {
    expect(getHookMaxOutputBytes(5000)).toBe(DEFAULT_HOOK_MAX_OUTPUT_BYTES);
  });

  it("超时长的hook加大上限", () => {
    expect(getHookMaxOutputBytes(40000)).toBeGreaterThanOrEqual(2 * 1024 * 1024);
    expect(getHookMaxOutputBytes(70000)).toBeGreaterThanOrEqual(4 * 1024 * 1024);
  });

  it("超时短的hook缩小上限", () => {
    expect(getHookMaxOutputBytes(1000)).toBeLessThanOrEqual(512 * 1024);
  });

  it("钳位到 [256KB, 8MB]", () => {
    expect(getHookMaxOutputBytes(0)).toBeGreaterThanOrEqual(256 * 1024);
    expect(getHookMaxOutputBytes(0)).toBeLessThanOrEqual(8 * 1024 * 1024);
    expect(getHookMaxOutputBytes(1000000)).toBeLessThanOrEqual(8 * 1024 * 1024);
  });
});
