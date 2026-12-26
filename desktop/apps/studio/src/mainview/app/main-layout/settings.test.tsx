import { afterAll, afterEach, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 设置导航的回归测试。
 *
 * 两件事：
 *   1. 「偏好 → 通用」这一页在加进代理设置时**整页被删过一次**，页里的设置没跟着丢
 *      （更新通道 / 自动检查更新在「关于」页，启动时自动拉起推理服务搬到了服务器概览页）。
 *      现在它回来了 —— 承载代理设置 —— 这里锁住导航条目与点进去能渲染出代理卡；
 *   2. 概览页上那条自启动开关仍能改到设置。
 *
 * happy-dom 提供真实 DOM（Radix 的 Switch 需要），afterAll 还原全局。
 * 断言失败会让用例提前退出、cleanup() 不被调用，因此挂载容器的卸载由
 * afterEach 无条件兜底；renderSettings 还会在挂载前清残留并校验「页面上只有
 * 一个设置页根」，避免残留 DOM 让后续用例的全局选择器抓错元素（fail-closed）。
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

/** 每次 updateSettings 的补丁，用来确认开关真的写到了 AUTO_START_SERVER。 */
const settingsPatches: Record<string, string>[] = [];

mock.module("@lib/rpc", () => ({
  rpcClient: {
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
    cloudProviderList: async () => ({ providers: [] }),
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
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { SettingsScreen, TAB_DEFS, TAB_GROUPS, ADMIN_TABS } = await import("./settings");
const { useVipStore } = await import("@stores/vip");
const { useRouter } = await import("@stores/router");
const { translate } = await import("../../../shared/i18n");

const zh = (key: string) => translate("zh", key);

/**
 * 导航期望清单的单一事实来源：顺序与分组直接取自 TAB_GROUPS，标签取自 TAB_DEFS。
 * 产品新增/移除普通页面时测试自动跟随，不再把完整清单抄成易过期的快照；
 * 仍能抓住权限过滤失效、渲染漏项、i18n 未翻译、分组顺序错乱这些真实缺陷。
 */
const navLabelsFor = (unlocked: boolean) =>
  TAB_GROUPS.flatMap((group) => group.tabs)
    .filter((tab) => unlocked || !ADMIN_TABS.includes(tab))
    .map((tab) => zh(TAB_DEFS[tab].labelKey));

/** 独立不变量：专业分区的中文标签写死在测试里，不随配置漂移。 */
const ADMIN_LABELS = [
  zh("settings.gateway"),
  zh("settings.integrations"),
  zh("settings.mcp.title"),
  zh("settings.agentCaps.title"),
  zh("settings.cli.title"),
];

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

type MountedSettings = { root: ReturnType<typeof createRoot>; container: HTMLElement };
const ROOT_ATTR = "data-wb-settings-root";
const mounted = new Set<MountedSettings>();

async function unmountAllSettings() {
  for (const entry of mounted) {
    await act(async () => {
      entry.root.unmount();
    });
    entry.container.remove();
  }
  mounted.clear();
}

// 用例断言失败时不会走到自己的 cleanup()，残留容器会让后续用例的
// document.querySelector 抓到上一个页面的元素 —— 这里无条件兜底。
afterEach(async () => {
  await unmountAllSettings();
});

async function renderSettings() {
  await unmountAllSettings();
  const container = document.createElement("div");
  container.setAttribute(ROOT_ATTR, "");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  const entry: MountedSettings = { root, container };
  mounted.add(entry);
  await act(async () => {
    root.render(createElement(QueryClientProvider, { client }, createElement(SettingsScreen)));
  });
  // 一拍给查询解析，一拍给渲染。
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  // fail-closed：页面上必须只有一个设置页根，否则全局选择器就不再可信。
  expect(document.querySelectorAll(`[${ROOT_ATTR}]`)).toHaveLength(1);
  return {
    text: document.body.textContent ?? "",
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
      mounted.delete(entry);
    },
  };
}

test("设置导航（普通用户）：专业分区对未解锁隐藏，深链依赖的页面保留", async () => {
  useVipStore.setState({ activated: false });
  const { text, cleanup } = await renderSettings();
  const nav = document.querySelector("nav[aria-label]");
  expect(nav).not.toBeNull();
  const labels = [...nav!.querySelectorAll("button")].map((b) => b.textContent?.trim());
  // 清单跟随导航配置；新增普通页面（如「用量管理」）不再让测试误报。
  expect(labels).toEqual(navLabelsFor(false));
  // ADMIN 专属分区（网关 / 集成 / MCP / Agent 能力 / 命令行）不出现，也不露出分组标题。
  for (const label of ADMIN_LABELS) {
    expect(labels).not.toContain(label);
    expect(text).not.toContain(label);
  }
  // 外部深链依赖的页面不能被「精简导航」误删（错误兜底 / 状态胶囊 / 模型选择器）。
  for (const label of [zh("settings.server"), zh("settings.console.title"), zh("settings.store")]) {
    expect(labels).toContain(label);
  }
  // 删掉的页面没有留下把 i18n key 原样渲染出来的残留。
  expect(text).not.toContain("settings.prefs.");
  await cleanup();
});

test("两个「控制台」入口不能重名：数字员工控制台 ≠ 模型服务与日志", async () => {
  useVipStore.setState({ activated: false });
  const { cleanup } = await renderSettings();
  const nav = document.querySelector("nav[aria-label]");
  expect(nav).not.toBeNull();
  const labels = [...nav!.querySelectorAll("button")].map((b) => b.textContent?.trim());

  // 设置导航内任何两项都不能撞名（fail-closed：撞名会让用户分不清进的是哪个台）。
  expect(new Set(labels).size).toBe(labels.length);
  // 推理服务控制台必须用独立名字，不能退回主导航的「数字员工控制台」。
  expect(labels).toContain(zh("settings.console.title"));
  expect(labels).not.toContain(zh("apps.console"));
  await cleanup();
  useVipStore.setState({ activated: false });
});

test("设置导航（开发者模式解锁）：专业分区全部回来", async () => {
  useVipStore.setState({ activated: true });
  const { cleanup } = await renderSettings();
  const nav = document.querySelector("nav[aria-label]");
  const labels = [...nav!.querySelectorAll("button")].map((b) => b.textContent?.trim());
  expect(labels).toEqual(navLabelsFor(true));
  // 独立不变量：即便有人误把专业项从 ADMIN_TABS 里移除，这条仍会失败。
  for (const label of ADMIN_LABELS) {
    expect(labels).toContain(label);
  }
  // 两态差集必须恰好是专业分区：新增普通页面会同时出现在两边，不破坏这条规则。
  expect(labels.filter((label) => !navLabelsFor(false).includes(label))).toEqual(ADMIN_LABELS);
  await cleanup();
  useVipStore.setState({ activated: false });
});

test("设置页必须有「返回主界面」出口：点一下路由回到 index（Agent 主界面）", async () => {
  // 进入设置前在聊天页，确保「返回」能真正改变路由、而不是空操作。
  useRouter.setState({ route: { path: "chat" } });
  const { cleanup } = await renderSettings();
  const back = [...document.querySelectorAll("button")].find((b) =>
    (b.textContent ?? "").includes(zh("settings.back")),
  );
  expect(back).toBeDefined();
  expect(useRouter.getState().route.path).toBe("chat"); // 进入设置前的路由
  await act(async () => {
    (back as unknown as HTMLElement).click();
  });
  expect(useRouter.getState().route.path).toBe("index"); // 回到主界面
  await cleanup();
});

test("重复深链同一 tab 也要生效：「默认模型」卡片连点「配置云厂商」不能死在原地", async () => {
  // 回归场景：默认模型 → 配置云厂商（深链 network，生效）→ 左侧点回「默认模型」
  // → 再点「配置云厂商」。route 的 tab 字符串没变过，深链 effect 若只依赖
  // tab 字符串就不会重跑，按钮就「点了没反应」。
  useRouter.setState({ route: { path: "settings" } });
  const { cleanup } = await renderSettings();
  const navButtons = () => [...document.querySelectorAll("nav[aria-label] button")];
  const activeTabLabel = () =>
    navButtons()
      .find((b) => (b.className ?? "").includes("bg-primary/10"))
      ?.textContent?.trim();
  expect(activeTabLabel()).toBe(zh("settings.dashboard")); // 初始停在概览
  // 第一次点「配置云厂商」：深链到「模型云服务」，生效。
  await act(async () => {
    useRouter.getState().setRoute({ path: "settings", tab: "network" });
  });
  expect(activeTabLabel()).toBe(zh("settings.server"));
  // 用户在左侧导航点回「默认模型」：activeTab 变了，但 route 仍带着 tab: network。
  await act(async () => {
    const defaults = navButtons().find((b) =>
      (b.textContent ?? "").includes(zh("settings.defaults")),
    );
    (defaults as unknown as HTMLElement).click();
  });
  expect(activeTabLabel()).toBe(zh("settings.defaults"));
  // 再点一次「配置云厂商」（一模一样的深链）：必须照样切回「模型云服务」。
  await act(async () => {
    useRouter.getState().setRoute({ path: "settings", tab: "network" });
  });
  expect(activeTabLabel()).toBe(zh("settings.server"));
  await cleanup();
  // 还原路由：别把 tab: network 带进后面的用例（挂载深链会把它们带到云服务页）。
  useRouter.setState({ route: { path: "chat" } });
});

test("点「通用」进得去代理卡：普通用户无采样明细，开发者模式解锁后采样 4 行都在", async () => {
  useVipStore.setState({ activated: false });
  const plain = await renderSettings();
  const nav = document.querySelector("nav[aria-label]");
  const general = [...nav!.querySelectorAll("button")].find(
    (b) => b.textContent?.trim() === "通用",
  );
  expect(general).not.toBeUndefined();
  await act(async () => {
    (general as unknown as HTMLElement).click();
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  const plainText = document.body.textContent ?? "";
  expect(plainText).toContain(zh("settings.proxy.title"));
  expect(plainText).toContain(zh("settings.proxy.allowLocalNetwork"));
  expect(document.querySelectorAll('[data-slot="proxy-sample"]')).toHaveLength(0);
  await plain.cleanup();

  // 开发者视角：采样明细展开。
  useVipStore.setState({ activated: true });
  const admin = await renderSettings();
  const general2 = [...document.querySelectorAll("nav[aria-label] button")].find(
    (b) => b.textContent?.trim() === "通用",
  );
  await act(async () => {
    (general2 as unknown as HTMLElement).click();
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(document.querySelectorAll('[data-slot="proxy-sample"]')).toHaveLength(4);
  await admin.cleanup();
  useVipStore.setState({ activated: false });
});

test("自启动开关落在概览页：默认开启，关掉后写入 AUTO_START_SERVER=0", async () => {
  settingsPatches.length = 0;
  const { text, cleanup } = await renderSettings();
  expect(text).toContain(zh("settings.autoStart"));

  // 按 aria-label 精确定位：页面上不止一个 Switch，「第一个」可能是别的开关。
  const autoStartLabel = zh("settings.autoStart");
  const toggle = [...document.querySelectorAll('[data-slot="switch"]')].find(
    (s) => s.getAttribute("aria-label") === autoStartLabel,
  );
  expect(toggle).toBeDefined();
  expect(toggle!.getAttribute("aria-checked")).toBe("true"); // 未设置过 = 默认 "1"

  await act(async () => {
    (toggle as unknown as HTMLElement).click();
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(settingsPatches).toEqual([{ AUTO_START_SERVER: "0" }]);
  await cleanup();
});

test("原「性能」页的参数在本地模型页都有入口（删页面不丢设置）", async () => {
  const { PARAM_FIELDS, PIPELINE_FIELDS } = await import("../local-models-screen");
  const keys = new Set([
    ...Object.values(PARAM_FIELDS)
      .flat()
      .map((f) => f.key),
    ...PIPELINE_FIELDS.map((f) => f.key),
    // KV 缓存只留一个控件，改 K 时同时写 V（旧「性能」页是两个下拉）。
    "SERVER_CACHE_TYPE_V",
  ]);
  for (const key of [
    "SERVER_CTX_SIZE",
    "SERVER_GPU_LAYERS",
    "SERVER_PARALLEL",
    "SERVER_BATCH_SIZE",
    "SERVER_UBATCH_SIZE",
    "SERVER_CACHE_TYPE_K",
    "MAX_VLLM_RETRIES",
    "MAX_VLLM_FAILURE_RETRIES",
    "PAGE_CONCURRENCY",
  ]) {
    expect({ key, listed: keys.has(key) }).toEqual({ key, listed: true });
  }
});
