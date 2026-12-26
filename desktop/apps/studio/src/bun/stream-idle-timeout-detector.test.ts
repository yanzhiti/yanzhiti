import { describe, expect, it } from "bun:test";
import {
  detectPrefillIdleTimeoutMs,
  detectStreamIdleTimeoutMs,
} from "./stream-idle-timeout-detector";

const MIN = 60_000;

describe("detectStreamIdleTimeoutMs", () => {
  it("云端标准窗口 = 5 分钟（默认）", () => {
    expect(detectStreamIdleTimeoutMs({ isLocal: false, contextWindow: 8192 })).toBe(5 * MIN);
  });

  it("本地标准窗口 = 7 分钟", () => {
    expect(detectStreamIdleTimeoutMs({ isLocal: true, contextWindow: 8192 })).toBe(7 * MIN);
  });

  it("本地大窗口(>32K) = 8 分钟", () => {
    expect(detectStreamIdleTimeoutMs({ isLocal: true, contextWindow: 32769 })).toBe(8 * MIN);
  });

  it("本地超大窗口(>64K) = 9 分钟", () => {
    expect(detectStreamIdleTimeoutMs({ isLocal: true, contextWindow: 65537 })).toBe(9 * MIN);
  });

  it("云端大窗口(>64K) = 7 分钟", () => {
    expect(detectStreamIdleTimeoutMs({ isLocal: false, contextWindow: 128000 })).toBe(7 * MIN);
  });

  it("不低于下限 2 分钟", () => {
    expect(detectStreamIdleTimeoutMs({ isLocal: false, contextWindow: 0 })).toBeGreaterThanOrEqual(
      2 * MIN,
    );
  });

  it("不超过上限 10 分钟", () => {
    expect(detectStreamIdleTimeoutMs({ isLocal: true, contextWindow: 200000 })).toBeLessThanOrEqual(
      10 * MIN,
    );
  });

  it("本地比云端更宽容", () => {
    const cloud = detectStreamIdleTimeoutMs({ isLocal: false, contextWindow: 8192 });
    const local = detectStreamIdleTimeoutMs({ isLocal: true, contextWindow: 8192 });
    expect(local).toBeGreaterThan(cloud);
  });
});

describe("detectPrefillIdleTimeoutMs", () => {
  it("本地 90K 上下文：首字前给 30 分钟，不再用 9 分钟的生成空闲阈值误杀", () => {
    expect(detectStreamIdleTimeoutMs({ isLocal: true, contextWindow: 90112 })).toBe(9 * MIN);
    expect(detectPrefillIdleTimeoutMs({ isLocal: true, contextWindow: 90112 })).toBe(30 * MIN);
  });

  it("本地小窗口同样宽容（预填充慢与窗口大小无绝对关系）", () => {
    expect(detectPrefillIdleTimeoutMs({ isLocal: true, contextWindow: 8192 })).toBe(30 * MIN);
  });

  it("云端保持原来的空闲阈值，不因预填充放宽", () => {
    expect(detectPrefillIdleTimeoutMs({ isLocal: false, contextWindow: 90112 })).toBe(
      detectStreamIdleTimeoutMs({ isLocal: false, contextWindow: 90112 }),
    );
  });
});
