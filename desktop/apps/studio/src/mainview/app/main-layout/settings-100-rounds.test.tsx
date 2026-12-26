import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 100 轮模拟用户：一个长会话里连续切换设置分页、点控件、填输入框，
 * 每轮都校验 —— 不抛异常、不渲染出 i18n 裸 key、不出现 undefined/NaN/[object Object]、
 * 导航没有被点丢。用来抓"用久了才出"的状态累积 / 泄漏 / 竞态。
 *
 * 数据用正常形态（ok 模式），模拟的是真实用户而不是攻击性数据。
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
const { SettingsScreen } = await import("./settings");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

const DIRTY_RE = /\b(?:undefined|NaN|\[object Object\])\b/;
const I18N_KEY_RE =
  /\b(?:settings|kb|agent|skills|memory|models|gateway|market|usage|backup|proxy|common|ui|chat|voice|video|image|translate|prompt|automations|dashboard|terminal|menu|dialog|error)\.[a-zA-Z][a-zA-Z0-9]*(?:\.[a-zA-Z][a-zA-Z0-9]*)+\b/;

async function flush(times = 1) {
  for (let i = 0; i < times; i++) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

function navButtons(): HTMLElement[] {
  const nav = document.querySelector("nav[aria-label]");
  if (!nav) return [];
  return [...nav.querySelectorAll("button")] as HTMLElement[];
}

/** 页面内可点控件，排除「返回主界面」（点了会离开设置页，打断长会话）。 */
function pageControls(): HTMLElement[] {
  const all = [
    ...document.querySelectorAll('button, [role="tab"], [role="switch"], [data-slot="switch"]'),
  ] as HTMLElement[];
  return all.filter((el) => {
    if ((el as HTMLElement & { disabled?: boolean }).disabled) return false;
    if (el.closest("nav[aria-label]")) return false; // 导航项单独处理
    const text = el.textContent ?? "";
    return !text.includes("返回");
  });
}

test("100 轮模拟用户长会话：反复切页 + 点控件 + 输入，全程不崩、状态不坏", async () => {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(createElement(QueryClientProvider, { client }, createElement(SettingsScreen)));
  });
  await flush(2);

  const problems: string[] = [];
  const labels = navButtons().map((b) => b.textContent?.trim() ?? "");
  expect(labels.length).toBeGreaterThan(10);

  const ROUNDS = 100;
  let clicks = 0;
  let inputs = 0;

  for (let round = 0; round < ROUNDS; round++) {
    // 1) 轮换切到一个分页
    const label = labels[round % labels.length]!;
    const navBtn = navButtons().find((b) => (b.textContent?.trim() ?? "") === label);
    if (!navBtn) {
      problems.push(`第 ${round + 1} 轮：导航项「${label}」找不到（导航被点丢了？）`);
      break;
    }
    try {
      await act(async () => {
        navBtn.click();
      });
      await flush();
    } catch (err) {
      problems.push(`第 ${round + 1} 轮 切到「${label}」抛异常: ${String(err).slice(0, 160)}`);
      break;
    }

    // 2) 在当前页点几个控件
    const controls = pageControls().slice(0, 3);
    for (const el of controls) {
      try {
        await act(async () => {
          el.click();
        });
        clicks++;
      } catch (err) {
        problems.push(`第 ${round + 1} 轮 点控件抛异常: ${String(err).slice(0, 160)}`);
      }
    }
    await flush();

    // 3) 往输入框里打个字
    const inputsEls = [...document.querySelectorAll("input, textarea")] as Array<
      HTMLInputElement & HTMLTextAreaElement
    >;
    for (const input of inputsEls.slice(0, 1)) {
      try {
        await act(async () => {
          input.value = `第${round + 1}轮输入`;
          input.dispatchEvent(new Event("input", { bubbles: true }));
        });
        inputs++;
      } catch (err) {
        problems.push(`第 ${round + 1} 轮 输入抛异常: ${String(err).slice(0, 160)}`);
      }
    }
    await flush();

    // 4) 每轮体检
    const text = document.body.textContent ?? "";
    const d = text.match(DIRTY_RE);
    if (d) problems.push(`第 ${round + 1} 轮 渲染脏值: ${d[0]}`);
    const k = text.match(I18N_KEY_RE);
    if (k) problems.push(`第 ${round + 1} 轮 i18n 裸 key: ${k[0]}`);
    if (navButtons().length !== labels.length) {
      problems.push(
        `第 ${round + 1} 轮 导航项数量变了: ${navButtons().length} != ${labels.length}`,
      );
      break;
    }
  }

  // 跑完 100 轮导航必须还在
  expect(navButtons().length).toBe(labels.length);
  expect(problems).toEqual([]);
  expect(clicks).toBeGreaterThan(0);
  expect(inputs).toBeGreaterThan(0);

  await act(async () => {
    root.unmount();
  });
  container.remove();
  // 100 轮 + 每轮切页/点击/输入，远超 bun 默认 5s 单测上限，显式放宽。
}, 180_000);
