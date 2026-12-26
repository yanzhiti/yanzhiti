import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 模拟用户横扫主界面各页：把每个页面挂起来，点控件、填输入框，
 * 检查不崩 / 不漏 i18n 裸 key / 不出现 undefined·NaN·[object Object] / 且真的渲染出内容。
 *
 * RPC 用 Proxy 兜底（未知方法返回安全默认），这样"某页调了没 mock 的方法"不会直接被
 * 判成页面崩溃；真正的信号是渲染出的脏值与 act() 里抛出的异常。
 */

const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "location",
  "history",
  "localStorage",
  "sessionStorage",
  "HTMLElement",
  "HTMLDivElement",
  "HTMLButtonElement",
  "HTMLInputElement",
  "HTMLTextAreaElement",
  "HTMLSelectElement",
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

function magic(): unknown {
  const fn = function () {} as unknown as Record<string, unknown>;
  return new Proxy(fn, {
    get(_t, prop) {
      if (prop === Symbol.iterator) return function* () {};
      if (prop === "then") return undefined;
      if (prop === "length") return 0;
      if (prop === "map" || prop === "filter" || prop === "slice") return () => [];
      if (prop === "find" || prop === "some" || prop === "every") return () => undefined;
      if (prop === "toString") return () => "";
      if (prop === Symbol.toPrimitive) return () => 0;
      if (prop === "valueOf") return () => 0;
      if (typeof prop === "symbol") return undefined;
      return magic();
    },
    apply() {
      return magic();
    },
  });
}

const RESPONSE_DEFAULTS: Record<string, unknown> = {
  ok: true,
  settings: {},
  models: [],
  items: [],
  list: [],
  data: [],
  documents: [],
  skills: [],
  sessions: [],
  messages: [],
  providers: [],
  servers: [],
  backups: [],
  rows: [],
  entries: [],
  results: [],
  total: 0,
  hasMore: false,
  status: "stopped",
  system: { loadAvg: [0, 0, 0], totalMem: 16e9, freeMem: 8e9, disk: { total: 1e12, free: 5e11 } },
};
const fallbackResponse = new Proxy(RESPONSE_DEFAULTS, {
  get(t, prop) {
    if (prop in t) return t[prop as string];
    return magic();
  },
});

mock.module("@lib/rpc", () => {
  const explicit: Record<string, unknown> = {
    getSettings: async () => ({ settings: {} }),
    getServerStats: async () => ({
      sessionStartedAt: Date.now(),
      serverStartedAt: 0,
      prefillTokens: 0,
      generationTokens: 0,
      requests: 0,
      prefillTokensPerSec: 0,
      generationTokensPerSec: 0,
      activeModels: [],
      system: {
        loadAvg: [0, 0, 0],
        totalMem: 16e9,
        freeMem: 8e9,
        disk: { total: 1e12, free: 5e11 },
      },
      modelsSize: 0,
      gpus: [],
    }),
    getServerStatus: async () => ({ status: "stopped" as const }),
    listServedModels: async () => ({ models: [] }),
    updateSettings: async () => ({ settings: {} }),
  };
  return {
    rpcClient: new Proxy(explicit, {
      get(t, prop) {
        if (typeof prop !== "string") return undefined;
        if (prop in t) return t[prop];
        return async () => fallbackResponse;
      },
    }),
  };
});

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

const I18N_KEY_RE =
  /\b(?:settings|kb|agent|skills|memory|models|gateway|market|usage|backup|proxy|common|ui|chat|voice|video|image|translate|prompt|automations|dashboard|terminal|menu|dialog|error)\.[a-zA-Z][a-zA-Z0-9]*(?:\.[a-zA-Z][a-zA-Z0-9]*)+\b/;
const DIRTY_RE = /\b(?:undefined|NaN|\[object Object\])\b/;

