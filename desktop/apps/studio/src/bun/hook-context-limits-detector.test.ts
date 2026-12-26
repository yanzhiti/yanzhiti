import { describe, expect, it } from "bun:test";
import { getHookContextLimits } from "./hook-context-limits-detector";

describe("hook-context-limits-detector", () => {
  it("0个hook→默认", () => {
    const l = getHookContextLimits(0);
    expect(l.maxContextPerHook).toBe(16 * 1024);
    expect(l.maxContextTotal).toBe(16 * 1024);
  });

  it("1个hook→单hook可用全部预算", () => {
    const l = getHookContextLimits(1);
    expect(l.maxContextPerHook).toBe(16 * 1024);
    expect(l.maxContextTotal).toBe(16 * 1024);
  });

  it("2个hook→默认8KB/16KB", () => {
    const l = getHookContextLimits(2);
    expect(l.maxContextPerHook).toBe(8 * 1024);
    expect(l.maxContextTotal).toBe(16 * 1024);
  });

  it("3个hook→默认8KB/16KB", () => {
    const l = getHookContextLimits(3);
    expect(l.maxContextPerHook).toBe(8 * 1024);
    expect(l.maxContextTotal).toBe(16 * 1024);
  });

  it("4个hook→分摊4KB/20KB", () => {
    const l = getHookContextLimits(4);
    expect(l.maxContextPerHook).toBe(4 * 1024);
    expect(l.maxContextTotal).toBe(20 * 1024);
  });

  it("10个hook→分摊4KB/20KB", () => {
    const l = getHookContextLimits(10);
    expect(l.maxContextPerHook).toBe(4 * 1024);
    expect(l.maxContextTotal).toBe(20 * 1024);
  });
});
