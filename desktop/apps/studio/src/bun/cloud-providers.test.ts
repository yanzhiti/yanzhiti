import { afterAll, expect, mock, test } from "bun:test";

import {
  providersForType,
  providerModelsOfType,
  modelTypeOf,
  modelTypesOf,
  parseCloudModels,
  type CloudProviderInfo,
} from "../shared/cloud-providers";

// ---------------------------------------------------------------------------
// 云服务商：这次改动把「每页各存一份地址 + 密钥」换成「页面只选厂商 + 模型」，
// 并让厂商可以被**启动**（启用时校验密钥，可同时启动多个）。下面钉住三条：
//   1. 启动要过密钥校验：401/403 不启用，成功则把探到的模型并进清单；
//   2. 旧配置（各页自带的地址 + 密钥）搬家成厂商行并自动选中；
//   3. 每个模型带用途，功能页按用途挑厂商与模型。
// ---------------------------------------------------------------------------
const CloudProviders = await import("./cloud-providers");
const { getSetting, updateSettings } = await import("./db/settings");

const originalFetch = globalThis.fetch;
const TOUCHED = [
  "IMG_PROVIDER_ID",
  "IMG_API_BASE",
  "IMG_API_KEY",
  "IMG_MODEL",
  "TTS_PROVIDER_ID",
  "TTS_PROVIDER_BASE",
  "TTS_PROVIDER_API_KEY",
  "TTS_PROVIDER_MODEL",
  "ASR_PROVIDER_ID",
  "ASR_PROVIDER_BASE",
  "ASR_PROVIDER_API_KEY",
  "ASR_PROVIDER_MODEL",
  "OCR_PROVIDER_ID",
  "OCR_PROVIDER_BASE",
  "OCR_PROVIDER_API_KEY",
  "OCR_PROVIDER_MODEL",
  "VIDEO_BACKEND",
  "VIDEO_PROVIDER_ID",
  "VIDEO_MODEL",
  "VIDEO_SEEDANCE_BASE",
  "VIDEO_SEEDANCE_API_KEY",
  "VIDEO_SEEDANCE_MODEL",
  "VIDEO_MINIMAX_BASE",
  "VIDEO_MINIMAX_API_KEY",
  "VIDEO_MINIMAX_MODEL",
  "CLOUD_APP_PROVIDERS_MIGRATED",
  "SERVER_MODE",
  "VLLM_MODEL_NAME",
  "CHAT_MODEL",
] as const;
const originalSettings = Object.fromEntries(TOUCHED.map((k) => [k, getSetting(k)]));

/** 收集测试里建出来的厂商行，跑完删掉（真实临时库，别留给别的用例）。 */
const created: string[] = [];
function makeProvider(input: { name: string; baseUrl: string; apiKey?: string }) {
  const res = CloudProviders.createCloudProvider({ name: input.name, baseUrl: input.baseUrl });
  const id = res.id!;
  created.push(id);
  if (input.apiKey !== undefined) CloudProviders.updateCloudProvider(id, { apiKey: input.apiKey });
  return id;
}

afterAll(() => {
  globalThis.fetch = originalFetch;
  for (const id of created) CloudProviders.deleteCloudProvider(id);
  updateSettings({ ...originalSettings });
});