async function flush(times = 2) {
  for (let i = 0; i < times; i++) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

/** 各页面组件：名字 → 动态导入 + 取导出。 */
const SCREENS: Array<{ name: string; load: () => Promise<unknown> }> = [
  {
    name: "DashboardScreen",
    load: async () => (await import("./dashboard-screen")).DashboardScreen,
  },
  { name: "ModelsScreen", load: async () => (await import("./models-screen")).ModelsScreen },
  { name: "MemoryScreen", load: async () => (await import("./memory-screen")).MemoryScreen },
  { name: "GatewayScreen", load: async () => (await import("./gateway-screen")).GatewayScreen },
  { name: "MarketScreen", load: async () => (await import("./market-screen")).MarketScreen },
  { name: "PromptScreen", load: async () => (await import("./prompt-screen")).PromptScreen },
  {
    name: "TranslateScreen",
    load: async () => (await import("./translate-screen")).TranslateScreen,
  },
  {
    name: "AutomationsScreen",
    load: async () => (await import("./automations-screen")).AutomationsScreen,
  },
  { name: "ImageScreen", load: async () => (await import("./image-screen")).ImageScreen },
  { name: "VideoScreen", load: async () => (await import("./video-screen")).VideoScreen },
  { name: "VoiceScreen", load: async () => (await import("./voice-screen")).VoiceScreen },
  {
    name: "LocalModelsScreen",
    load: async () => (await import("./local-models-screen")).LocalModelsScreen,
  },
  {
    name: "BenchmarkScreen",
    load: async () => (await import("./benchmark-screen")).BenchmarkScreen,
  },
  { name: "UsageScreen", load: async () => (await import("./usage-screen")).UsageScreen },
];

async function exerciseScreen(name: string, Comp: unknown): Promise<string[]> {
  const problems: string[] = [];
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  try {
    await act(async () => {
      root.render(createElement(QueryClientProvider, { client }, createElement(Comp as never)));
    });
    await flush();
  } catch (err) {
    problems.push(`[${name}] 挂载就抛异常: ${String(err).slice(0, 300)}`);
    return problems;
  }

  const initialText = document.body.textContent ?? "";
  if (initialText.trim().length === 0) problems.push(`[${name}] 渲染出空内容`);

  const keyHit = initialText.match(I18N_KEY_RE);
  if (keyHit) problems.push(`[${name}] i18n 裸 key: ${keyHit[0]}`);
  const dirtyHit = initialText.match(DIRTY_RE);
  if (dirtyHit) problems.push(`[${name}] 脏值: ${dirtyHit[0]}`);

  // 点控件
  const controls = (
    [...document.querySelectorAll('button, [role="tab"], [role="switch"]')] as HTMLElement[]
  )
    .filter((el) => !(el as HTMLElement & { disabled?: boolean }).disabled)
    .slice(0, 8);
  for (const el of controls) {
    try {
      await act(async () => {
        el.click();
      });
    } catch (err) {
      problems.push(`[${name}] 点 ${el.tagName} 抛异常: ${String(err).slice(0, 200)}`);
    }
  }
  await flush();

  // 填输入框
  const inputs = [...document.querySelectorAll("input, textarea")] as Array<
    HTMLInputElement & HTMLTextAreaElement
  >;
  for (const input of inputs.slice(0, 3)) {
    try {
      await act(async () => {
        input.value = "模拟用户输入";
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
    } catch (err) {
      problems.push(`[${name}] 输入抛异常: ${String(err).slice(0, 200)}`);
    }
  }
  await flush();

  const afterText = document.body.textContent ?? "";
  const afterDirty = afterText.match(DIRTY_RE);
  if (afterDirty) problems.push(`[${name}] 交互后脏值: ${afterDirty[0]}`);
  const afterKey = afterText.match(I18N_KEY_RE);
  if (afterKey) problems.push(`[${name}] 交互后 i18n 裸 key: ${afterKey[0]}`);

  return problems;
}

test("模拟用户横扫各主页面：每页都挂得起、点得动、不漏脏值", async () => {
  const allProblems: string[] = [];
  for (const screen of SCREENS) {
    let Comp: unknown;
    try {
      Comp = await screen.load();
    } catch (err) {
      allProblems.push(`[${screen.name}] 导入失败: ${String(err).slice(0, 200)}`);
      continue;
    }
    allProblems.push(...(await exerciseScreen(screen.name, Comp)));
    // 每页跑完清干净，避免互相污染
    document.body.innerHTML = "";
  }
  expect(allProblems).toEqual([]);
  // 14 个页面逐个挂载 + 交互，远超 bun 默认 5s 单测上限，显式放宽。
}, 180_000);
