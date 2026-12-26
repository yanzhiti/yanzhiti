import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 首次安装引导页（SetupScreen）的语言行为：
 *   1. 默认跟随系统 —— 英文系统整页渲染英文（修复前只有英文，中文系统用户被强迫看英文）；
 *   2. 一键切换 —— 点「中文」立即整页变中文，并把 UI_LANG 落库（完成引导后主界面沿用）；
 *   3. 设置里已有显式选择时以它为准（重复进入引导页不打回系统语言）。
 *
 * navigator.language 必须在动态 import 组件之前 stub：store 的初值在模块加载时
 * 就算好了（detectSystemLang），晚了就改的是下一帧。
 *
 * happy-dom 提供真实 DOM，afterAll 还原全局。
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

// 英文系统：默认就该渲染英文界面。
Object.defineProperty(globalThis.navigator, "language", {
  value: "en-US",
  configurable: true,
});

/** 每次 updateSettings 的补丁 + 模拟数据库里的 UI_LANG（显式选择要能读回来）。 */
const settingsPatches: Record<string, string>[] = [];
let storedUILang: string | undefined;

mock.module("@lib/rpc", () => ({
  rpcClient: {
    getSettings: async () => ({
      configured: false,
      settings: storedUILang ? { UI_LANG: storedUILang } : {},
    }),
    updateSettings: async ({ settings }: { settings: Record<string, string> }) => {
      settingsPatches.push(settings);
      if (settings.UI_LANG !== undefined) storedUILang = settings.UI_LANG;
      return { ok: true };
    },
    getSetupEnvironment: async () => ({
      platform: "win32",
      arch: "x64",
      appleSilicon: false,
      hasNvidiaGpu: false,
      llama: { found: false },
      vllm: { found: false },
      sglang: { found: false },
      mlx: { found: false },
    }),
    listInstalledModels: async () => ({ models: [] }),
    listDownloads: async () => ({ tasks: [] }),
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { SetupScreen } = await import("./index");
const { useUILang } = await import("../../stores/ui-lang");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
  // 测试把 UI 语言切成 en —— store 是进程级共享的，不恢复会泄漏给之后按 zh
  // 断言的测试文件。
  useUILang.setState({ lang: "zh" });
});

/** 每个用例独立容器 + 用完卸载：残留 DOM 会让按钮查询命中上一个用例的节点。 */
async function renderSetup() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  const render = async () =>
    act(async () => {
      root.render(
        createElement(
          QueryClientProvider,
          { client },
          createElement(SetupScreen, { onComplete: () => {} }),
        ),
      );
    });
  await render();
  // 再补一轮 flush：getSettings 是异步的，查询解析与随后的语言同步 effect 可能落在
  // 上一个 act 之后才跑；不补这轮，「设置里已有显式选择」的断言会在语言被纠正之前
  // 就去读文本（而且那波迟到更新还会触发 act 警告）。
  // react-query 的通知走宏任务队列，光 await 微任务不够，必须给一个真实 timer tick。
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return {
    container,
    text: () => container.textContent ?? "",
    clickLang: async (label: string) => {
      const btn = [...container.querySelectorAll("button")].find(
        (b) => b.textContent?.trim() === label,
      );
      if (!btn) throw new Error(`找不到语言按钮「${label}」`);
      await act(async () => {
        (btn as HTMLButtonElement).click();
      });
    },
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

test("默认跟随系统：英文系统渲染英文引导页", async () => {
  // store 初值在模块加载时按 en-US 系统语言算出；设置里没有显式选择时保持英文。
  // store 是进程级共享的（别的测试文件可能先加载并改过它），这里显式摆到 en
  // 模拟"英文系统"，不依赖任何跨文件残留状态。
  useUILang.setState({ lang: "en" });
  expect(useUILang.getState().lang).toBe("en");
  const setup = await renderSetup();
  expect(setup.text()).toContain("Run an inference server on this machine");
  expect(setup.text()).toContain("Skip — enter the app");
  expect(setup.text()).not.toContain("在本机运行推理服务");
  await setup.cleanup();
});

test("一键切换：点「中文」立即整页变中文并落库 UI_LANG", async () => {
  const setup = await renderSetup();
  await setup.clickLang("中文");
  expect(setup.text()).toContain("在本机运行推理服务");
  expect(setup.text()).toContain("跳过 — 直接进入应用");
  expect(setup.text()).not.toContain("Run an inference server on this machine");
  // 落库：完成引导后主界面沿用同一选择（MainLayout 读 settings.UI_LANG）。
  expect(settingsPatches).toContainEqual({ UI_LANG: "zh" });
  expect(useUILang.getState().lang).toBe("zh");
  await setup.cleanup();
});

test("设置里已有显式选择时以它为准，不打回系统语言", async () => {
  // 上次在引导页选过中文（库里已有 UI_LANG=zh，而系统是英文）：store 先按系统给出 en，
  // 读回设置后必须纠正成 zh —— 这条盯的就是「纠正」这一步。
  storedUILang = "zh";
  useUILang.setState({ lang: "en" });
  const setup = await renderSetup();
  expect(setup.text()).toContain("在本机运行推理服务");
  expect(useUILang.getState().lang).toBe("zh");
  await setup.cleanup();
});
