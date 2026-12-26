import { expect, test } from "bun:test";

import { isFallbackEligible } from "./server-manager";

// ---------------------------------------------------------------------------
// 模型回退路由：错误分类 —— 只有"换个模型能解决"的错误才回退
// ---------------------------------------------------------------------------

test("isFallbackEligible：架构不支持 → 可回退", () => {
  expect(isFallbackEligible("unknown model architecture: 'spark2_5'")).toBe(true);
  expect(isFallbackEligible("Model type qwen3_5_moe not supported")).toBe(true);
  expect(isFallbackEligible("unsupported model format")).toBe(true);
});

test("isFallbackEligible：超时 → 可回退", () => {
  expect(isFallbackEligible("Timed out waiting for the server to start")).toBe(true);
  expect(isFallbackEligible("timeout: health check failed after 180s")).toBe(true);
});

test("isFallbackEligible：OOM / 显存不足 → 可回退", () => {
  expect(isFallbackEligible("CUDA error: out of memory")).toBe(true);
  expect(isFallbackEligible("cannot allocate memory for tensor")).toBe(true);
  expect(isFallbackEligible("OOM killer terminated process")).toBe(true);
});

test("isFallbackEligible：权重损坏 → 可回退", () => {
  expect(isFallbackEligible("invalid weight tensor shape")).toBe(true);
  expect(isFallbackEligible("corrupt safetensors header")).toBe(true);
  expect(isFallbackEligible("unexpected EOF reading model file")).toBe(true);
});

test("isFallbackEligible：进程崩溃 → 可回退", () => {
  expect(isFallbackEligible("Process exited with code 1")).toBe(true);
  expect(isFallbackEligible("child process crashed")).toBe(true);
  expect(isFallbackEligible("killed by signal 9")).toBe(true);
});

test("isFallbackEligible：端口占用 → 不可回退（换模型也会一样挂）", () => {
  expect(isFallbackEligible("address already in use :8080")).toBe(false);
  expect(isFallbackEligible("port 18010 is already in use")).toBe(false);
});

test("isFallbackEligible：引擎未装 → 不可回退", () => {
  expect(isFallbackEligible("vllm: command not found")).toBe(false);
  expect(isFallbackEligible("No such file or directory: llama-server")).toBe(false);
  expect(isFallbackEligible("binary not installed")).toBe(false);
});

test("isFallbackEligible：未配置模型 → 不可回退", () => {
  expect(isFallbackEligible("No model configured")).toBe(false);
});

test("isFallbackEligible：未知错误 → 默认可回退（宁可试了没用）", () => {
  expect(isFallbackEligible("something went wrong")).toBe(true);
  expect(isFallbackEligible("")).toBe(true);
});
