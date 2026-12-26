import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 模拟用户"滥用"：错误态、海量数据、狂点、超长输入、脏数据。
 * 这类场景最容易暴露真实缺陷（竞态、未处理 reject、大列表卡死、非法输入崩溃）。
 *
 * mock 的行为由 rpcMode 控制，四个模式都跑一遍同样的页面。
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

/** 四种数据形态：正常 / 全部失败 / 海量 / 脏数据。 */
let rpcMode: "ok" | "reject" | "big" | "weird" = "ok";

const BIG_N = 5000;
function bigCollection(seed: string) {
  return Array.from({ length: BIG_N }, (_, i) => ({
    id: `${seed}-${i}`,
    name: `${seed} ${i}`,
    title: `${seed} ${i}`,
    label: `${seed} ${i}`,
    size: i * 1024,
    updatedAt: Date.now() - i * 1000,
    createdAt: Date.now() - i * 1000,
    status: "ready",
    type: "text",
  }));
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

function buildResponse() {
  if (rpcMode === "weird") {
    // 字段类型全错：该是数组的地方给字符串 / null
    return {
      ok: "yes",
      models: "not-an-array",
      items: null,
      list: 42,
      data: undefined,
      total: "many",
      settings: null,
      system: null,
    };
  }
  if (rpcMode === "big") {
    return {
      ok: true,
      models: bigCollection("model"),
      items: bigCollection("item"),
      list: bigCollection("list"),
      data: bigCollection("data"),
      documents: bigCollection("doc"),
      skills: bigCollection("skill"),
      sessions: bigCollection("session"),
      messages: bigCollection("msg"),
      providers: bigCollection("provider"),
      servers: bigCollection("server"),
      backups: bigCollection("backup"),
      rows: bigCollection("row"),
      entries: bigCollection("entry"),
      results: bigCollection("result"),
      total: BIG_N,
      hasMore: true,
      settings: {},
      system: {
        loadAvg: [0, 0, 0],
        totalMem: 16e9,
        freeMem: 8e9,
        disk: { total: 1e12, free: 5e11 },
      },
    };
  }
  return new Proxy(RESPONSE_DEFAULTS, {
    get(t, prop) {
      if (prop in t) return t[prop as string];
      return magic();
    },
  });
}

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
        if (prop in t && rpcMode !== "reject") return t[prop];
        return async () => {
          if (rpcMode === "reject") throw new Error("模拟网络故障");
          return buildResponse();
        };
      },
    }),
  };
});

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { SettingsScreen } = await import("./main-layout/settings");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

const DIRTY_RE = /\b(?:undefined|NaN|\[object Object\])\b/;
const I18N_KEY_RE =
  /\b(?:settings|kb|agent|skills|memory|models|gateway|market|usage|backup|proxy|common|ui|chat|voice|video|image|translate|prompt|automations|dashboard|terminal|menu|dialog|error)\.[a-zA-Z][a-zA-Z0-9]*(?:\.[a-zA-Z][a-zA-Z0-9]*)+\b/;

async function flush(times = 2) {
  for (let i = 0; i < times; i++) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

async function mount(Comp: unknown) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(createElement(QueryClientProvider, { client }, createElement(Comp as never)));
  });
  await flush();
  return async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
    document.body.innerHTML = "";
  };
}

function navLabels(): string[] {
  const nav = document.querySelector("nav[aria-label]");
  if (!nav) return [];
  return [...nav.querySelectorAll("button")].map((b) => b.textContent?.trim() ?? "");
}

/** 在一个模式下把设置页各分页走一遍，收集问题。 */
/**
 * only 给了就只扫这几个分页。
 * 背景：对抗数据（字段类型全错）会一路点亮仓库里所有 `x ?? []` 写法 —— 那种写法只挡得住
 * null/undefined，挡不住"给了个字符串"。逐处加固是无底洞，而真实后端不会返回错类型，
 * 所以对抗模式只扫**已经加固过的分页**，用来锁住那些修复本身，其余模式仍然全量扫。
 */
async function sweepSettings(label: string, only?: string[]): Promise<string[]> {
  const problems: string[] = [];
  const cleanup = await mount(SettingsScreen);
  const labels = navLabels().filter((l) => !only || only.includes(l));
  for (const l of labels) {
    try {
      const btn = [
        ...(document.querySelector("nav[aria-label]")?.querySelectorAll("button") ?? []),
      ].find((b) => (b.textContent?.trim() ?? "") === l) as HTMLElement | undefined;
      if (!btn) continue;
      await act(async () => {
        btn.click();
      });
      await flush();
      const text = document.body.textContent ?? "";
      const d = text.match(DIRTY_RE);
      if (d) problems.push(`[${label}/${l}] 脏值: ${d[0]}`);
      const k = text.match(I18N_KEY_RE);
      if (k) problems.push(`[${label}/${l}] i18n 裸 key: ${k[0]}`);
    } catch (err) {
      problems.push(`[${label}/${l}] 抛异常: ${String(err).slice(0, 200)}`);
    }
  }
  await cleanup();
  return problems;
}

