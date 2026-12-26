import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

import type { CloudProviderInfo } from "../../shared/cloud-providers";

/**
 * 云端通话配置引导的回归测试。
 *
 * 这里锁住的是一个真实崩溃：引导面板在 `.find()` 的回调里读 `providerId`，而那个
 * `useState` 声明写在下面几行 —— 只要厂商列表非空，整个面板就抛
 * `ReferenceError: Cannot access 'providerId' before initialization`，
 * 「通话 → 云端模式」整页打不开。当时的测试套件没有任何用例渲染这个面板。
 *
 * happy-dom 提供真实 DOM（Radix 的 Select 需要），afterAll 还原全局。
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

/** 百炼（DashScope）+ 一个自建中转：引导里前者要排前面。 */
const PROVIDERS: CloudProviderInfo[] = [
  {
    id: "relay",
    name: "自建中转",
    vendor: "测试",
    baseUrl: "https://relay.example/v1",
    apiKey: "sk-relay",
    maskedApiKey: "••••relay",
    hasApiKey: true,
    models: [{ id: "qwen-audio-3.0-realtime-plus" }],
    enabled: true,
    videoApi: "",
    createdAt: 0,
    updatedAt: 0,
    lastUsedAt: 0,
    keyFingerprint: "",
    expiresAt: 0,
  },
  {
    id: "bailian",
    name: "百炼",
    vendor: "阿里云",
    baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    apiKey: "sk-bailian",
    maskedApiKey: "••••lian",
    hasApiKey: true,
    models: [{ id: "qwen-audio-3.0-realtime-plus" }],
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
    name: "没启动的厂商",
    vendor: "测试",
    baseUrl: "https://off.example/v1",
    apiKey: "sk-off",
    maskedApiKey: "••••-off",
    hasApiKey: true,
    models: [{ id: "qwen-audio-3.0-realtime-plus" }],
    enabled: false,
    videoApi: "",
    createdAt: 0,
    updatedAt: 0,
    lastUsedAt: 0,
    keyFingerprint: "",
    expiresAt: 0,
  },
];

/** 引导卡里的 ASR 模型预设（一个已装、一个未装、一个推荐未装）。 */
const ASR_MODELS = [
  {
    id: "whisper-tiny",
    label: "Whisper tiny",
    description: "约 39M 参数，速度最快、占用最小，适合简单语音转写",
    repo: "ggeraganov/whisper.cpp",
    fileName: "ggml-tiny.bin",
    sizeBytes: 78 * 1024 * 1024,
    source: "huggingface" as const,
    installedSize: 78 * 1024 * 1024,
    installedPath: "C:/models/ggml-tiny.bin",
  },
  {
    id: "whisper-large-v3-turbo-q8",
    label: "Whisper large-v3-turbo q8_0",
    description: "大模型快速版（turbo），中英转写效果最佳且速度可观",
    repo: "ggeraganov/whisper.cpp",
    fileName: "ggml-large-v3-turbo-q8_0.bin",
    sizeBytes: 874 * 1024 * 1024,
    source: "huggingface" as const,
    installedSize: null,
    installedPath: null,
  },
];

/** 引擎未装 / 模型下载 / 写设置 的调用记录。 */
const asrCalls = {
  startModelDownload: [] as Array<Record<string, unknown>>,
  updateSettings: [] as Array<Record<string, unknown>>,
  downloadWhisperEngine: 0,
};

