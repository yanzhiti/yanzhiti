/**
 * 设置 → Agent 能力 → JEV / 决策器 / MoA：JEV 引擎卡与两个消费方设置卡。
 *
 * 这里锁三件事：
 *   1. JEV 区块把引擎事实摆出来（Python / 引擎 / 模型 / 服务状态行都在），
 *      Policy 模式选择器随设置显示当前模式（off/shadow/hybrid）；
 *   2. MoA 开关翻动只写 MOA_ENABLED 一个键；
 *   3. MoA 三个数字输入失焦才提交，且各写各的键（间隔 / 评分预算 / 咨询预算）。
 *
 * happy-dom 提供真实 DOM（Radix 的 Switch / Select 需要），afterAll 还原全局。
 */
import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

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

/** 每次 updateSettings 的补丁：断言保存了哪些键。 */
const settingsPatches: Record<string, string>[] = [];

/** 可控的设置快照：getSettings 读它，updateSettings 写回它。 */
let settingsForm: Record<string, string> = {};

/** installJevEngine 的可控返回：默认成功，用例改为 {ok:false,error} 复现"静默失败"。 */
let installJevResult: { ok: boolean; error?: string } = { ok: true };

/** updateSettings 的可控返回：DB 失败是 resolve({ok:false})，用例改它验证不静默。 */
let updateSettingsResult: { ok: boolean; error?: string } = { ok: true };

