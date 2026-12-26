import { describe, test, expect } from "bun:test";
import { predictFallbackEligible } from "./fallback-eligible-detector";

describe("fallback-eligible-detector", () => {
  test("端口占用 → 不可回退", () => {
    const r = predictFallbackEligible("Error: address already in use (EADDRINUSE)");
    expect(r.eligible).toBe(false);
    expect(r.prob).toBeLessThan(0.5);
  });

  test("端口占用变体 → 不可回退", () => {
    const cases = [
      "Error: listen EADDRINUSE: address already in use :::8080",
      "Error: Port 8080 is already in use by another process",
      "Error: bind() to 0.0.0.0:8080 failed: Address already in use",
      "Error: 端口 8080 已被占用",
      "Error: listen tcp 0.0.0.0:8080: bind: address already in use",
    ];
    for (const e of cases) {
      expect(predictFallbackEligible(e).eligible).toBe(false);
    }
  });

  test("引擎未安装 → 不可回退", () => {
    const cases = [
      "Error: No such file or directory: 'llama-server'",
      "Error: command not found: llama-server",
      "Error: binary not found at /usr/local/bin/llama-server",
      "Error: 未安装 llama.cpp，请先安装",
      "Error: spawn llama-server ENOENT",
    ];
    for (const e of cases) {
      expect(predictFallbackEligible(e).eligible).toBe(false);
    }
  });

  test("未配置模型 → 不可回退", () => {
    const cases = [
      "Error: No model configured, please set a model first",
      "Error: no model configured for this runtime",
      "Error: No model configured for engine 'llama.cpp'",
    ];
    for (const e of cases) {
      expect(predictFallbackEligible(e).eligible).toBe(false);
    }
  });

  test("架构不支持 → 可回退", () => {
    const cases = [
      "Error: Model architecture 'Gemma2' is not supported by this build",
      "Error: unsupported model architecture: Qwen2ForCausalLM",
      "Error: Unknown model architecture: 'StarCoder2ForCausalLM'",
      "Error: This model format is not supported by the current build",
    ];
    for (const e of cases) {
      expect(predictFallbackEligible(e).eligible).toBe(true);
    }
  });

  test("超时 → 可回退", () => {
    const cases = [
      "Error: timeout while waiting for model to load (30s exceeded)",
      "Error: Timed out waiting for server to be ready",
      "Error: request timed out after 60000ms",
      "Error: Connection timed out while loading model",
    ];
    for (const e of cases) {
      expect(predictFallbackEligible(e).eligible).toBe(true);
    }
  });

  test("OOM → 可回退", () => {
    const cases = [
      "Error: out of memory: cannot allocate 8GB for model weights",
      "Error: CUDA error: out of memory",
      "Error: cannot allocate memory for KV cache",
      "Error: OOM: insufficient GPU memory (need 12GB, have 8GB)",
    ];
    for (const e of cases) {
      expect(predictFallbackEligible(e).eligible).toBe(true);
    }
  });

  test("权重损坏 → 可回退", () => {
    const cases = [
      "Error: invalid model file: magic number mismatch",
      "Error: corrupt model file: tensor data is truncated",
      "Error: tensor mismatch: expected f16, got f32",
      "Error: corrupt GGUF file: invalid header",
    ];
    for (const e of cases) {
      expect(predictFallbackEligible(e).eligible).toBe(true);
    }
  });

  test("进程崩溃 → 可回退", () => {
    const cases = [
      "Error: process exited with code 134 (SIGABRT)",
      "Error: server crashed: segmentation fault",
      "Error: process killed by signal 9 (SIGKILL)",
      "Error: exited with code 137 (OOM killer)",
    ];
    for (const e of cases) {
      expect(predictFallbackEligible(e).eligible).toBe(true);
    }
  });

  test("未知错误 → 可回退（宁可试了没用）", () => {
    const cases = [
      "Error: unknown error occurred",
      "Error: something went wrong",
      "Error: internal server error",
      "Error: 500 Internal Server Error",
    ];
    for (const e of cases) {
      expect(predictFallbackEligible(e).eligible).toBe(true);
    }
  });

  test("混合错误：环境问题优先 → 不可回退", () => {
    expect(
      predictFallbackEligible("Error: address already in use and out of memory").eligible,
    ).toBe(false);
    expect(predictFallbackEligible("Error: command not found and timeout").eligible).toBe(false);
    expect(
      predictFallbackEligible("Error: no model configured and architecture not supported").eligible,
    ).toBe(false);
    expect(
      predictFallbackEligible("Error: port 8080 in use: command not found: llama-server").eligible,
    ).toBe(false);
    expect(predictFallbackEligible("Error: not installed: no model configured").eligible).toBe(
      false,
    );
  });

  test("混合错误：模型问题组合 → 可回退", () => {
    expect(predictFallbackEligible("Error: crashed: out of memory during inference").eligible).toBe(
      true,
    );
    expect(
      predictFallbackEligible("Error: architecture not supported: corrupt model file").eligible,
    ).toBe(true);
    expect(predictFallbackEligible("Error: timeout: CUDA error out of memory").eligible).toBe(true);
    expect(
      predictFallbackEligible("Error: invalid weight tensor: exited with code 139").eligible,
    ).toBe(true);
    expect(
      predictFallbackEligible("Error: timed out and crashed: exited with code 134").eligible,
    ).toBe(true);
  });

  test("概率值在 [0, 1] 范围内", () => {
    const cases = ["address already in use", "unknown error", "out of memory", "", "a"];
    for (const e of cases) {
      const r = predictFallbackEligible(e);
      expect(r.prob).toBeGreaterThanOrEqual(0);
      expect(r.prob).toBeLessThanOrEqual(1);
    }
  });
});
