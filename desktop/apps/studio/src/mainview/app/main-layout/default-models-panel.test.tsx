import { afterAll, afterEach, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 「默认模型」页的本地 / 云端切换回归：
 * - 9 张场景卡片都提供模式切换；
 * - 语言模型云端选择走 selectChatModel（激活厂商），本地路径识别覆盖 Windows 盘符；
 * - 翻译 / 模态卡片切换时正确清空互斥的设置键；
 * - 语音通话写 VOICE_CALL_PROVIDER；生图切模式会同步 IMG_BACKEND。
 *
 * 云厂商 → 模型组件用轻量替身，只验证本页把选择写到了正确的设置键；
 * 组件自身的行为由 cloud-model-select.test.tsx 覆盖。
 */
const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "location",
  "history",
  "localStorage",
  "HTMLElement",
  "HTMLDivElement",
  "HTMLButtonElement",
  "HTMLInputElement",
  "Element",
  "Node",
  "Text",
  "DocumentFragment",
  "SVGElement",
  "DOMRect",
  "CustomElementRegistry",
  "Event",
  "CustomEvent",
  "MouseEvent",
  "PointerEvent",
  "KeyboardEvent",
  "FocusEvent",
  "InputEvent",
  "MutationObserver",
  "ResizeObserver",
  "NodeFilter",
  "requestAnimationFrame",
  "cancelAnimationFrame",
  "getComputedStyle",
  "matchMedia",
] as const;
const savedGlobals = new Map<string, unknown>();
for (const key of DOM_GLOBALS) {
  const value = (dom as unknown as Record<string, unknown>)[key];
  if (value === undefined) continue;
  savedGlobals.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = value;
}
(globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");

let currentSettings: Record<string, string> = {};
const settingsPatches: Record<string, string>[] = [];
const selectChatCalls: unknown[] = [];
const startCalls: unknown[] = [];

mock.module("@lib/rpc", () => ({
  rpcClient: {
    getSettings: async () => ({ settings: { ...currentSettings } }),
    updateSettings: async ({ settings }: { settings: Record<string, string> }) => {
      settingsPatches.push(settings);
      currentSettings = { ...currentSettings, ...settings };
      return { ok: true };
    },
    listChatModels: async () => ({
      models: [
        {
          type: "local",
          value: "D:/models/local.gguf",
          modelRef: "D:/models/local.gguf",
          label: "本地模型",
          state: "stopped",
          category: "chat",
          isActive: false,
        },
        {
          type: "api",
          value: "api-chat",
          label: "云聊天",
          providerId: "p1",
          state: "stopped",
          category: "chat",
          isActive: false,
        },
      ],
    }),
    cloudProviderList: async () => ({
      providers: [
        {
          id: "p1",
          name: "测试云",
          enabled: true,
          baseUrl: "https://api.example.com",
          apiKey: "sk-test",
          models: [{ id: "chat-model", name: "云聊天" }],
        },
      ],
    }),
    selectChatModel: async (params: unknown) => {
      selectChatCalls.push(params);
      return { ok: true };
    },
    startServedModel: async (params: unknown) => {
      startCalls.push(params);
      return { ok: true };
    },
    listInstalledModels: async () => ({ models: [] }),
    simulAudioStart: async () => ({ ok: true }),
    simulAudioStop: async () => ({ ok: true }),
  },
}));

mock.module("@components/cloud-model-select", () => ({
  CloudModelSelect: ({
    kind,
    onChange,
  }: {
    kind: string;
    onChange: (choice: { providerId: string; model: string }) => void;
  }) =>
    createElement(
      "button",
      {
        type: "button",
        "data-testid": `cloud-${kind}`,
        onClick: () => onChange({ providerId: "p1", model: `${kind}-model` }),
      },
      "cloud-select",
    ),
  // 真实模块的其余运行时导出不能缺（mock.module 是整体替换 + 进程级生效，
  // 缺导出会毒化之后加载的测试文件 —— 见 mock-hygiene.test.ts 的规矩）。
  CloudModelSummary: () => createElement("div", null, "cloud-summary"),
  cloudModelUsable: () => true,
}));

const { DefaultModelsPanel, isLocalPath } = await import("./default-models-panel");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

const mounted: { root: ReturnType<typeof createRoot>; container: HTMLElement }[] = [];
afterEach(async () => {
  for (const entry of mounted) {
    await act(async () => entry.root.unmount());
    entry.container.remove();
  }
  mounted.length = 0;
  settingsPatches.length = 0;
  selectChatCalls.length = 0;
  startCalls.length = 0;
});

async function renderPanel() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  mounted.push({ root, container });
  await act(async () => {
    root.render(createElement(QueryClientProvider, { client }, createElement(DefaultModelsPanel)));
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

function card(id: string): Element {
  const el = document.querySelector(`[data-card="${id}"]`);
  if (!el) throw new Error(`card ${id} not rendered`);
  return el;
}

async function click(el: Element | null) {
  if (!el) throw new Error("click target not rendered");
  await act(async () => {
    el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

function mode(id: string, value: string) {
  return card(id).querySelector(`[data-mode="${value}"]`);
}

test("九张场景卡片都提供本地 / 云端模式切换", async () => {
  currentSettings = {};
  await renderPanel();
  for (const id of [
    "chat",
    "translate",
    "voiceCall",
    "tts",
    "asr",
    "image",
    "ocr",
    "vision",
    "evolve",
  ]) {
    expect(card(id).querySelector('[data-mode="local"]')).not.toBeNull();
    expect(card(id).querySelector('[data-mode="cloud"]')).not.toBeNull();
  }
  expect(card("vision").querySelector('[data-mode="auto"]')).not.toBeNull();
});

test("语言模型云端选择通过 selectChatModel 激活厂商", async () => {
  currentSettings = { SERVER_MODE: "local", CHAT_MODEL: "本地模型", CLOUD_PROVIDER: "" };
  await renderPanel();
  await click(mode("chat", "cloud"));
  await click(document.querySelector('[data-card="chat"] [data-testid="cloud-chat"]'));
  expect(selectChatCalls).toEqual([{ type: "api", value: "chat-model", providerId: "p1" }]);
});

test("本地路径识别同时覆盖 Windows 盘符与 POSIX 路径", () => {
  expect(isLocalPath("D:/models/local.gguf")).toBe(true);
  expect(isLocalPath("C:\\models\\local.gguf")).toBe(true);
  expect(isLocalPath("/models/local.gguf")).toBe(true);
  expect(isLocalPath("Qwen/Qwen3-8B")).toBe(false);
  expect(isLocalPath("yanzhiti-mt1.0")).toBe(false);
});

test("翻译切云端后选模型，才清本地专用模型并写入云端键", async () => {
  currentSettings = { TRANSLATE_MODEL_REF: "D:/models/mt.gguf" };
  await renderPanel();
  await click(mode("translate", "cloud"));
  // 过渡态不能立刻清键：否则派生模式变回「跟随」，刚点的云端标签会被弹回去。
  expect(settingsPatches.length).toBe(0);
  await click(document.querySelector('[data-card="translate"] [data-testid="cloud-chat"]'));
  expect(settingsPatches.at(-1)).toMatchObject({
    TRANSLATE_PROVIDER_ID: "p1",
    TRANSLATE_MODEL: "chat-model",
    TRANSLATE_MODEL_REF: "",
    TRANSLATION_ENGINE: "model",
  });
});

test("模态卡片本地模式清空云端键，云端模式写厂商与模型", async () => {
  currentSettings = { TTS_PROVIDER_ID: "p1", TTS_PROVIDER_MODEL: "tts-model" };
  await renderPanel();
  await click(mode("tts", "local"));
  expect(settingsPatches.at(-1)).toMatchObject({
    TTS_PROVIDER_ID: "",
    TTS_PROVIDER_MODEL: "",
  });
  await click(mode("tts", "cloud"));
  await click(document.querySelector('[data-card="tts"] [data-testid="cloud-tts"]'));
  expect(settingsPatches.at(-1)).toMatchObject({
    TTS_PROVIDER_ID: "p1",
    TTS_PROVIDER_MODEL: "tts-model",
  });
});

test("语音通话模式切换写入 VOICE_CALL_PROVIDER 并预置实时模型", async () => {
  currentSettings = { VOICE_CALL_PROVIDER: "local" };
  await renderPanel();
  await click(mode("voiceCall", "cloud"));
  expect(settingsPatches.at(-1)).toMatchObject({
    VOICE_CALL_PROVIDER: "cloud",
    VOICE_CALL_REALTIME_MODEL: "qwen-audio-3.0-realtime-plus",
  });
  await click(mode("voiceCall", "local"));
  expect(settingsPatches.at(-1)).toMatchObject({ VOICE_CALL_PROVIDER: "local" });
});

test("视觉子模块在自动 / 本地 / 云端之间切换时清掉互斥键", async () => {
  currentSettings = { VISION_PROVIDER_ID: "p1", VISION_MODEL: "vision-model" };
  await renderPanel();
  await click(mode("vision", "local"));
  expect(settingsPatches.at(-1)).toMatchObject({
    VISION_PROVIDER_ID: "",
    VISION_MODEL: "vision-model",
  });
  await click(mode("vision", "auto"));
  expect(settingsPatches.at(-1)).toMatchObject({ VISION_PROVIDER_ID: "", VISION_MODEL: "" });
  await click(mode("vision", "local"));
  expect(settingsPatches.at(-1)).toMatchObject({
    VISION_PROVIDER_ID: "",
    VISION_MODEL: "vision",
  });
});

test("生图切本地会回落本地后端，切云端会切回 API 后端", async () => {
  currentSettings = { IMG_BACKEND: "api", IMG_PROVIDER_ID: "p1", IMG_MODEL: "image-model" };
  await renderPanel();
  await click(mode("image", "local"));
  expect(settingsPatches.at(-1)).toMatchObject({
    IMG_BACKEND: "diffusers",
    IMG_PROVIDER_ID: "",
    IMG_MODEL: "",
  });
  await click(mode("image", "cloud"));
  expect(settingsPatches.at(-1)).toMatchObject({ IMG_BACKEND: "api" });
});
