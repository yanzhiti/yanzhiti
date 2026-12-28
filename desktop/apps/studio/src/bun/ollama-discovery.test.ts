import { afterAll, beforeEach, expect, mock, test } from "bun:test";

import {
  OLLAMA_API_BASE,
  OLLAMA_PROVIDER_ID,
  discoverOllamaProvider,
  getCloudProviderInfo,
  deleteCloudProvider,
} from "./cloud-providers";
import { getSetting, updateSettings } from "./db/settings";

/**
 * Issue #11：本机 Ollama 端点自动发现。
 * 在线时创建/激活 OpenAI 兼容 provider 并打通统一网关槽位；
 * 离线时安静返回，不抛异常、不写配置。
 */
const originalFetch = globalThis.fetch;
const TOUCHED = [
  "SERVER_MODE",
  "CLOUD_PROVIDER",
  "VLLM_API_BASE",
  "VLLM_API_KEY",
  "CLOUD_MODELS",
  "VLLM_MODEL_NAME",
  "CHAT_MODEL",
] as const;
const SAVED = Object.fromEntries(TOUCHED.map((k) => [k, getSetting(k)]));

beforeEach(() => {
  globalThis.fetch = originalFetch;
  deleteCloudProvider(OLLAMA_PROVIDER_ID);
});

afterAll(() => {
  globalThis.fetch = originalFetch;
  deleteCloudProvider(OLLAMA_PROVIDER_ID);
  updateSettings({ ...SAVED });
});

test("发现在线 Ollama：创建/激活 provider 并写入统一网关槽位", async () => {
  globalThis.fetch = mock(async (url: URL | string) => {
    expect(String(url)).toBe(`${OLLAMA_API_BASE}/models`);
    return new Response(
      JSON.stringify({ data: [{ id: "llama3.2" }, { id: "qwen2.5:7b" }] }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  }) as never;

  const res = await discoverOllamaProvider();
  expect(res.found).toBe(true);
  expect(res.activated).toBe(true);
  expect(res.providerId).toBe(OLLAMA_PROVIDER_ID);
  expect(res.baseUrl).toBe(OLLAMA_API_BASE);
  expect(res.models).toEqual(["llama3.2", "qwen2.5:7b"]);

  const info = getCloudProviderInfo(OLLAMA_PROVIDER_ID);
  expect(info).not.toBeNull();
  expect(info!.enabled).toBe(true);
  expect(info!.baseUrl).toBe(OLLAMA_API_BASE);
  expect(info!.models.map((m) => m.id).sort()).toEqual(["llama3.2", "qwen2.5:7b"]);
  // 统一网关读的旧 settings 槽位已经同步
  expect(getSetting("CLOUD_PROVIDER")).toBe(OLLAMA_PROVIDER_ID);
  expect(getSetting("SERVER_MODE")).toBe("remote");
  expect(getSetting("VLLM_API_BASE")).toBe(OLLAMA_API_BASE);
});

test("重复发现在线 Ollama：复用同一个 provider，不产生重复行", async () => {
  globalThis.fetch = mock(async () =>
    new Response(JSON.stringify({ data: [{ id: "llama3.2" }] }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }),
  ) as never;

  const first = await discoverOllamaProvider();
  const second = await discoverOllamaProvider();
  expect(first.found).toBe(true);
  expect(second.found).toBe(true);
  expect(getCloudProviderInfo(OLLAMA_PROVIDER_ID)!.enabled).toBe(true);
});

test("Ollama 离线：安静返回 found=false，不抛异常、不创建 provider", async () => {
  globalThis.fetch = mock(async () => {
    throw new Error("ECONNREFUSED");
  }) as never;

  const res = await discoverOllamaProvider();
  expect(res.found).toBe(false);
  expect(res.activated).toBe(false);
  expect(res.models).toEqual([]);
  expect(res.error).toContain("ECONNREFUSED");
  expect(getCloudProviderInfo(OLLAMA_PROVIDER_ID)).toBeNull();
});

test("拒绝非本机地址探测（防内网扫描）", async () => {
  const fetchSpy = mock(async () => new Response("{}", { status: 200 }));
  globalThis.fetch = fetchSpy as never;

  const res = await discoverOllamaProvider({ host: "example.com", port: 11434 });
  expect(res.found).toBe(false);
  expect(res.error).toContain("只允许本机或局域网地址");
  expect(fetchSpy).not.toHaveBeenCalled();
});