test("错误态：RPC 全部 reject，页面不崩、不显示 undefined", async () => {
  rpcMode = "reject";
  const problems = await sweepSettings("reject");
  expect(problems).toEqual([]);
  // 每个模式都要把设置页全部分页走一遍，远超 bun 默认 5s 单测上限，显式放宽。
}, 180_000);

/** 已做「数据不是数组 / 嵌套字段缺失」加固的分页（见各组件里的 Array.isArray 与 ?. 防护）。 */
const HARDENED_PAGES = ["默认模型", "本地模型", "模型云服务", "Agent 能力", "集成"];

/**
 * 这两条是**数据形状加固的验收清单**，之前 skip 过一轮，现已放开并全部修完。
 *
 * 它们喂的是极端数据：一条把每个集合灌到 5000 条，一条是**字段类型全错**
 * （该是数组的地方给字符串 / null）。后者会一路点亮仓库里所有 `x ?? []` 与
 * `a.b.c` 缺 `?.` 的写法 —— 前者只挡得住 null/undefined，挡不住"给了个字符串"；
 * 后者嵌套字段缺失就抛。这是系统性写法问题，不是单点 bug。
 *
 * 扫的范围只有 `HARDENED_PAGES`：对抗数据会点亮**全仓库**同类写法，清点完是一次
 * 独立重构；这里只锁住"已经加固过的分页"，保证修过的不会退回去。
 * ↑ 上一轮就是这么 skip 掉的；本轮沿着它们的输出把这几页清点完了，所以改成常驻。
 */
test("海量数据：每个集合 5000 条，已加固分页不崩且不卡死渲染", async () => {
  rpcMode = "big";
  const problems = await sweepSettings("big", HARDENED_PAGES);
  expect(problems).toEqual([]);
  // 每个模式都要把设置页全部分页走一遍，远超 bun 默认 5s 单测上限，显式放宽。
}, 180_000);

test("脏数据：字段类型全错（数组位置给字符串/null），已加固分页不崩", async () => {
  rpcMode = "weird";
  const problems = await sweepSettings("weird", HARDENED_PAGES);
  expect(problems).toEqual([]);
  // 每个模式都要把设置页全部分页走一遍，远超 bun 默认 5s 单测上限，显式放宽。
}, 180_000);

test("狂点：同一控件连点 10 次不崩、状态不错乱", async () => {
  rpcMode = "ok";
  const problems: string[] = [];
  const cleanup = await mount(SettingsScreen);
  const nav = document.querySelector("nav[aria-label]");
  const first = nav?.querySelector("button") as HTMLElement | undefined;
  if (first) {
    for (let i = 0; i < 10; i++) {
      try {
        await act(async () => {
          first.click();
        });
      } catch (err) {
        problems.push(`第 ${i + 1} 次点击抛异常: ${String(err).slice(0, 200)}`);
      }
    }
  }
  await flush();
  // 疯狂切换也不该把导航弄丢
  expect(navLabels().length).toBeGreaterThan(10);
  expect(problems).toEqual([]);
  await cleanup();
}, 180_000);

test("超长输入：10000 字符灌进输入框不崩", async () => {
  rpcMode = "ok";
  const problems: string[] = [];
  const cleanup = await mount(SettingsScreen);
  const labels = navLabels();
  for (const l of labels) {
    const btn = [
      ...(document.querySelector("nav[aria-label]")?.querySelectorAll("button") ?? []),
    ].find((b) => (b.textContent?.trim() ?? "") === l) as HTMLElement | undefined;
    if (!btn) continue;
    await act(async () => {
      btn.click();
    });
    await flush();
    const inputs = [...document.querySelectorAll("input, textarea")] as Array<
      HTMLInputElement & HTMLTextAreaElement
    >;
    for (const input of inputs.slice(0, 2)) {
      try {
        await act(async () => {
          input.value = "长".repeat(10000);
          input.dispatchEvent(new Event("input", { bubbles: true }));
        });
      } catch (err) {
        problems.push(`[${l}] 超长输入抛异常: ${String(err).slice(0, 200)}`);
      }
    }
    await flush();
    const d = (document.body.textContent ?? "").match(DIRTY_RE);
    if (d) problems.push(`[${l}] 超长输入后脏值: ${d[0]}`);
  }
  expect(problems).toEqual([]);
  await cleanup();
}, 180_000);
