import { describe, expect, it } from "bun:test";
import {
  UNLIMITED_INFERENCE_TIMEOUT_MS,
  resolveInferenceTimeoutMs,
} from "./inference-timeout-policy";

describe("本地推理免超时策略", () => {
  it("关闭时原样保留 detector 算出的超时（云端行为不变）", () => {
    expect(resolveInferenceTimeoutMs(90_000, false)).toBe(90_000);
    expect(resolveInferenceTimeoutMs(300_000, false)).toBe(300_000);
  });

  it("开启时返回 6 小时哨兵值", () => {
    expect(resolveInferenceTimeoutMs(90_000, true)).toBe(UNLIMITED_INFERENCE_TIMEOUT_MS);
  });

  it("哨兵值对 setTimeout / AbortSignal.timeout 安全（< 2^31-1）", () => {
    expect(UNLIMITED_INFERENCE_TIMEOUT_MS).toBeLessThan(2 ** 31 - 1);
    expect(UNLIMITED_INFERENCE_TIMEOUT_MS).toBeGreaterThan(0);
  });
});
