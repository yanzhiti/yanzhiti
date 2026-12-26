import { describe, expect, test } from "bun:test";
import { predictRetryParams, classifyRetryReason } from "./vllm-retry-detector";

describe("vllm-retry-detector", () => {
  test("重复 token：激进升温 step=0.30 + 高 topP", () => {
    const r = predictRetryParams("repeat", 1, 0);
    expect(r.tempStep).toBeCloseTo(0.3, 1);
    expect(r.topP).toBeGreaterThan(0.95);
  });

  test("超时错误：保守升温 step=0.10 + 低 topP", () => {
    const r = predictRetryParams("timeout", 1, 0);
    expect(r.tempStep).toBeCloseTo(0.1, 1);
    expect(r.topP).toBeLessThan(0.92);
  });

  test("连接错误：中等升温 step=0.15", () => {
    const r = predictRetryParams("connect", 2, 0);
    expect(r.tempStep).toBeCloseTo(0.15, 1);
    expect(r.topP).toBeGreaterThan(0.9);
    expect(r.topP).toBeLessThan(0.95);
  });

  test("其他错误：标准升温 step=0.20", () => {
    const r = predictRetryParams("other", 3, 0.2);
    expect(r.tempStep).toBeCloseTo(0.2, 1);
    expect(r.topP).toBeGreaterThan(0.93);
  });

  test("topP 随 attempt 递增", () => {
    const r1 = predictRetryParams("repeat", 1, 0);
    const r6 = predictRetryParams("repeat", 6, 0);
    expect(r6.topP).toBeGreaterThanOrEqual(r1.topP);
  });

  test("step 不随 attempt 变化（只取决于错误类型）", () => {
    const r1 = predictRetryParams("timeout", 1, 0);
    const r6 = predictRetryParams("timeout", 6, 0);
    expect(r1.tempStep).toBeCloseTo(r6.tempStep, 2);
  });

  test("topP 钳位在 [0.85, 0.98]", () => {
    for (const reason of ["repeat", "timeout", "connect", "other"] as const) {
      for (let a = 1; a <= 6; a++) {
        const r = predictRetryParams(reason, a, 0.2);
        expect(r.topP).toBeGreaterThanOrEqual(0.85);
        expect(r.topP).toBeLessThanOrEqual(0.98);
      }
    }
  });

  test("step 钳位在 [0.05, 0.5]", () => {
    for (const reason of ["repeat", "timeout", "connect", "other"] as const) {
      const r = predictRetryParams(reason, 3, 0.1);
      expect(r.tempStep).toBeGreaterThanOrEqual(0.05);
      expect(r.tempStep).toBeLessThanOrEqual(0.5);
    }
  });

  test("classifyRetryReason：重复 token", () => {
    expect(classifyRetryReason(false, true)).toBe("repeat");
  });

  test("classifyRetryReason：超时错误", () => {
    expect(classifyRetryReason(true, false, "Request timed out")).toBe("timeout");
    expect(classifyRetryReason(true, false, "AbortError: signal aborted")).toBe("timeout");
  });

  test("classifyRetryReason：连接错误", () => {
    expect(classifyRetryReason(true, false, "ECONNREFUSED 127.0.0.1:8080")).toBe("connect");
    expect(classifyRetryReason(true, false, "fetch failed")).toBe("connect");
  });

  test("classifyRetryReason：其他错误", () => {
    expect(classifyRetryReason(true, false, "Internal Server Error")).toBe("other");
    expect(classifyRetryReason(true, false, "")).toBe("other");
  });
});
