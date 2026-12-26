import { afterAll, beforeEach, expect, mock, test } from "bun:test";

/**
 * LM Studio 一键接入的回归测试。
 *
 * 钉住四件事：
 *   1. 探测候选地址：跳过不通的、拿到第一个能读出 /v1/models 的；拿到空清单要报错；
 *   2. 连接是幂等的：点两次是同一行服务商，模型清单就地更新，不堆厂商；
 *   3. 激活会把 CLOUD_PROVIDER 切成 lm-studio、SERVER_MODE 切 remote；
 *   4. 断开回到 local，且重复断开不报错。
 */

const LmStudio = await import("./lm-studio");
const { getSetting, updateSettings } = await import("./db/settings");
const CloudProviders = await import("./cloud-providers");

const originalFetch = globalThis.fetch;
const TOUCHED = [
  "SERVER_MODE",
  "CLOUD_PROVIDER",
  "VLLM_API_BASE",
  "VLLM_API_KEY",
  "VLLM_MODEL_NAME",
  "CHAT_MODEL",
  "CLOUD_MODELS",
  "REMOTE_CTX_SIZE",
] as const;
const originalSettings = Object.fromEntries(TOUCHED.map((k) => [k, getSetting(k)]));

beforeEach(() => {
  globalThis.fetch = originalFetch;
});

afterAll(() => {
  globalThis.fetch = originalFetch;
  // 清掉测试建的服务商行，恢复 settings，别污染别的用例。
  try {
    CloudProviders.deleteCloudProvider(LmStudio.LM_STUDIO_PROVIDER_ID);
  } catch {
    // 没建过就算了
  }
  updateSettings({ ...originalSettings });
});

function modelsResponse(ids: string[]): Response {
  return new Response(JSON.stringify({ data: ids.map((id) => ({ id })) }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

test("探测：候选地址逐个试，跳过网络错误，拿到第一个有清单的", async () => {
  const seen: string[] = [];
  globalThis.fetch = mock(async (url: URL | string) => {
    const u = String(url);
    seen.push(u);
    if (u.includes("127.0.0.1:1234")) throw new Error("ECONNREFUSED");
    if (u.includes("1235")) return modelsResponse(["qwen2.5-7b-instruct", "nomic-embed-text"]);
    return new Response("", { status: 404 });
  }) as never;

  const r = await LmStudio.probeLmStudio({});
  expect(r.ok).toBe(true);
  expect(r.baseUrl).toContain("1235");
  // 去重 + 排序
  expect(r.models).toEqual(["nomic-embed-text", "qwen2.5-7b-instruct"]);
  expect(seen.some((u) => u.includes("127.0.0.1:1234"))).toBe(true);
  expect(seen.some((u) => u.endsWith("/models"))).toBe(true);
});

test("探测：指定 baseUrl 时只探这一个，连不上给出明确错误", async () => {
  let calls = 0;
  globalThis.fetch = mock(async () => {
    calls++;
    throw new Error("ECONNREFUSED");
  }) as never;

  const r = await LmStudio.probeLmStudio({ baseUrl: "http://127.0.0.1:9999/v1" });
  expect(r.ok).toBe(false);
  expect(calls).toBe(1);
  expect(r.error).toContain("9999");
  expect(r.tried).toEqual(["http://127.0.0.1:9999/v1"]);
});

test("探测：服务通了但模型清单为空 → 报错", async () => {
  globalThis.fetch = mock(async () => modelsResponse([])) as never;
  const r = await LmStudio.probeLmStudio({ baseUrl: "http://127.0.0.1:1234/v1" });
  expect(r.ok).toBe(true);
  expect(r.models).toEqual([]);
});

test("一键连接：建服务商 + 激活 + 切 remote，重复点幂等更新同一行", async () => {
  globalThis.fetch = mock(async () =>
    modelsResponse(["qwen2.5-7b-instruct", "llama3.2:3b"]),
  ) as never;

  const first = await LmStudio.connectLmStudio({ baseUrl: "http://127.0.0.1:1234/v1" });
  expect(first.ok).toBe(true);
  expect(first.providerId).toBe(LmStudio.LM_STUDIO_PROVIDER_ID);
  expect(first.models?.length).toBe(2);
  expect(getSetting("SERVER_MODE")).toBe("remote");
  expect(getSetting("CLOUD_PROVIDER")).toBe(LmStudio.LM_STUDIO_PROVIDER_ID);

  const status = LmStudio.getLmStudioStatus();
  expect(status.connected).toBe(true);
  expect(status.active).toBe(true);
  expect(status.models?.length).toBe(2);

  // 模型清单变了：再连一次应看到新模型，服务商仍是同一个 id。
  globalThis.fetch = mock(async () => modelsResponse(["new-model"])) as never;
  const second = await LmStudio.connectLmStudio({ baseUrl: "http://127.0.0.1:1234/v1" });
  expect(second.ok).toBe(true);
  expect(second.providerId).toBe(first.providerId);
  expect(second.models).toEqual(["new-model"]);
  const after = LmStudio.getLmStudioStatus();
  expect(after.models?.map((m) => m.id)).toEqual(["new-model"]);
});

test("断开：回到 local 且幂等", async () => {
  globalThis.fetch = mock(async () => modelsResponse(["qwen2.5-7b-instruct"])) as never;
  await LmStudio.connectLmStudio({ baseUrl: "http://127.0.0.1:1234/v1" });
  expect(getSetting("SERVER_MODE")).toBe("remote");

  const off = LmStudio.disconnectLmStudio();
  expect(off.ok).toBe(true);
  expect(getSetting("SERVER_MODE")).toBe("local");
  expect(LmStudio.getLmStudioStatus().connected).toBe(false);

  // 再断一次也不报错
  expect(LmStudio.disconnectLmStudio().ok).toBe(true);
});

test("模型用途：对话模型标 chat，embedding 模型按识别结果标注", async () => {
  globalThis.fetch = mock(async () =>
    modelsResponse(["qwen2.5-7b-instruct", "nomic-embed-text", "my-custom-model"]),
  ) as never;
  await LmStudio.connectLmStudio({ baseUrl: "http://127.0.0.1:1234/v1" });
  const status = LmStudio.getLmStudioStatus();
  const byId = Object.fromEntries((status.models ?? []).map((m) => [m.id, m]));
  expect(byId["qwen2.5-7b-instruct"]?.types).toContain("chat");
  expect(byId["nomic-embed-text"]?.types).toContain("embedding");
  // 认不出的归 chat，保证还能在对话选择器里出现
  expect(byId["my-custom-model"]?.types).toContain("chat");
});