mock.module("@lib/rpc", () => ({
  rpcClient: {
    getSettings: async () => ({ settings: settingsForm }),
    updateSettings: async ({ settings }: { settings: Record<string, string> }) => {
      settingsPatches.push(settings);
      if (!updateSettingsResult.ok) return updateSettingsResult;
      Object.assign(settingsForm, settings);
      return { ok: true };
    },
    getJevStatus: async () => ({
      pythonFound: true,
      pythonPath: "C:\\Python\\python.exe",
      engineInstalled: true,
      engineVersion: "1.2.3",
      modelReady: true,
      modelRepo: "Skywork/Skywork-Reward-V2-Qwen3-0.6B",
      workerRunning: true,
      venvPath: "C:\\venv",
    }),
    installJevEngine: async () => installJevResult,
    downloadJevModel: async () => ({ ok: true }),
    startJev: async () => ({ ok: true }),
    stopJev: async () => ({ ok: true }),
    cleanupJevEngine: async () => ({ ok: true }),
    jevSelfTest: async () => ({ ok: true, seconds: 0.1 }),
    getAgentInstructions: async () => ({ maxBytes: 8192, files: [] }),
    getAgentCapabilities: async () => ({ allowShell: true, allowBrowser: true }),
    listAgentSnapshots: async () => ({
      snapshots: [],
      usage: { bytes: 0 },
      gcThresholds: { bytes: 0 },
    }),
    getAgentSandbox: async () => ({ mode: "off" }),
    getAgentNotify: async () => ({ command: "" }),
    getAgentHooks: async () => ({ hooks: [], errors: [], events: [], raw: "[]" }),
    setAgentHooks: async () => ({ ok: true }),
    setAgentNotify: async () => ({ ok: true }),
    setAgentInstructions: async () => ({ ok: true }),
    setAgentCapabilities: async () => ({ ok: true }),
    setAgentSandbox: async () => ({ ok: true }),
    setAgentSnapshots: async () => ({ ok: true }),
    gcAgentSnapshots: async () => ({ ok: true }),
    getAgentEvolution: async () => null,
    getEvolutionDashboard: async () => null,
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { AgentCapsTab } = await import("./agent-caps-tab");
const { translate } = await import("../../../shared/i18n");
const { useJevInstallStore } = await import("@stores/jev-install");

const zh = (key: string) => translate("zh", key);
const containsText = (haystack: string, needle: string) => haystack.includes(needle);

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

async function renderTab(initial: Record<string, string>) {
  settingsForm = { ...initial };
  settingsPatches.length = 0;
  const container = document.createElement("div");
  document.body.appendChild(container);
  // body 里可能残留上一个用例的 DOM：先清空，查询才不会命中旧节点。
  for (const child of [...document.body.children]) {
    if (child !== container) child.remove();
  }
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(createElement(QueryClientProvider, { client }, createElement(AgentCapsTab)));
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return {
    container,
    text: () => container.textContent ?? "",
    /** 页面上所有 Switch（MoA 区块在页面最后，它的开关就是 DOM 序最后一个）。 */
    switches: () => [...container.querySelectorAll('[data-slot="switch"]')] as HTMLElement[],
    /** 数字输入按 placeholder 定位（用例里把三个 MoA 键设成互不相同的值）。 */
    inputByPlaceholder: (ph: string) =>
      [...container.querySelectorAll("input")].find((i) => i.getAttribute("placeholder") === ph) as
        | HTMLInputElement
        | undefined,
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

/** React 受控输入改值要走原生 value setter + input 事件，React 才会同步 state。 */
function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
  setter.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

/** 失焦提交：React 的 onBlur 监听原生 focusout（冒泡）。 */
function blurInput(input: HTMLInputElement) {
  input.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
}

test("JEV 区块把引擎事实摆出来：状态行 + 模型档位 + 决策器模式（默认关闭）", async () => {
  const tab = await renderTab({ JEV_ENABLED: "1" });
  const text = tab.text();
  expect(containsText(text, zh("settings.agentCaps.jev.title"))).toBe(true);
  expect(containsText(text, zh("settings.agentCaps.jev.state.python"))).toBe(true);
  expect(containsText(text, zh("settings.agentCaps.jev.state.engine"))).toBe(true);
  expect(containsText(text, zh("settings.agentCaps.jev.state.model"))).toBe(true);
  expect(containsText(text, zh("settings.agentCaps.jev.state.worker"))).toBe(true);
  expect(containsText(text, "Skywork/Skywork-Reward-V2-Qwen3-0.6B")).toBe(true);
  // 决策器模式行在场，且默认显示「关闭」。
  expect(containsText(text, zh("settings.agentCaps.jev.policyMode"))).toBe(true);
  expect(containsText(text, zh("settings.agentCaps.jev.policyMode.off"))).toBe(true);
  await tab.cleanup();
});

test("决策器模式随设置显示：hybrid 时显示「混合（可短路）」", async () => {
  const tab = await renderTab({ AGENT_POLICY_MODE: "hybrid" });
  expect(containsText(tab.text(), zh("settings.agentCaps.jev.policyMode.hybrid"))).toBe(true);
  await tab.cleanup();
});

test("上下文压缩模式：区块标题在，且当前档位随设置显示", async () => {
  // 压缩设置区块必须渲染，三档标签可在下拉展开时看到；当前值由 AGENT_COMPACT_MODE 决定。
  const tab = await renderTab({ AGENT_COMPACT_MODE: "summary-strict" });
  const text = tab.text();
  expect(containsText(text, zh("settings.agentCaps.compact.title"))).toBe(true);
  expect(containsText(text, zh("settings.agentCaps.compact.mode"))).toBe(true);
  // summary-strict 档位标签来自 i18n，展开 Select 前应已在 DOM（Radix 渲染选中项文本）。
  expect(
    containsText(text, zh("settings.agentCaps.compact.mode.summary-strict")),
  ).toBe(true);
  await tab.cleanup();
});

test("MoA 区块随设置渲染：开关 + 三个数字输入的当前值来自设置", async () => {
  // 三个键设成互不相同的值，placeholder 才能唯一定位到各自的输入框。
  const tab = await renderTab({
    MOA_ENABLED: "1",
    MOA_INTERVAL_STEPS: "4",
    MOA_MAX_VERIFIER_CALLS: "25",
    MOA_MAX_REFERENCE_CALLS: "2",
  });
  const text = tab.text();
  expect(containsText(text, zh("settings.agentCaps.moa.title"))).toBe(true);
  expect(containsText(text, zh("settings.agentCaps.moa.interval"))).toBe(true);
  expect(containsText(text, zh("settings.agentCaps.moa.maxVerifier"))).toBe(true);
  expect(containsText(text, zh("settings.agentCaps.moa.maxReference"))).toBe(true);
  expect(tab.inputByPlaceholder("4")).toBeTruthy();
  expect(tab.inputByPlaceholder("25")).toBeTruthy();
  expect(tab.inputByPlaceholder("2")).toBeTruthy();
  await tab.cleanup();
});

test("MoA 开关翻动只写 MOA_ENABLED 一个键", async () => {
  const tab = await renderTab({ MOA_ENABLED: "0" });
  // MoA 区块是页面最后一个设置卡：DOM 序最后的 Switch 就是它的开关
  // （页面上还有项目指令 / 看图 / JEV 等区块各自的开关，不能按序号猜）。
  const moaSwitch = tab.switches().at(-1);
  expect(moaSwitch).toBeTruthy();
  await act(async () => {
    moaSwitch!.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(settingsPatches).toHaveLength(1);
  expect(settingsPatches[0]).toEqual({ MOA_ENABLED: "1" });
  await tab.cleanup();
});

test("设置写入失败（ok:false）不再静默：错误横幅出现", async () => {
  // updateSettings 的 DB 失败是 resolve({ok:false})。setJevSettings 若不检查 ok，
  // TanStack 会当成功，用户只看到开关弹回、没有任何提示。
  updateSettingsResult = { ok: false, error: "DB locked" };
  useJevInstallStore.getState().clear();
  const tab = await renderTab({ MOA_ENABLED: "0" });
  const moaSwitch = tab.switches().at(-1)!;
  await act(async () => {
    moaSwitch.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  const alert = tab.container.querySelector('[role="alert"]');
  expect(alert).toBeTruthy();
  expect(containsText(alert!.textContent ?? "", "DB locked")).toBe(true);
  await tab.cleanup();
  updateSettingsResult = { ok: true };
  useJevInstallStore.getState().clear();
});

test("MoA 数字输入失焦才提交，且各写各的键", async () => {
  const tab = await renderTab({
    MOA_INTERVAL_STEPS: "4",
    MOA_MAX_VERIFIER_CALLS: "25",
    MOA_MAX_REFERENCE_CALLS: "2",
  });
  settingsPatches.length = 0;

  const interval = tab.inputByPlaceholder("4")!;
  const verifier = tab.inputByPlaceholder("25")!;
  const reference = tab.inputByPlaceholder("2")!;

  // 输入过程不触发提交（每次按键都写库会把中间值也落进去）。
  setInputValue(interval, "5");
  expect(settingsPatches).toHaveLength(0);

  await act(async () => {
    blurInput(interval);
  });
  expect(settingsPatches).toEqual([{ MOA_INTERVAL_STEPS: "5" }]);
  settingsPatches.length = 0;

  await act(async () => {
    setInputValue(verifier, "30");
    blurInput(verifier);
  });
  expect(settingsPatches).toEqual([{ MOA_MAX_VERIFIER_CALLS: "30" }]);
  settingsPatches.length = 0;

  await act(async () => {
    setInputValue(reference, "1");
    blurInput(reference);
  });
  expect(settingsPatches).toEqual([{ MOA_MAX_REFERENCE_CALLS: "1" }]);
  await tab.cleanup();
});
test("JEV 安装失败不再静默：ok:false 落到错误横幅，点 X 消失", async () => {
  // 复现"点了没反应"：RPC 返回 {ok:false,error} 是 resolve 不是 reject，
  // mutation 若不显式接住，TanStack 视为成功 —— 用户什么都看不到。
  installJevResult = { ok: false, error: "pip 网络失败" };
  useJevInstallStore.getState().clear();
  const tab = await renderTab({ JEV_ENABLED: "1" });
  expect(tab.container.querySelector('[role="alert"]')).toBeNull();

  const installBtn = [...tab.container.querySelectorAll("button")].find(
    (b) => b.textContent === zh("settings.agentCaps.jev.install"),
  );
  expect(installBtn).toBeTruthy();
  await act(async () => {
    installBtn!.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  const alert = tab.container.querySelector('[role="alert"]');
  expect(alert).toBeTruthy();
  expect(containsText(alert!.textContent ?? "", "pip 网络失败")).toBe(true);

  // X 关闭按钮清空错误，横幅消失。
  const dismiss = alert!.querySelector("button");
  expect(dismiss).toBeTruthy();
  await act(async () => {
    dismiss!.click();
  });
  expect(tab.container.querySelector('[role="alert"]')).toBeNull();

  await tab.cleanup();
  installJevResult = { ok: true };
  useJevInstallStore.getState().clear();
});

test("JEV 安装进度可见：phase 事件落到常驻进度行", async () => {
  // pip 装依赖 + 1.19GB 权重要好几分钟，jevPhase 的 message 必须摆到页面上。
  useJevInstallStore.getState().clear();
  const tab = await renderTab({ JEV_ENABLED: "1" });
  expect(tab.container.querySelector('[role="status"]')).toBeNull();

  await act(async () => {
    useJevInstallStore.getState().setPhase("downloading-model", "model.safetensors 34%");
  });
  const status = tab.container.querySelector('[role="status"]');
  expect(status).toBeTruthy();
  expect(containsText(status!.textContent ?? "", "model.safetensors 34%")).toBe(true);

  await tab.cleanup();
  useJevInstallStore.getState().clear();
});
