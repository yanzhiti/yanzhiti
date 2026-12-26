import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mockModulePartial } from "./test-mocks";
import { db } from "./db";
import { translationRecords } from "./db/schema";

/**
 * 翻译专用模型（TRANSLATE_MODEL_REF）的行为回归：
 *
 * 1. 设了专用模型 + 实例在跑 → 请求直接打该实例的 endpoint / servedName，
 *    不走聊天的 ensureServerReady，也不切换活动实例（不抢对话模型）；
 * 2. 设了专用模型但实例没跑 → 自动 startServedModel（不设 makeActive）再请求；
 * 3. 没设专用模型 → 维持旧行为：跟随语言模型（getChatRequestModelId 那套）。
 *
 * 全部 mock 掉推理服务器 / 聊天链路与 fetch，settings 与 translationRecords 用
 * 真实的临时库（test-preload 已隔离数据目录）。
 */

const MT_REF = "D:/data/models/mt/yanzhiti-mt1.0.Q4_K_M.gguf";
const MT_INSTANCE = {
  id: `llama.cpp:${MT_REF}`,
  modelRef: MT_REF,
  label: "yanzhiti-mt1.0",
  engine: "llama.cpp",
  port: 19499,
  endpoint: `http://127.0.0.1:19499/v1`,
  servedName: "yanzhiti-mt1.0",
  status: "running" as const,
  usesDefaultPort: false,
  isActive: false,
  isDir: false,
};

let servedById = new Map<string, typeof MT_INSTANCE>();
const startCalls: unknown[] = [];
const chatCalls: string[] = [];
let fetchCalls: { url: string; body: any; headers: Record<string, string> }[] = [];

await mockModulePartial("./model-servers", {
  servedIdForTarget: (model: string) => `llama.cpp:${model}`,
  getServedModel: (id: string) => servedById.get(id),
  startServedModel: async (params: { model: string; makeActive?: boolean }) => {
    startCalls.push(params);
    const info = { ...MT_INSTANCE, id: `llama.cpp:${params.model}`, modelRef: params.model };
    servedById.set(info.id, info);
    return { ok: true, model: info };
  },
});

await mockModulePartial("./chat", {
  ensureServerReady: async () => {
    chatCalls.push("ensureServerReady");
    return { ok: true };
  },
  getChatBaseUrl: () => {
    chatCalls.push("getChatBaseUrl");
    return "http://127.0.0.1:8080";
  },
  maxOutputTokens: () => 4096,
});

await mockModulePartial("./chat-model", {
  getChatRequestModelId: () => {
    chatCalls.push("getChatRequestModelId");
    return "chat-model-id";
  },
  getChatModelLabel: () => "聊天模型",
});

await mockModulePartial("./cloud-providers", {
  resolveCloudProvider: (id: string) =>
    id === "cloud-mt"
      ? {
          id,
          name: "测试云",
          baseUrl: "https://api.example.com/v1/",
          apiKey: "sk-test",
          enabled: true,
          models: [{ id: "mt-cloud", name: "云翻译" }],
        }
      : null,
});

await mockModulePartial("./usage", {
  currentUpstream: () => "local",
  providerLabelFor: () => "本地",
  recordUsageEvent: () => {},
});

await mockModulePartial("./stats", {
  recordUsage: () => {},
});

const { updateSettings, getSetting } = await import("./db/settings");
const { runTranslation, listTranslationRecords } = await import("./translate");