test("启动厂商：密钥校验通过才启用，并把探到的模型并进清单", async () => {
  const id = makeProvider({
    name: "启动测试",
    baseUrl: "https://live.example/v1",
    apiKey: "sk-live",
  });
  globalThis.fetch = mock(async (url: URL | string) => {
    expect(String(url)).toContain("live.example/v1/models");
    return new Response(JSON.stringify({ data: [{ id: "flux-dev" }, { id: "qwen-max" }] }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as never;

  const res = await CloudProviders.setCloudProviderEnabled(id, true);
  expect(res.ok).toBe(true);
  const info = CloudProviders.getCloudProviderInfo(id)!;
  expect(info.enabled).toBe(true);
  expect(info.models.map((m) => m.id).sort()).toEqual(["flux-dev", "qwen-max"]);
  // 探到的模型没有写死分类：读取时按名字识别（flux-dev → 生图）。
  expect(info.models.find((m) => m.id === "flux-dev")?.type).toBeUndefined();
});

test("启动厂商：密钥无效（401）不启用，并把原因交回界面", async () => {
  const id = makeProvider({
    name: "密钥错误",
    baseUrl: "https://bad.example/v1",
    apiKey: "sk-bad",
  });
  globalThis.fetch = mock(async () => new Response("unauthorized", { status: 401 })) as never;

  const res = await CloudProviders.setCloudProviderEnabled(id, true);
  expect(res.ok).toBe(false);
  expect(res.error).toContain("密钥无效");
  expect(CloudProviders.getCloudProviderInfo(id)!.enabled).toBe(false);
});

test("启动厂商：地址自带版本段时不会探到不存在的 /v1/models", async () => {
  // 启用是功能页选到该厂商的前提，探错地址 = 这家永远用不了。Gemini 的 OpenAI
  // 兼容地址是 /v1beta/openai，只按「补 /v1/models」拼会得到一个 404 的路径。
  const gemini = makeProvider({
    name: "Gemini",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai",
    apiKey: "sk-gem",
  });
  const seen: string[] = [];
  globalThis.fetch = mock(async (url: URL | string) => {
    seen.push(String(url));
    return new Response(JSON.stringify({ data: [{ id: "gemini-2.5-pro" }] }), { status: 200 });
  }) as never;

  const res = await CloudProviders.setCloudProviderEnabled(gemini, true);
  expect(res.ok).toBe(true);
  expect(seen).toEqual(["https://generativelanguage.googleapis.com/v1beta/openai/models"]);

  // 不带版本段的地址（MiniMax 那种只填域名的）仍要能探到：先试 /models，404 再补 /v1。
  const bare = makeProvider({
    name: "裸域名",
    baseUrl: "https://api.bare.example",
    apiKey: "sk-bare",
  });
  const tried: string[] = [];
  globalThis.fetch = mock(async (url: URL | string) => {
    tried.push(String(url));
    if (tried.length === 1) return new Response("not found", { status: 404 });
    return new Response(JSON.stringify({ data: [{ id: "abab6.5s" }] }), { status: 200 });
  }) as never;

  const res2 = await CloudProviders.setCloudProviderEnabled(bare, true);
  expect(res2.ok).toBe(true);
  expect(tried).toEqual(["https://api.bare.example/models", "https://api.bare.example/v1/models"]);
});

test("启动厂商：没有 /models 清单接口时改用 chat 探针校验密钥（火山方舟 Plan 这类产品线）", async () => {
  // 火山方舟 Plan（…/api/plan/v3）只暴露 chat/completions，没有 /models：以前启用
  // 会被 404 一刀切挡死，密钥再对也永远无法启用（用户报障「新增自定义模型还是失败」）。
  const id = makeProvider({
    name: "方舟Plan",
    baseUrl: "https://ark.example/api/plan/v3",
    apiKey: "ark-key",
  });
  const seen: string[] = [];
  globalThis.fetch = mock(async (url: URL | string) => {
    seen.push(String(url));
    // 两个端点都 404：/models 是「没有清单接口」，chat 是「占位模型不支持」——
    // 都不是 401/403，说明鉴权已通过。
    return new Response(JSON.stringify({ error: { code: "UnsupportedModel" } }), { status: 404 });
  }) as never;

  const res = await CloudProviders.setCloudProviderEnabled(id, true);
  expect(res.ok).toBe(true);
  // 探针顺序：先 /models（404 = 没有清单接口），再 chat/completions（非 401 = 密钥有效）。
  expect(seen).toEqual([
    "https://ark.example/api/plan/v3/models",
    "https://ark.example/api/plan/v3/chat/completions",
  ]);
});

test("启动厂商：/models 返回 401 但 chat 通过也算密钥有效（方舟 Plan 鉴权网关对所有路径统一 401）", async () => {
  // 真实方舟 Plan（…/api/plan/v3）在鉴权网关层对**任何**路径都回 401，包括
  // 不存在的路径；/models 的 401 不能证明密钥错，只有 chat/completions 才验真实
  // 鉴权。以前这里一刀切判「密钥无效」，有效 Key 永远启不了这家服务商。
  const id = makeProvider({
    name: "方舟Plan-401",
    baseUrl: "https://ark.example/api/plan/v3",
    apiKey: "ark-valid-key",
  });
  const seen: string[] = [];
  globalThis.fetch = mock(async (url: URL | string) => {
    seen.push(String(url));
    if (String(url).endsWith("/models")) {
      return new Response(JSON.stringify({ error: { code: "AuthenticationError" } }), {
        status: 401,
      });
    }
    // chat/completions：占位模型返回 400（不支持），说明鉴权已通过。
    return new Response(JSON.stringify({ error: { code: "UnsupportedModel" } }), { status: 400 });
  }) as never;

  const res = await CloudProviders.setCloudProviderEnabled(id, true);
  expect(res.ok).toBe(true);
  expect(CloudProviders.getCloudProviderInfo(id)!.enabled).toBe(true);
  expect(seen).toEqual([
    "https://ark.example/api/plan/v3/models",
    "https://ark.example/api/plan/v3/chat/completions",
  ]);
});

test("启动厂商：方舟 Plan 真无效 Key —— /models 和 chat 全路径 401，拒绝启用（兜底不放过坏 Key）", async () => {
  // 与上一条配对：同样是「所有路径都回 401」的方舟式网关，但这次 Key 真的无效 ——
  // chat/completions 也回 401。证明 missingListEndpoint 兜底没有放宽鉴权：
  // 好 Key 在 chat 拿到 200/400 放行，坏 Key 在 chat 仍 401 被拒。若后续 AI 把
  // chat 探针的 401 判定删掉（比如误以为「401 都不能算数」），这条测试会失败。
  const id = makeProvider({
    name: "方舟Plan-真坏Key",
    baseUrl: "https://ark.example/api/plan/v3",
    apiKey: "ark-really-bad",
  });
  globalThis.fetch = mock(async () => {
    return new Response(
      JSON.stringify({ error: { code: "AuthenticationError", message: "invalid key" } }),
      { status: 401 },
    );
  }) as never;

  const res = await CloudProviders.setCloudProviderEnabled(id, true);
  expect(res.ok).toBe(false);
  expect(res.error).toContain("密钥无效");
  expect(CloudProviders.getCloudProviderInfo(id)!.enabled).toBe(false);
});

test("启动厂商：没有 /models 且 chat 探针 401 —— 密钥确实无效，拒绝启用", async () => {
  const id = makeProvider({
    name: "Plan坏Key",
    baseUrl: "https://ark.example/api/plan/v3",
    apiKey: "ark-bad",
  });
  globalThis.fetch = mock(async (url: URL | string) => {
    if (String(url).endsWith("/models")) return new Response("not found", { status: 404 });
    return new Response("unauthorized", { status: 401 });
  }) as never;

  const res = await CloudProviders.setCloudProviderEnabled(id, true);
  expect(res.ok).toBe(false);
  expect(res.error).toContain("密钥无效");
});

test("获取模型列表：所有候选都是 404 时报告「没有清单接口」而不是干巴巴的 HTTP 404", async () => {
  globalThis.fetch = mock(async () => new Response("not found", { status: 404 })) as never;
  const r = await CloudProviders.fetchRemoteModels({
    baseUrl: "https://ark.example/api/plan/v3",
    apiKey: "k",
  });
  expect(r.ok).toBe(false);
  expect(r.missingListEndpoint).toBe(true);
  expect(r.error).toContain("手动");
});

test("裸域名 + 站点根路径是前端首页：自动退回 /v1/models 拿到清单（New API 这类聚合站）", async () => {
  // 上游是 New API / one-api 时，用户常常只填到域名一级（官方文档给的就是这个）。
  // 站点根路径返回的是 SPA 首页：200 + text/html —— 只补 /models 的实现会在这里
  // 抛 SyntaxError: Failed to parse JSON，设置页于是显示「获取失败」。
  const id = makeProvider({ name: "聚合站", baseUrl: "https://agg.example", apiKey: "sk-agg" });
  const seen: string[] = [];
  globalThis.fetch = mock(async (url: URL | string) => {
    seen.push(String(url));
    if (String(url).endsWith("/v1/models")) {
      return new Response(JSON.stringify({ object: "list", data: [{ id: "gpt-image-1" }] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    return new Response("<!doctype html><html><body>前端首页</body></html>", {
      status: 200,
      headers: { "Content-Type": "text/html; charset=utf-8" },
    });
  }) as never;

  const res = await CloudProviders.setCloudProviderEnabled(id, true);
  expect(res.ok).toBe(true);
  expect(seen).toEqual(["https://agg.example/models", "https://agg.example/v1/models"]);
  expect(CloudProviders.getCloudProviderInfo(id)!.models.map((m) => m.id)).toEqual(["gpt-image-1"]);
});

test("候选地址都不是模型清单：说清「返回的是网页、地址要填到 /v1」，而不是 SyntaxError", async () => {
  globalThis.fetch = mock(
    async () =>
      new Response("<!doctype html><html></html>", {
        status: 200,
        headers: { "Content-Type": "text/html" },
      }),
  ) as never;

  const r = await CloudProviders.fetchRemoteModels({
    baseUrl: "https://site.example",
    apiKey: "sk-x",
  });
  expect(r.ok).toBe(false);
  expect(r.error).toContain("网页");
  expect(r.error).toContain("/v1");
  expect(r.error).not.toContain("SyntaxError");
});

test("上游用 JSON 报文报错（New API 管理接口形状）：把上游原话交回界面", async () => {
  globalThis.fetch = mock(
    async () =>
      new Response(
        JSON.stringify({ message: "Unauthorized, invalid access token", success: false }),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        },
      ),
  ) as never;

  const r = await CloudProviders.fetchRemoteModels({
    baseUrl: "https://agg.example/v1",
    apiKey: "sk-x",
  });
  expect(r.ok).toBe(false);
  expect(r.error).toContain("Unauthorized, invalid access token");
});

test("清单形状：{data} / {models} / 根数组都认", async () => {
  for (const body of [{ data: [{ id: "a" }] }, { models: [{ id: "b" }] }, [{ id: "c" }]]) {
    globalThis.fetch = mock(
      async () => new Response(JSON.stringify(body), { status: 200 }),
    ) as never;
    const r = await CloudProviders.fetchRemoteModels({
      baseUrl: "https://shape.example/v1",
      apiKey: "sk",
    });
    expect(r.ok).toBe(true);
    expect(r.models).toHaveLength(1);
  }
});

test("停用激活中的厂商：回到本地模式（对话不会继续打到已停用的地址）", async () => {
  const id = makeProvider({ name: "停用测试", baseUrl: "https://off.example/v1", apiKey: "sk-x" });
  globalThis.fetch = mock(
    async () => new Response(JSON.stringify({ data: [] }), { status: 200 }),
  ) as never;
  await CloudProviders.setCloudProviderEnabled(id, true);
  CloudProviders.activateCloudProvider(id);
  expect(getSetting("SERVER_MODE")).toBe("remote");

  const res = await CloudProviders.setCloudProviderEnabled(id, false);
  expect(res.ok).toBe(true);
  expect(CloudProviders.getCloudProviderInfo(id)!.enabled).toBe(false);
  expect(getSetting("SERVER_MODE")).toBe("local");
  expect(getSetting("CLOUD_PROVIDER")).toBe("");
});

test("激活厂商：默认对话模型跳过生图 / 语音 / 嵌入（清单第一条常常不是对话模型）", async () => {
  const id = makeProvider({
    name: "激活默认模型",
    baseUrl: "https://act.example/v1",
    apiKey: "sk-act",
  });
  // 老用户先配生图再配语音，清单里就长这样；直接取第一条会把生图模型当对话模型发出去。
  CloudProviders.updateCloudProvider(id, {
    models: [{ id: "Qwen/Qwen-Image-2512" }, { id: "whisper-large-v3" }, { id: "qwen-max" }],
  });
  updateSettings({ VLLM_MODEL_NAME: "", CHAT_MODEL: "" });

  CloudProviders.activateCloudProvider(id);
  expect(getSetting("SERVER_MODE")).toBe("remote");
  expect(getSetting("VLLM_MODEL_NAME")).toBe("qwen-max");
  expect(getSetting("CHAT_MODEL")).toBe("qwen-max");
});

test("激活厂商：一个对话模型都没有时不拿非对话模型顶替（宁可不填）", async () => {
  const id = makeProvider({
    name: "激活无对话模型",
    baseUrl: "https://act2.example/v1",
    apiKey: "sk-act",
  });
  CloudProviders.updateCloudProvider(id, {
    models: [{ id: "Qwen/Qwen-Image-2512" }, { id: "whisper-large-v3" }],
  });
  updateSettings({ VLLM_MODEL_NAME: "qwen-max", CHAT_MODEL: "qwen-max" });

  CloudProviders.activateCloudProvider(id);
  expect(getSetting("VLLM_MODEL_NAME")).toBe("");
});

test("旧配置搬家：各页自带的地址 + 密钥变成厂商行并自动选中", async () => {
  // 模拟老用户：生图页填过地址与 Key，语音页也填过，视频还停在 Seedance 后端。
  updateSettings({
    CLOUD_APP_PROVIDERS_MIGRATED: "",
    IMG_PROVIDER_ID: "",
    IMG_API_BASE: "http://127.0.0.1:18123/v1",
    IMG_API_KEY: "sk-image",
    IMG_MODEL: "flux-dev",
    TTS_PROVIDER_ID: "",
    TTS_PROVIDER_BASE: "https://api.siliconflow.cn/v1",
    TTS_PROVIDER_API_KEY: "sk-tts",
    TTS_PROVIDER_MODEL: "FunAudioLLM/CosyVoice2-0.5B",
    ASR_PROVIDER_ID: "",
    ASR_PROVIDER_BASE: "",
    ASR_PROVIDER_API_KEY: "",
    ASR_PROVIDER_MODEL: "",
    OCR_PROVIDER_ID: "",
    OCR_PROVIDER_BASE: "",
    OCR_PROVIDER_API_KEY: "",
    OCR_PROVIDER_MODEL: "",
    VIDEO_BACKEND: "seedance",
    VIDEO_PROVIDER_ID: "",
    VIDEO_MODEL: "",
    VIDEO_SEEDANCE_BASE: "https://ark.example/api/v3",
    VIDEO_SEEDANCE_API_KEY: "ark-key",
    VIDEO_SEEDANCE_MODEL: "doubao-seedance-1-0-pro-t2v-250528",
  });
  // 之前测试留下的启用状态先清干净：迁移只给「搬过来的」厂商置启用。
  CloudProviders.ensureAppProvidersMigrated();

  const imageProviderId = getSetting("IMG_PROVIDER_ID");
  expect(imageProviderId).not.toBe("");
  const imageProvider = CloudProviders.getCloudProviderInfo(imageProviderId)!;
  expect(imageProvider.baseUrl).toBe("http://127.0.0.1:18123/v1");
  expect(imageProvider.apiKey).toBe("sk-image");
  expect(imageProvider.enabled).toBe(true);
  // 生图模型按功能页的用途写入分类：选择器才认得它。
  expect(modelTypeOf(imageProvider.models.find((m) => m.id === "flux-dev")!)).toBe("image");

  const ttsProvider = CloudProviders.getCloudProviderInfo(getSetting("TTS_PROVIDER_ID"))!;
  expect(ttsProvider.baseUrl).toBe("https://api.siliconflow.cn/v1");
  expect(modelTypeOf(ttsProvider.models.find((m) => m.id === "FunAudioLLM/CosyVoice2-0.5B")!)).toBe(
    "tts",
  );

  const videoProvider = CloudProviders.getCloudProviderInfo(getSetting("VIDEO_PROVIDER_ID"))!;
  expect(videoProvider.videoApi).toBe("seedance");
  expect(getSetting("VIDEO_BACKEND")).toBe("cloud");
  expect(getSetting("VIDEO_MODEL")).toBe("doubao-seedance-1-0-pro-t2v-250528");
  expect(modelTypeOf(videoProvider.models.find((m) => m.id.includes("seedance"))!)).toBe("video");

  for (const id of [imageProviderId, ttsProvider.id, videoProvider.id]) created.push(id);
});

test("没填过 Key 的默认地址不搬家（TTS / 视频自带默认地址，别凭空多出厂商）", async () => {
  const before = CloudProviders.listCloudProviders().providers.length;
  updateSettings({
    CLOUD_APP_PROVIDERS_MIGRATED: "",
    TTS_PROVIDER_ID: "",
    TTS_PROVIDER_BASE: "https://vibeadmin.cn/v1", // 默认值，用户没填 Key
    TTS_PROVIDER_API_KEY: "",
    ASR_PROVIDER_ID: "",
    ASR_PROVIDER_BASE: "https://vibeadmin.cn/v1",
    ASR_PROVIDER_API_KEY: "",
    VIDEO_BACKEND: "cloud",
    VIDEO_PROVIDER_ID: "",
  });
  CloudProviders.ensureAppProvidersMigrated();
  expect(getSetting("TTS_PROVIDER_ID")).toBe("");
  expect(getSetting("ASR_PROVIDER_ID")).toBe("");
  expect(CloudProviders.listCloudProviders().providers.length).toBe(before);
});

test("功能页保存「厂商 + 模型」：模型带用途落进厂商清单", async () => {
  const id = makeProvider({ name: "保存选择", baseUrl: "https://save.example/v1", apiKey: "sk-x" });
  globalThis.fetch = mock(
    async () => new Response(JSON.stringify({ data: [] }), { status: 200 }),
  ) as never;

  // 没启动的厂商不让页面选：先去设置里启动（启动时校验密钥）。
  const denied = CloudProviders.saveAppModelChoice({
    settingKey: "IMG_PROVIDER_ID",
    modelKey: "IMG_MODEL",
    providerId: id,
    model: "flux-dev",
    type: "image",
  });
  expect(denied.ok).toBe(false);
  expect(denied.error).toContain("还没启用");
  expect(getSetting("IMG_PROVIDER_ID")).not.toBe(id);

  await CloudProviders.setCloudProviderEnabled(id, true);
  const saved = CloudProviders.saveAppModelChoice({
    settingKey: "IMG_PROVIDER_ID",
    modelKey: "IMG_MODEL",
    providerId: id,
    model: "flux-dev",
    type: "image",
  });
  expect(saved.ok).toBe(true);
  expect(getSetting("IMG_PROVIDER_ID")).toBe(id);
  expect(getSetting("IMG_MODEL")).toBe("flux-dev");
  // 功能页选中的模型落一个显式用途：其它页面就不会把它列错位置。
  const provider = CloudProviders.getCloudProviderInfo(id)!;
  expect(modelTypeOf(provider.models.find((m) => m.id === "flux-dev")!)).toBe("image");
});

test("按用途挑厂商与模型：未启用的厂商不进选择器", () => {
  const providers: CloudProviderInfo[] = [
    {
      id: "on",
      name: "已启动",
      vendor: "",
      baseUrl: "https://a.example/v1",
      apiKey: "sk",
      maskedApiKey: "",
      hasApiKey: true,
      models: [{ id: "flux-dev" }, { id: "qwen-max", type: "chat" }],
      enabled: true,
      videoApi: "",
      createdAt: 0,
      updatedAt: 0,
      lastUsedAt: 0,
      keyFingerprint: "",
      expiresAt: 0,
    },
    {
      id: "off",
      name: "没启动",
      vendor: "",
      baseUrl: "https://b.example/v1",
      apiKey: "sk",
      maskedApiKey: "",
      hasApiKey: true,
      models: [{ id: "sdxl" }],
      enabled: false,
      videoApi: "",
      createdAt: 0,
      updatedAt: 0,
      lastUsedAt: 0,
      keyFingerprint: "",
      expiresAt: 0,
    },
  ];
  expect(providersForType(providers, "image").map((p) => p.id)).toEqual(["on"]);
  expect(providerModelsOfType(providers[0]!, "image").map((m) => m.id)).toEqual(["flux-dev"]);
  expect(providerModelsOfType(providers[0]!, "chat").map((m) => m.id)).toEqual(["qwen-max"]);
});

test("生视频只列有视频接口协议的厂商", () => {
  const providers: CloudProviderInfo[] = [
    {
      id: "mm",
      name: "MiniMax",
      vendor: "",
      baseUrl: "https://api.minimaxi.com",
      apiKey: "sk",
      maskedApiKey: "",
      hasApiKey: true,
      models: [{ id: "MiniMax-H3", type: "video" }],
      enabled: true,
      videoApi: "minimax",
      createdAt: 0,
      updatedAt: 0,
      lastUsedAt: 0,
      keyFingerprint: "",
      expiresAt: 0,
    },
    {
      id: "chat-only",
      name: "只有对话",
      vendor: "",
      baseUrl: "https://c.example/v1",
      apiKey: "sk",
      maskedApiKey: "",
      hasApiKey: true,
      // 名字看着像视频模型，但厂商没配生视频接口 → 视频页不该列它。
      models: [{ id: "some-video-model", type: "video" }],
      enabled: true,
      videoApi: "",
      createdAt: 0,
      updatedAt: 0,
      lastUsedAt: 0,
      keyFingerprint: "",
      expiresAt: 0,
    },
  ];
  expect(providersForType(providers, "video", { requireVideoApi: true }).map((p) => p.id)).toEqual([
    "mm",
  ]);
});

// ---------------------------------------------------------------------------
// 多用途模型：一个模型可以勾多个用途（types 数组），各功能页选择器按「包含」
// 过滤 —— 多面手模型（既能对话又能生图的 Omni）在两边都出现。
// ---------------------------------------------------------------------------
test("多用途模型：types 数组让同一个模型出现在多个用途的选择器里", () => {
  const provider: CloudProviderInfo = {
    id: "multi",
    name: "多面手",
    vendor: "",
    baseUrl: "https://m.example/v1",
    apiKey: "sk",
    maskedApiKey: "",
    hasApiKey: true,
    models: [
      { id: "qwen-omni", types: ["chat", "image"] },
      { id: "flux-dev", types: ["image"] },
    ],
    enabled: true,
    videoApi: "",
    createdAt: 0,
    updatedAt: 0,
    lastUsedAt: 0,
    keyFingerprint: "",
    expiresAt: 0,
  };
  expect(providerModelsOfType(provider, "image").map((m) => m.id)).toEqual([
    "qwen-omni",
    "flux-dev",
  ]);
  expect(providerModelsOfType(provider, "chat").map((m) => m.id)).toEqual(["qwen-omni"]);
  expect(modelTypesOf(provider.models[0]!)).toEqual(["chat", "image"]);
  // modelTypeOf 取第一个用途 —— 旧的单值读取入口的兼容行为。
  expect(modelTypeOf(provider.models[0]!)).toBe("chat");
});

test("parseCloudModels：types 多用途读写 round-trip，非法用途被过滤，旧版 type 仍认", () => {
  const parsed = parseCloudModels(
    JSON.stringify([
      { id: "omni", types: ["chat", "image", "bogus"] },
      { id: "legacy", type: "tts" },
      { id: "plain" },
    ]),
  );
  // 非法用途丢弃，合法的保留。
  expect(modelTypesOf(parsed[0]!)).toEqual(["chat", "image"]);
  // 旧版单值 type 仍然认得。
  expect(modelTypesOf(parsed[1]!)).toEqual(["tts"]);
  // 什么都没写的按模型名自动识别，至少有一个用途。
  expect(modelTypesOf(parsed[2]!).length).toBeGreaterThanOrEqual(1);
  // 写回去再读，用途不丢。
  const roundTrip = parseCloudModels(JSON.stringify(parsed));
  expect(modelTypesOf(roundTrip[0]!)).toEqual(["chat", "image"]);
});

test("功能页保存选择：已有模型是**追加**用途不覆盖（生图页选了对话模型，对话页还能选到它）", async () => {
  const id = makeProvider({
    name: "追加用途",
    baseUrl: "https://append.example/v1",
    apiKey: "sk-x",
  });
  globalThis.fetch = mock(
    async () => new Response(JSON.stringify({ data: [] }), { status: 200 }),
  ) as never;
  CloudProviders.updateCloudProvider(id, { models: [{ id: "qwen-omni", types: ["chat"] }] });
  await CloudProviders.setCloudProviderEnabled(id, true);

  const saved = CloudProviders.saveAppModelChoice({
    settingKey: "IMG_PROVIDER_ID",
    modelKey: "IMG_MODEL",
    providerId: id,
    model: "qwen-omni",
    type: "image",
  });
  expect(saved.ok).toBe(true);

  const entry = CloudProviders.getCloudProviderInfo(id)!.models.find((m) => m.id === "qwen-omni")!;
  // 对话用途保留，生图用途并进来；旧单值 type 字段清掉（以 types 为准）。
  expect(modelTypesOf(entry)).toEqual(["chat", "image"]);
  expect(entry.types).toEqual(["chat", "image"]);
  expect(entry.type).toBeUndefined();
});

test("updateCloudProvider 落库前清洗 models（RPC 边界不可信输入：无 id 剔除 / 非法用途剔除 / capabilities 保留）", () => {
  const id = makeProvider({ name: "边界清洗", baseUrl: "https://sanitize.example/v1" });
  CloudProviders.updateCloudProvider(id, {
    models: [
      { id: "good", types: ["chat", "bogus-type"], capabilities: ["仅文字"] },
      { noId: true },
      "plain-string-id",
      { id: 42 },
    ] as never,
  });

  const models = CloudProviders.getCloudProviderInfo(id)!.models;
  // 无 id / 非对象条目剔除；字符串条目按 { id } 收下。
  expect(models.map((m) => m.id)).toEqual(["good", "plain-string-id"]);
  // 非法用途剔除，合法的保留。
  expect(models[0]!.types).toEqual(["chat"]);
  // 能力边界标注是用户显式数据，不丢。
  expect(models[0]!.capabilities).toEqual(["仅文字"]);
});
// ---------------------------------------------------------------------------
// API Key 安全增强：明文 key 不回传 webview / CLI、过期 enforcement、审计追踪
// ---------------------------------------------------------------------------

test("listCloudProvidersForDisplay：明文 apiKey 不回传（apiKey 为空，maskedApiKey 有值）", () => {
  const id = makeProvider({
    name: "掩码测试",
    baseUrl: "https://mask.example/v1",
    apiKey: "sk-secret-12345",
  });
  const { providers } = CloudProviders.listCloudProvidersForDisplay();
  const p = providers.find((x) => x.id === id)!;
  expect(p.apiKey).toBe("");
  expect(p.maskedApiKey).toBe("••••••••••••");
  expect(p.hasApiKey).toBe(true);
});

test("maskProviderForDisplay：清空 apiKey 但保留 maskedApiKey / hasApiKey", () => {
  const id = makeProvider({
    name: "掩码函数",
    baseUrl: "https://maskfn.example/v1",
    apiKey: "sk-test-9999",
  });
  const info = CloudProviders.getCloudProviderInfo(id)!;
  const masked = CloudProviders.maskProviderForDisplay(info);
  expect(masked.apiKey).toBe("");
  expect(masked.maskedApiKey).toBe("••••••••••••");
  expect(masked.hasApiKey).toBe(true);
  // 原 info 不受影响
  expect(info.apiKey).toBe("sk-test-9999");
});

test("resolveCloudProvider：过期 Key 返回 null（enforcement，不静默使用）", () => {
  const id = makeProvider({
    name: "过期测试",
    baseUrl: "https://expired.example/v1",
    apiKey: "sk-expired",
  });
  // 设过期时间为过去
  const res = CloudProviders.setProviderExpiry(id, Date.now() - 1000);
  expect(res.ok).toBe(true);
  // resolve 应返回 null
  const resolved = CloudProviders.resolveCloudProvider(id);
  expect(resolved).toBeNull();
});

test("resolveCloudProvider：未过期 Key 正常返回", () => {
  const id = makeProvider({
    name: "未过期",
    baseUrl: "https://valid.example/v1",
    apiKey: "sk-valid",
  });
  CloudProviders.setProviderExpiry(id, Date.now() + 86_400_000);
  const resolved = CloudProviders.resolveCloudProvider(id);
  expect(resolved).not.toBeNull();
  expect(resolved!.apiKey).toBe("sk-valid");
});

test("resolveCloudProvider：成功时写 lastUsedAt + keyFingerprint", () => {
  const id = makeProvider({
    name: "审计追踪",
    baseUrl: "https://audit.example/v1",
    apiKey: "sk-audit-trace",
  });
  const before = CloudProviders.getCloudProviderInfo(id)!;
  expect(before.lastUsedAt).toBe(0);
  // keyFingerprint 在 updateCloudProvider 存 Key 时已写入
  expect(before.keyFingerprint).toHaveLength(8);
  CloudProviders.resolveCloudProvider(id);
  const after = CloudProviders.getCloudProviderInfo(id)!;
  expect(after.lastUsedAt).toBeGreaterThan(0);
  expect(after.keyFingerprint).toHaveLength(8);
  // 指纹不包含原 Key
  expect(after.keyFingerprint).not.toContain("sk-audit");
});

test("updateCloudProvider：换 Key 重置 lastUsedAt + 更新 keyFingerprint", () => {
  const id = makeProvider({
    name: "换 Key 重置",
    baseUrl: "https://reset.example/v1",
    apiKey: "sk-old-key",
  });
  CloudProviders.resolveCloudProvider(id);
  const before = CloudProviders.getCloudProviderInfo(id)!;
  expect(before.lastUsedAt).toBeGreaterThan(0);
  const oldFingerprint = before.keyFingerprint;
  // 换新 Key
  CloudProviders.updateCloudProvider(id, { apiKey: "sk-new-key" });
  const after = CloudProviders.getCloudProviderInfo(id)!;
  expect(after.lastUsedAt).toBe(0);
  expect(after.keyFingerprint).not.toBe(oldFingerprint);
});

test("setProviderExpiry：0 = 永不过期", () => {
  const id = makeProvider({
    name: "永不过期",
    baseUrl: "https://forever.example/v1",
    apiKey: "sk-forever",
  });
  // 先设过期，再清除
  CloudProviders.setProviderExpiry(id, Date.now() - 1000);
  expect(CloudProviders.resolveCloudProvider(id)).toBeNull();
  CloudProviders.setProviderExpiry(id, 0);
  const resolved = CloudProviders.resolveCloudProvider(id);
  expect(resolved).not.toBeNull();
  expect(resolved!.apiKey).toBe("sk-forever");
});

test("maskedApiKey：空 Key 返回空串，非空 Key 只给固定圆点", () => {
  const id1 = makeProvider({ name: "空 Key", baseUrl: "https://empty.example/v1" });
  const p1 = CloudProviders.getCloudProviderInfo(id1)!;
  expect(p1.maskedApiKey).toBe("");
  expect(p1.hasApiKey).toBe(false);
  const id2 = makeProvider({ name: "短 Key", baseUrl: "https://short.example/v1", apiKey: "ab" });
  const p2 = CloudProviders.getCloudProviderInfo(id2)!;
  expect(p2.maskedApiKey).toBe("••••••••••••");
  expect(p2.hasApiKey).toBe(true);
});

test("新增服务商时一步写入 Key：主进程读到明文、webview 只拿到掩码", () => {
  // 用户刚买的 Key 填在「新增服务商」对话框里就要落库，不能等用户再找到右栏
  // 重新填一遍（尤其之前选中态会跳回内置 YANZHITI，Key 会被写到错误的行）。
  const res = CloudProviders.createCloudProvider({
    name: "一步配好",
    baseUrl: "https://new.example/v1",
    apiKey: "sk-brand-new-123456",
  });
  expect(res.ok).toBe(true);
  const id = res.id!;
  created.push(id);
  const info = CloudProviders.getCloudProviderInfo(id)!;
  expect(info.apiKey).toBe("sk-brand-new-123456");
  // 掩码是固定 12 圆点：不泄露长度也不泄露尾部（maskApiKey 的安全约定）
  expect(info.maskedApiKey).toBe("••••••••••••");
  expect(info.hasApiKey).toBe(true);
  expect(info.keyFingerprint).not.toBe("");
  const display = CloudProviders.listCloudProvidersForDisplay().providers.find((p) => p.id === id)!;
  expect(display.apiKey).toBe("");
  expect(display.maskedApiKey).toBe("••••••••••••");
});

test("没有 /models 的裸域名服务商：chat 探针补 /v1，可用 Key 不再被误判", async () => {
  // 用户填的 Base URL 未必带 /v1。功能页用 openAiApiRoot() 补版本段，
  // 探针以前直接拼 `${base}/chat/completions`，只探到 404 —— 别处能用的 Key
  // 在这里却「添加失败」。
  const id = makeProvider({ name: "裸域名", baseUrl: "https://onlychat.example", apiKey: "sk-ok" });
  const seen: string[] = [];
  globalThis.fetch = mock(async (url: URL | string) => {
    seen.push(String(url));
    // 只有 /v1/chat/completions 是真实接口：占位模型 404 说明鉴权已通过。
    if (String(url) === "https://onlychat.example/v1/chat/completions") {
      return new Response(JSON.stringify({ error: { message: "model not found" } }), { status: 404 });
    }
    return new Response("not found", { status: 404 });
  }) as never;

  const res = await CloudProviders.probeProviderKey({
    baseUrl: "https://onlychat.example",
    apiKey: "sk-ok",
  });
  expect(res.ok).toBe(true);
  expect(seen.filter((u) => u.includes("/chat/completions"))).toEqual([
    "https://onlychat.example/v1/chat/completions",
  ]);
  // 顺带钉住：按 id 启用的路径也走同一探针。
  expect((await CloudProviders.setCloudProviderEnabled(id, true)).ok).toBe(true);
});
