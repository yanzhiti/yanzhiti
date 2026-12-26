import { describe, expect, it } from "bun:test";
import {
  DEFAULT_MAX_ATTEMPTS,
  DEFAULT_RETRY_BASE_MS,
  DEFAULT_RETRY_MAX_MS,
  getKbIngestRetryParams,
} from "./kb-ingest-retry-params-detector";

describe("kb-ingest-retry-params-detector", () => {
  it("默认值与原常量一致（向后兼容）", () => {
    expect(DEFAULT_MAX_ATTEMPTS).toBe(3);
    expect(DEFAULT_RETRY_BASE_MS).toBe(2_000);
    expect(DEFAULT_RETRY_MAX_MS).toBe(60_000);
  });

  it("无作业 → 默认参数", () => {
    const p = getKbIngestRetryParams(0, 0);
    expect(p.maxAttempts).toBe(DEFAULT_MAX_ATTEMPTS);
    expect(p.retryBaseMs).toBe(DEFAULT_RETRY_BASE_MS);
    expect(p.retryMaxMs).toBe(DEFAULT_RETRY_MAX_MS);
  });

  it("中等失败率 → 默认参数", () => {
    const p = getKbIngestRetryParams(20, 4);
    expect(p.maxAttempts).toBe(DEFAULT_MAX_ATTEMPTS);
  });

  it("失败率高（>30%）→ 多给机会 + 更长退避", () => {
    const p = getKbIngestRetryParams(20, 10);
    expect(p.maxAttempts).toBe(5);
    expect(p.retryBaseMs).toBe(3_000);
  });

  it("失败率低（<5%）且作业多（>10）→ 快速放弃", () => {
    const p = getKbIngestRetryParams(20, 0);
    expect(p.maxAttempts).toBe(2);
  });

  it("失败率低但作业少 → 不降低重试次数", () => {
    const p = getKbIngestRetryParams(5, 0);
    expect(p.maxAttempts).toBe(DEFAULT_MAX_ATTEMPTS);
  });

  it("所有参数在钳位区间内", () => {
    const cases: [number, number][] = [
      [0, 0],
      [1, 0],
      [10, 5],
      [50, 40],
      [100, 90],
    ];
    for (const [t, f] of cases) {
      const r = getKbIngestRetryParams(t, f);
      expect(r.maxAttempts).toBeGreaterThanOrEqual(1);
      expect(r.maxAttempts).toBeLessThanOrEqual(6);
      expect(r.retryBaseMs).toBeGreaterThanOrEqual(500);
      expect(r.retryBaseMs).toBeLessThanOrEqual(10_000);
      expect(r.retryMaxMs).toBeGreaterThanOrEqual(10_000);
      expect(r.retryMaxMs).toBeLessThanOrEqual(300_000);
      expect(Number.isInteger(r.maxAttempts)).toBe(true);
    }
  });
});