/** SSE 响应：把译文拆成两个 chunk，再补 usage 与 [DONE]。 */
function sseResponse(text: string): Response {
  const encoder = new TextEncoder();
  const chunks = [
    `data: ${JSON.stringify({ choices: [{ delta: { content: text.slice(0, 2) } }] })}\n\n`,
    `data: ${JSON.stringify({
      choices: [{ delta: { content: text.slice(2) } }],
      usage: { prompt_tokens: 10, completion_tokens: 5 },
    })}\n\n`,
    `data: [DONE]\n\n`,
  ];
  const body = new ReadableStream({
    start(controller) {
      for (const c of chunks) controller.enqueue(encoder.encode(c));
      controller.close();
    },
  });
  return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

const realFetch = globalThis.fetch;
const mockFetch = (async (input: any, init?: any) => {
  const url = typeof input === "string" ? input : String(input);
  const body = init?.body ? JSON.parse(String(init.body)) : {};
  fetchCalls.push({ url, body, headers: init?.headers ?? {} });
  return sseResponse("这是译文");
}) as typeof fetch;

beforeEach(async () => {
  servedById = new Map();
  startCalls.length = 0;
  chatCalls.length = 0;
  fetchCalls = [];
  globalThis.fetch = mockFetch;
  // E 阶段修复①：补齐 runTranslation 读取的全部 settings 键，隔离前序测试写盘的共享状态。
  // 此前只重置 5 键，漏掉 SERVER_CTX_SIZE / VLLM_API_KEY——前序一旦把 SERVER_CTX_SIZE
  // 写成极小值（如 16），safeOutputBudget 判不足 → early-return error → 本文件用例翻红。
  // 这里恢复两键默认值（settings.ts:1072/1020），不改变被测行为、不动任何断言。
  // 修复②：清 translation_records 表——全量连跑复现「云端专用模型」用例的
  // records[0]?.model 期望「云翻译」实收「聊天模型」：前序用例写入的记录残留在
  // 磁盘临时库（--isolate 只隔离 module registry、不隔离同进程共享的磁盘库）。
  db.delete(translationRecords).run();
  await updateSettings({
    TRANSLATE_MODEL_REF: "",
    TRANSLATE_PROVIDER_ID: "",
    TRANSLATE_MODEL: "",
    TRANSLATION_ENGINE: "model",
    SERVER_MODE: "local",
    SERVER_CTX_SIZE: "32768",
    VLLM_API_KEY: "EMPTY",
  });
});

afterEach(() => {
  globalThis.fetch = realFetch;
});

describe("翻译专用模型", () => {
  test("实例在跑：请求打专用实例，不碰聊天链路", async () => {
    servedById.set(MT_INSTANCE.id, MT_INSTANCE);
    await updateSettings({ TRANSLATE_MODEL_REF: MT_REF });

    const res = await runTranslation({ text: "hello", targetLang: "zh" });
    expect(res.error).toBeUndefined();
    expect(res.text).toBe("这是译文");

    expect(fetchCalls.length).toBe(1);
    expect(fetchCalls[0]!.url).toBe("http://127.0.0.1:19499/v1/chat/completions");
    expect(fetchCalls[0]!.body.model).toBe("yanzhiti-mt1.0");
    // 关键：不启动新实例、不切活动实例、不碰聊天解析。
    expect(startCalls.length).toBe(0);
    expect(chatCalls).not.toContain("getChatRequestModelId");
    expect(chatCalls).not.toContain("ensureServerReady");

    const records = listTranslationRecords(5);
    expect(records[0]?.model).toBe("yanzhiti-mt1.0");
  });

  test("实例没跑：自动拉起独立实例（不设 makeActive）再请求", async () => {
    await updateSettings({ TRANSLATE_MODEL_REF: MT_REF });

    const res = await runTranslation({ text: "hello", targetLang: "zh" });
    expect(res.error).toBeUndefined();

    expect(startCalls.length).toBe(1);
    expect(startCalls[0]).toEqual({ model: MT_REF });
    expect(fetchCalls[0]!.url).toBe("http://127.0.0.1:19499/v1/chat/completions");
  });

  test("未设专用模型：跟随语言模型（旧行为）", async () => {
    const res = await runTranslation({ text: "hello", targetLang: "zh" });
    expect(res.error).toBeUndefined();

    expect(startCalls.length).toBe(0);
    expect(chatCalls).toContain("getChatRequestModelId");
    expect(fetchCalls[0]!.url).toBe("http://127.0.0.1:8080/v1/chat/completions");
    expect(fetchCalls[0]!.body.model).toBe("chat-model-id");
  });

  test("云端专用模型：走厂商接口，不拉本地实例也不碰对话槽位", async () => {
    await updateSettings({ TRANSLATE_PROVIDER_ID: "cloud-mt", TRANSLATE_MODEL: "mt-cloud" });

    const res = await runTranslation({ text: "hello", targetLang: "zh" });
    expect(res.error).toBeUndefined();
    expect(res.text).toBe("这是译文");

    expect(fetchCalls.length).toBe(1);
    // 厂商地址末尾的 /v1 由调用方统一拼，避免变成 /v1/v1/chat/completions。
    expect(fetchCalls[0]!.url).toBe("https://api.example.com/v1/chat/completions");
    expect(fetchCalls[0]!.body.model).toBe("mt-cloud");
    expect(fetchCalls[0]!.headers.Authorization).toBe("Bearer sk-test");
    expect(startCalls.length).toBe(0);
    expect(chatCalls).not.toContain("getChatRequestModelId");
    expect(chatCalls).not.toContain("ensureServerReady");

    const records = listTranslationRecords(5);
    expect(records[0]?.model).toBe("云翻译");
  });

  test("云端专用模型的厂商已删除：返回明确错误且不发请求", async () => {
    await updateSettings({ TRANSLATE_PROVIDER_ID: "gone", TRANSLATE_MODEL: "mt-cloud" });

    const res = await runTranslation({ text: "hello", targetLang: "zh" });
    expect(res.error).toContain("服务商不可用");
    expect(fetchCalls.length).toBe(0);
  });

  test("getSetting 默认值：新键缺省为空（跟随）", () => {
    expect(getSetting("TRANSLATE_MODEL_REF")).toBe("");
    expect(getSetting("TRANSLATE_PROVIDER_ID")).toBe("");
    expect(getSetting("TRANSLATE_MODEL")).toBe("");
  });
});
