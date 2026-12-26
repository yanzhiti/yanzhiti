/**
 * `LlamaRuntime.isServingOnPort` 的回归测试 —— 「重复点击启动 → 多个 12GB 实例
 * 把 RAM 吃光」的守门判据。
 *
 * 场景：上一次启动的实例还在加载（或已加载完但 UI 状态丢失），用户又点一次
 * 启动。若不加这道预检，就会 spawn 第二个 llama-server：每个 mlock 实例常驻
 * 12GB 级内存，两三个进程就能把 32GB 机器压垮（用户现场的"资源被占完"）。
 *
 * 判据必须带身份校验（/props 端点）：只看 /health 会把恰好占用该端口的
 * 其它 HTTP 服务误判成"我们的推理服务"并复用（用户之后所有请求都打到别人家）。
 */
import { afterEach, describe, expect, mock, test } from "bun:test";

import { LlamaRuntime } from "./llama";

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

/** 直接驱动私有方法：注入 fetch 替身，返回判定结果。 */
async function probe(response: Response | Error): Promise<boolean> {
  globalThis.fetch = mock(async (url: string | URL) => {
    void url;
    if (response instanceof Error) throw response;
    return response;
  }) as never;
  const rt = new LlamaRuntime();
  return (rt as unknown as { isServingOnPort: (p: string) => Promise<boolean> }).isServingOnPort(
    "18080",
  );
}

describe("isServingOnPort（防重复 spawn 的端口预检）", () => {
  test("llama-server 的 /props（带 model_path）→ 复用", async () => {
    const res = new Response(JSON.stringify({ model_path: "E:/models/x.gguf" }), { status: 200 });
    expect(await probe(res)).toBe(true);
  });

  test("llama-server 只带 default_generation_settings 也认", async () => {
    const res = new Response(JSON.stringify({ default_generation_settings: { n_ctx: 4096 } }), {
      status: 200,
    });
    expect(await probe(res)).toBe(true);
  });

  test("其它 HTTP 服务占着端口（无 llama 特征字段）→ 不误判为我们的服务", async () => {
    const res = new Response(JSON.stringify({ hello: "world" }), { status: 200 });
    expect(await probe(res)).toBe(false);
  });

  test("非 2xx（代理错误页等）→ 不复用", async () => {
    expect(await probe(new Response("", { status: 502 }))).toBe(false);
  });

  test("连接被拒 / 超时（正常无服务）→ false，走正常启动流程", async () => {
    expect(await probe(new Error("connect ECONNREFUSED"))).toBe(false);
  });
});
