import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * macOS 上灵动岛整体隐藏：设置页导航不能露出入口，深链也不能把界面切过去。
 * Windows / 未知平台保持原样。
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
  get(target, prop) {
    if (prop in target) return target[prop as string];
    return magic();
  },
});

let currentPlatform: string | undefined = "darwin";
mock.module("@lib/rpc", () => {
  const explicit: Record<string, unknown> = {
    getSettings: async () => ({ settings: {}, platform: currentPlatform }),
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
    getServerStatus: async () => ({ status: "stopped" }),
    updateSettings: async () => ({ ok: true }),
  };
  return {
    rpcClient: new Proxy(explicit, {
      get(target, prop) {
        if (typeof prop === "string" && prop in target) return target[prop];
        return async () => fallbackResponse;
      },
    }),
  };
});

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { SettingsScreen } = await import("./settings");
const { useRouter } = await import("@stores/router");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

async function renderSettings() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => {
    root.render(createElement(QueryClientProvider, { client }, createElement(SettingsScreen)));
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return {
    navText: () => document.querySelector("nav")?.textContent ?? "",
    bodyText: () => container.textContent ?? "",
    unmount: async () => {
      await act(async () => root.unmount());
      container.remove();
    },
  };
}

test("macOS 设置页没有灵动岛入口，深链也不能打开灵动岛界面", async () => {
  currentPlatform = "darwin";
  useRouter.getState().setRoute({ path: "settings", tab: "island" });
  const view = await renderSettings();

  expect(view.navText()).not.toContain("灵动岛");
  expect(view.bodyText()).not.toContain("灵动岛");
  await view.unmount();
});

test("非 macOS 设置页仍保留灵动岛入口", async () => {
  currentPlatform = "win32";
  useRouter.getState().setRoute({ path: "settings", tab: "stats" });
  const view = await renderSettings();

  expect(view.navText()).toContain("灵动岛");
  await view.unmount();
});
