import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 回归测试：知识库设置页选「不使用」模型不再把页面打崩。
 *
 * 背景（1000 轮模拟用户测试抓到）：Radix Select 的隐藏原生 select
 * （SelectBubbleInput）在值变化时派发 change 事件，happy-dom 下
 * event.target.value 是 null 而非 ""，KbModelSelect 把它原样透出，
 * 表单 state 收到 null，渲染时 form.embeddingModel.trim() 抛
 * "null is not an object" 整页崩溃。修复：KbModelSelect 把 null/undefined
 * 与 NO_MODEL 一并收敛为空串。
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
{
  const ElProto = (globalThis as unknown as { Element?: { prototype: Record<string, unknown> } })
    .Element?.prototype;
  if (ElProto) {
    if (typeof ElProto.hasPointerCapture !== "function") {
      ElProto.hasPointerCapture = () => false;
      ElProto.setPointerCapture = () => {};
      ElProto.releasePointerCapture = () => {};
    }
    if (typeof ElProto.scrollIntoView !== "function") ElProto.scrollIntoView = () => {};
  }
}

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
mock.module("@lib/rpc", () => ({
  rpcClient: new Proxy(
    {
      getSettings: async () => ({ settings: {} }),
      updateSettings: async () => ({ settings: {} }),
    } as Record<string, unknown>,
    {
      get(t, prop) {
        if (typeof prop !== "string") return undefined;
        if (prop in t) return t[prop as string];
        return async () => fallbackResponse;
      },
    },
  ),
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { KbSettingsTab } = await import("./kb/settings-tab");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

const FAKE_KB = {
  id: 1,
  name: "模拟知识库",
  description: "regression",
  embeddingModel: "text-embedding-3-small",
  embeddingBase: "https://api.example.com/v1",
  embeddingApiKey: "sk-fake",
  embeddingDim: 1536,
  rerankModel: "BAAI/bge-reranker-v2-m3",
  rerankBase: "https://api.example.com/v1",
  rerankApiKey: "sk-fake",
  chunkSize: 512,
  chunkOverlap: 64,
  topK: 8,
  minScore: 0.2,
  expandNeighbors: true,
  mcpExposed: false,
  docCount: 3,
  chunkCount: 120,
  embeddedCount: 100,
  createdAt: 1728000000000,
  updatedAt: 1728000000000,
};

async function flush(times = 3) {
  for (let i = 0; i < times; i++) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

async function mountKbSettings() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(
        QueryClientProvider,
        { client },
        createElement(KbSettingsTab as never, { kb: FAKE_KB } as never),
      ),
    );
  });
  await flush();
  return {
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
      document.body.innerHTML = "";
    },
  };
}

test("回归：嵌入/重排模型选「不使用」不再抛 null is not an object（form.embeddingModel.trim）", async () => {
  const { cleanup } = await mountKbSettings();
  const problems: string[] = [];

  // 两个模型选择器（嵌入 / 重排）各走一遍：点开 → 点第一个 option（「不使用」）
  const comboboxes = [...document.querySelectorAll('[role="combobox"]')] as HTMLElement[];
  expect(comboboxes.length).toBeGreaterThanOrEqual(2);
  for (const combo of comboboxes) {
    try {
      await act(async () => {
        combo.click();
      });
      await flush(1);
      const options = [...document.querySelectorAll('[role="option"]')] as HTMLElement[];
      const first = options[0];
      expect(first).toBeDefined();
      if (!first) continue;
      await act(async () => {
        first.click();
      });
      await flush(2);
      // 选完之后页面必须还活着：保存按钮仍在，且正文没有脏值
      const text = document.body.textContent ?? "";
      if (!text.trim()) problems.push("选「不使用」后页面渲染为空");
      if (/\bundefined\b/.test(text)) problems.push("选「不使用」后界面出现 undefined");
    } catch (err) {
      problems.push(`选「不使用」抛异常: ${err instanceof Error ? err.stack : String(err)}`);
    }
  }

  await cleanup();
  expect(problems).toEqual([]);
}, 60_000);
