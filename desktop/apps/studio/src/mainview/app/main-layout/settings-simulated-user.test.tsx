import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 模拟用户跑设置页：遍历每一个导航项，在每一页里点按钮 / 填输入 / 拨开关，
 * 检查三件事 —— 不崩、不漏 i18n 裸 key、界面上不出现 undefined / NaN / [object Object]。
 *
 * 说明两点：
 *   1. DOM 与 rpc mock 沿用 settings.test.tsx 那份（已在用），未知 RPC 方法走 Proxy 兜底，
 *      避免"某个分页调了个没 mock 的方法"被误判成分页崩溃；
 *   2. 真正的缺陷信号是：act() 里抛异常、渲染出 i18n key 原文、渲染出 undefined/NaN。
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

/** 递归"安全值"：既能当空数组用（length/map/迭代），也能继续取属性，避免 undefined.map() 崩。 */
function magic(): unknown {
  const fn = function () {} as unknown as Record<string, unknown>;
  return new Proxy(fn, {
    get(_t, prop) {
      if (prop === Symbol.iterator) return function* () {};
      if (prop === "then") return undefined; // 不被当成 promise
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

/** 未知 RPC 方法的兜底响应：常见集合给空数组，其余继续安全取值。 */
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
  system: { loadAvg: [0, 0, 0], totalMem: 16e9, freeMem: 8e9, disk: { total: 1e12, free: 5e11 } },
};
const fallbackResponse = new Proxy(RESPONSE_DEFAULTS, {
  get(t, prop) {
    if (prop in t) return t[prop as string];
    return magic();
  },
});

const settingsPatches: Record<string, string>[] = [];
const calledMethods = new Set<string>();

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
    updateSettings: async ({ settings }: { settings: Record<string, string> }) => {
      settingsPatches.push(settings);
      return { settings: {} };
    },
    getProxyStatus: async () => ({
      mode: "system" as const,
      url: "",
      source: "none" as const,
      allowLocalNetwork: true,
      systemUrl: "",
      pacUrl: null,
      exceptions: [],
    }),
    testProxy: async () => ({ ok: true, url: "", source: "none" }),
  };
  // 未知方法兜底，同时记下被调用过的名字（排查"到底哪个方法没 mock"用）。
  const rpcClient = new Proxy(explicit, {
    get(t, prop) {
      if (typeof prop !== "string") return undefined;
      if (prop in t) return t[prop];
      return async (..._args: unknown[]) => {
        calledMethods.add(prop);
        return fallbackResponse;
      };
    },
  });
  return { rpcClient };
});

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { SettingsScreen } = await import("./settings");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

/** 看起来像未翻译的 i18n key：`settings.proxy.title` 这类点分段。 */
const I18N_KEY_RE =
  /\b(?:settings|kb|agent|skills|memory|models|gateway|market|usage|backup|proxy|common|ui|chat|voice|video|image|translate|prompt|automations|dashboard|terminal|menu|dialog|error)\.[a-zA-Z][a-zA-Z0-9]*(?:\.[a-zA-Z][a-zA-Z0-9]*)+\b/;
/** 界面上不该出现的脏值。 */
const DIRTY_RE = /\b(?:undefined|NaN|\[object Object\])\b/;

async function flush(times = 2) {
  for (let i = 0; i < times; i++) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

async function mountSettings() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(createElement(QueryClientProvider, { client }, createElement(SettingsScreen)));
  });
  await flush();
  return {
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

function navButtons(): HTMLElement[] {
  const nav = document.querySelector("nav[aria-label]");
  if (!nav) return [];
  return [...nav.querySelectorAll("button")] as HTMLElement[];
}

/** 当前页可点的控件（按钮 / 开关 / 输入）。 */
function interactiveElements(): HTMLElement[] {
  const sel =
    'button, [data-slot="switch"], input, textarea, select, [role="switch"], [role="tab"]';
  return [...document.querySelectorAll(sel)].filter((el) => {
    const e = el as HTMLElement & { disabled?: boolean };
    return !e.disabled;
  }) as HTMLElement[];
}

test("模拟用户遍历设置全部导航项：每页都渲染得出来，且没有 i18n 裸 key / undefined 泄漏", async () => {
  const { cleanup } = await mountSettings();
  const labels = navButtons().map((b) => b.textContent?.trim() ?? "");
  expect(labels.length).toBeGreaterThan(10);

  const problems: string[] = [];

  for (const label of labels) {
    // 回到导航，点目标项
    const nav = navButtons().find((b) => (b.textContent?.trim() ?? "") === label);
    if (!nav) {
      problems.push(`[${label}] 导航项点不到（可能被上一页卸载）`);
      continue;
    }
    try {
      await act(async () => {
        nav.click();
      });
      await flush();
    } catch (err) {
      problems.push(`[${label}] 点击导航抛异常: ${String(err)}`);
      continue;
    }

    const text = document.body.textContent ?? "";
    const keyHit = text.match(I18N_KEY_RE);
    if (keyHit) problems.push(`[${label}] 渲染出 i18n 裸 key: ${keyHit[0]}`);
    const dirtyHit = text.match(DIRTY_RE);
    if (dirtyHit) problems.push(`[${label}] 渲染出脏值: ${dirtyHit[0]}`);

    // 在当前页随机点几个控件（受控，最多 8 个），确认点下去不崩
    const targets = interactiveElements().slice(0, 8);
    for (const el of targets) {
      try {
        await act(async () => {
          el.click();
        });
      } catch (err) {
        problems.push(`[${label}] 点击控件 ${el.tagName} 抛异常: ${String(err)}`);
      }
    }
    await flush();
  }

  expect(problems).toEqual([]);
  await cleanup();
  // 遍历全部导航项 + 每页点击/输入，远超 bun 默认 5s 单测上限，显式放宽。
}, 180_000);

test("模拟用户在搜索/输入框里打字：输入不受控组件不会崩", async () => {
  const { cleanup } = await mountSettings();
  const problems: string[] = [];
  const labels = navButtons().map((b) => b.textContent?.trim() ?? "");

  for (const label of labels) {
    const nav = navButtons().find((b) => (b.textContent?.trim() ?? "") === label);
    if (!nav) continue;
    try {
      await act(async () => {
        nav.click();
      });
      await flush();
      const inputs = [...document.querySelectorAll("input, textarea")] as Array<
        HTMLInputElement & HTMLTextAreaElement
      >;
      for (const input of inputs.slice(0, 4)) {
        if (input.type === "file") continue;
        // 模拟真实输入：改 value 再派发 input 事件
        await act(async () => {
          input.value = "测试输入 test-输入";
          input.dispatchEvent(new Event("input", { bubbles: true }));
        });
      }
      await flush();
      const text = document.body.textContent ?? "";
      const dirtyHit = text.match(DIRTY_RE);
      if (dirtyHit) problems.push(`[${label}] 输入后渲染出脏值: ${dirtyHit[0]}`);
    } catch (err) {
      problems.push(`[${label}] 输入时抛异常: ${String(err)}`);
    }
  }

  expect(problems).toEqual([]);
  await cleanup();
  // 遍历全部导航项 + 每页点击/输入，远超 bun 默认 5s 单测上限，显式放宽。
}, 180_000);