/** TTS 精选模型（通话可用：无需参考音频）。 */
const TTS_MODELS = [
  {
    id: "qwen3-tts-1.7b-customvoice",
    name: "Qwen3-TTS 1.7B · CustomVoice",
    family: "qwen3_tts",
    task: "tts",
    repoPath: "Qwen3-TTS-12Hz-1.7B-CustomVoice-GGUF/qwen3-tts-12hz-1.7b-customvoice-q8_0.gguf",
    approxSizeGb: 2.82,
    languages: ["中文", "English"],
    description: "Qwen3-TTS 1.7B 预设音色版",
    voiceKind: "preset",
    downloaded: false,
    installedSize: null,
    installedPath: null,
    active: false,
  },
  {
    id: "moss-tts-nano-100m",
    name: "MOSS-TTS-Nano 100M",
    family: "moss_tts_nano",
    task: "tts",
    repoPath: "MOSS-TTS-Nano-100M-GGUF/moss-tts-nano-100m-q8_0.gguf",
    approxSizeGb: 0.19,
    languages: ["中文", "English"],
    description: "OpenMOSS 轻量多语言 TTS",
    voiceKind: "auto",
    downloaded: false,
    installedSize: null,
    installedPath: null,
    active: false,
  },
];

/** TTS 侧调用记录。 */
const ttsCalls = {
  startModelDownload: [] as Array<Record<string, unknown>>,
  startTtsLocal: [] as string[],
};

mock.module("@lib/rpc", () => ({
  rpcClient: {
    cloudProviderList: async () => ({ providers: PROVIDERS, activeId: null }),
    voicecallGetProviderConfig: async () => ({
      config: {
        providerId: "",
        apiKey: "",
        baseUrl: "wss://dashscope.aliyuncs.com/api-ws/v1/realtime",
        model: "qwen-audio-3.0-realtime-plus",
        voice: "longanqian",
      },
    }),
    listAsrModels: async () => ({ models: ASR_MODELS }),
    getAsrStatus: async () => ({
      engine: "none",
      engineInstalled: false,
      engineVersion: null,
      binaryPath: null,
      serverRunning: false,
      activeModel: null,
      port: 18081,
    }),
    downloadWhisperEngine: async () => {
      asrCalls.downloadWhisperEngine += 1;
      return { ok: true };
    },
    startModelDownload: async (p: Record<string, unknown>) => {
      if (p.category === "tts") ttsCalls.startModelDownload.push(p);
      else asrCalls.startModelDownload.push(p);
      return { ok: true };
    },
    updateSettings: async (p: Record<string, unknown>) => {
      asrCalls.updateSettings.push(p);
      return { ok: true };
    },
    listTtsLocalModels: async () => ({ models: TTS_MODELS }),
    getTtsLocalStatus: async () => ({
      engineInstalled: false,
      binaryPath: null,
      backend: "cpu",
      active: false,
      activeModelId: null,
      activeModelPath: null,
      version: "v0.7.3",
    }),
    downloadTtsLocalEngine: async () => ({ ok: true }),
    startTtsLocal: async (p: { modelId: string }) => {
      ttsCalls.startTtsLocal.push(p.modelId);
      return { ok: true };
    },
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { CloudSetupGuide, AsrSetupGuide, TtsUpgradeGuide } = await import("./voice-call-screen");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

async function renderGuide() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(
        QueryClientProvider,
        { client },
        createElement(CloudSetupGuide, { configured: false }),
      ),
    );
  });
  // 一拍给查询解析，一拍给渲染。
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return {
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

test("厂商列表非空时引导面板能渲染（曾经的崩溃条件）", async () => {
  const { cleanup } = await renderGuide();
  // 崩在渲染里的话这里根本到不了；顺带确认查询结果真的进了面板。
  expect(document.body.textContent ?? "").not.toBe("");
  await cleanup();
});

test("只列已启用的厂商，百炼排在最前", async () => {
  const { cleanup } = await renderGuide();
  const trigger = document.querySelector('[data-slot="select-trigger"]');
  expect(trigger).not.toBeNull();
  // 展开下拉，读出可选项的顺序。
  await act(async () => {
    (trigger as unknown as HTMLElement).click();
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  const items = [...document.querySelectorAll('[role="option"]')].map((el) =>
    (el.textContent ?? "").trim(),
  );
  expect(items).toEqual(["百炼", "自建中转"]);
  expect(items).not.toContain("没启动的厂商");
  await cleanup();
});
async function renderAsrGuide() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(createElement(QueryClientProvider, { client }, createElement(AsrSetupGuide, null)));
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return {
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

test("ASR 引导卡：两步结构 + 模型按「体积/推荐」通俗呈现", async () => {
  const { cleanup } = await renderAsrGuide();
  const text = document.body.textContent ?? "";
  // 引擎步骤与模型步骤都在。
  expect(text).toContain("第 1 步");
  expect(text).toContain("第 2 步");
  // 推荐款（turbo）排在最前并带推荐徽章；已装的 tiny 显示「已就绪」。
  expect(text).toContain("推荐");
  expect(text).toContain("已就绪");
  // 通俗描述进卡片（i18n zh 生效），而非技术描述。
  expect(text).toContain("通话首选");
  expect(text).not.toContain("约 39M 参数");
  await cleanup();
});

test("ASR 引导卡：点「下载」走模型下载 RPC（category=asr）", async () => {
  const { cleanup } = await renderAsrGuide();
  // 未安装的模型行带下载按钮（已安装的没有）；远程入口文案含「下载」二字，须精确匹配。
  const buttons = [...document.querySelectorAll("button")].filter(
    (b) => (b.textContent ?? "").trim() === "下载",
  );
  expect(buttons.length).toBe(1);
  await act(async () => {
    buttons[0]!.click();
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(asrCalls.startModelDownload.length).toBe(1);
  expect(asrCalls.startModelDownload[0]).toMatchObject({
    repo: "ggeraganov/whisper.cpp",
    fileName: "ggml-large-v3-turbo-q8_0.bin",
    category: "asr",
    source: "huggingface",
  });
  await cleanup();
});

test("ASR 引导卡：引擎未装时不自动写 ASR_MODEL（先装引擎再说）", async () => {
  const { cleanup } = await renderAsrGuide();
  expect(asrCalls.updateSettings.length).toBe(0);
  await cleanup();
});
async function renderTtsGuide(mode: "local" | "provider" | "edge") {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(QueryClientProvider, { client }, createElement(TtsUpgradeGuide, { mode })),
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return {
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

test("TTS 升级卡：三模式通俗对比 + 当前模式带徽章 + 两步安装结构", async () => {
  const { cleanup } = await renderTtsGuide("edge");
  const text = document.body.textContent ?? "";
  // 三种合成方式的通俗说明都在（技术差异前端可见）。
  expect(text).toContain("本地合成");
  expect(text).toContain("远程合成");
  expect(text).toContain("Edge 合成");
  expect(text).toContain("完全离线、免费、开口最快");
  expect(text).toContain("要联网但免密钥");
  // 当前模式（edge）带徽章。
  expect(text).toContain("当前");
  // 共用组件：两步结构与 ASR 卡一致。
  expect(text).toContain("第 1 步");
  expect(text).toContain("第 2 步");
  // 精选模型的大白话。
  expect(text).toContain("通话首选");
  expect(text).toContain("先试试手");
  await cleanup();
});

test("TTS 升级卡：点「下载」走模型下载 RPC（audio.cpp 仓库，category=tts）", async () => {
  const { cleanup } = await renderTtsGuide("edge");
  const buttons = [...document.querySelectorAll("button")].filter(
    (b) => (b.textContent ?? "").trim() === "下载",
  );
  // 两个精选模型都未安装 → 两个下载按钮。
  expect(buttons.length).toBe(2);
  await act(async () => {
    buttons[0]!.click();
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(ttsCalls.startModelDownload.length).toBe(1);
  expect(ttsCalls.startModelDownload[0]).toMatchObject({
    repo: "audio-cpp/audio.cpp-gguf",
    fileName: "Qwen3-TTS-12Hz-1.7B-CustomVoice-GGUF/qwen3-tts-12hz-1.7b-customvoice-q8_0.gguf",
    category: "tts",
    source: "huggingface",
  });
  await cleanup();
});

test("TTS 升级卡：引擎未装时不自动 startTtsLocal", async () => {
  const { cleanup } = await renderTtsGuide("provider");
  expect(ttsCalls.startTtsLocal.length).toBe(0);
  await cleanup();
});
