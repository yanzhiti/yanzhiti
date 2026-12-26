import { afterAll, beforeEach, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 账号小窗「主题」行的浮层选择回归。
 *
 * 锁的行为：点「主题」行在行的右侧弹出独立浮层（role=menu，portal 到 body），
 * 不跳设置页 / 不关小窗；点选一项即写 UI_THEME、立即应用并收起浮层。
 *
 * happy-dom 提供 DOM（Radix Popover 走 Portal），afterAll 还原全局。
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

type SettingsPayload = { settings: Record<string, string> };
let currentTheme = "light";
const currentSettings: Record<string, string> = {
  UI_THEME: "light",
  UI_THEME_PACK: "azure",
  UI_THEME_SURFACE: "default",
  UI_THEME_STYLE: "standard",
};
const updateCalls: SettingsPayload[] = [];
let startUpdateCalls = 0;
let releaseCheckData: unknown = {
  currentVersion: "0.1.5",
  channel: "dev",
  upToDate: true,
  latest: null,
  checkedAt: 0,
};

mock.module("@lib/rpc", () => ({
  rpcClient: {
    getSettings: async (): Promise<SettingsPayload> => ({
      settings: { ...currentSettings },
    }),
    quotaStatus: async () => ({ providers: [] }),
    getAboutInfo: async () => ({
      version: "0.1.5",
      channel: "dev",
      sessionStartedAt: 0,
      basePath: "",
      dataDir: "",
      buildDate: null,
    }),
    updateSettings: async (params: SettingsPayload) => {
      updateCalls.push(params);
      Object.assign(currentSettings, params.settings);
      if (params.settings.UI_THEME) currentTheme = params.settings.UI_THEME;
      return { ok: true };
    },
    checkReleaseUpdate: async () => ({ upToDate: true, latest: null }),
    getReleaseCheck: async () => releaseCheckData,
    startAutoUpdate: async () => {
      startUpdateCalls += 1;
      return { ok: true };
    },
    applyUpdate: async () => ({ ok: true }),
  },
}));

type AuthStateLike = {
  status: string;
  user: null;
  loginPending: boolean;
  loginError: string;
  startLogin: () => Promise<void>;
  logout: () => Promise<void>;
};
const authState: AuthStateLike = {
  status: "loggedOut",
  user: null,
  loginPending: false,
  loginError: "",
  startLogin: async () => {},
  logout: async () => {},
};
const useAuthStoreFake = (selector?: (s: AuthStateLike) => unknown) =>
  selector ? selector(authState) : authState;
(useAuthStoreFake as unknown as { getState: () => AuthStateLike }).getState = () => authState;

mock.module("@stores/auth", () => ({ useAuthStore: useAuthStoreFake }));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { AccountPopover } = await import("./account-popover");
const { useRouter } = await import("@stores/router");
const { useUILang } = await import("@stores/ui-lang");
const { useUpdateStore } = await import("@lib/update-store");
const { translate } = await import("../../../shared/i18n");

useUILang.getState().setLang("zh");
const zh = (key: string) => translate("zh", key);

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

beforeEach(() => {
  currentTheme = "light";
  Object.assign(currentSettings, {
    UI_THEME: "light",
    UI_THEME_PACK: "azure",
    UI_THEME_SURFACE: "default",
    UI_THEME_STYLE: "standard",
  });
  updateCalls.length = 0;
  startUpdateCalls = 0;
  releaseCheckData = {
    currentVersion: "0.1.5",
    channel: "dev",
    upToDate: true,
    latest: null,
    checkedAt: 0,
  };
  // dev 启动自动检查后主进程会置 no-update（dev channel updates disabled）；
  // 这里用它作为默认，确保缓存里的「有更新」不会被该状态盖住。
  useUpdateStore.setState({
    updateState: { status: "no-update", currentVersion: "0.0.0" },
    dismissedVersion: undefined,
  });
  document.documentElement.classList.remove("dark");
  useRouter.getState().setRoute({ path: "chat" });
});

function findButton(predicate: (text: string) => boolean): HTMLButtonElement {
  const buttons = Array.from(document.querySelectorAll("button")).filter(
    (b): b is HTMLButtonElement => b instanceof HTMLButtonElement,
  );
  const found = buttons.find((b) => predicate((b.textContent ?? "").trim()));
  if (!found) throw new Error("目标按钮不存在");
  return found;
}

async function renderPopover() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Number.POSITIVE_INFINITY } },
  });
  // 预塞缓存：断言不依赖 react-query 的请求周期（同 cloud-model-select.test.tsx 的做法）。
  client.setQueryData(["settings"], {
    settings: {
      UI_THEME: "light",
      UI_THEME_PACK: "azure",
      UI_THEME_SURFACE: "default",
      UI_THEME_STYLE: "standard",
    },
  });
  client.setQueryData(["about-info"], {
    version: "0.1.5",
    channel: "dev",
    sessionStartedAt: 0,
    basePath: "",
    dataDir: "",
    buildDate: null,
  });
  client.setQueryData(["release-check"], releaseCheckData);
  const opened: boolean[] = [];
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(
        QueryClientProvider,
        { client },
        createElement(AccountPopover, {
          open: true,
          onOpenChange: (v: boolean) => opened.push(v),
          children: createElement("button", { type: "button" }, "trigger"),
        }),
      ),
    );
  });
  await act(async () => {
    await Promise.resolve();
  });
  return {
    root,
    container,
    opened,
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
      document.body.innerHTML = "";
    },
  };
}

test("点「主题」行在右侧弹出浮层，不跳转、不关闭账号小窗", async () => {
  const view = await renderPopover();
  const routeBefore = JSON.stringify(useRouter.getState().route);

  const themeRow = findButton(
    (text) =>
      text.includes(zh("auth.popover.theme")) &&
      text.includes(zh("settings.appearance.themePreset.light")),
  );
  await act(async () => {
    themeRow.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });

  // 浮层挂在 body 里（portal），语义为 menu，八个主题预设都在。
  const menu = document.querySelector('[role="menu"]');
  expect(menu).not.toBeNull();
  expect(themeRow.getAttribute("aria-expanded")).toBe("true");
  const bodyText = menu?.textContent ?? "";
  for (const id of ["system", "light", "dark", "violet", "teal", "rose", "amber", "graphite"]) {
    expect(bodyText).toContain(zh(`settings.appearance.themePreset.${id}`));
  }

  expect(JSON.stringify(useRouter.getState().route)).toBe(routeBefore);
  expect(view.opened).toEqual([]);

  await view.cleanup();
});

test("浮层里点选彩色主题预设：一次写入四轴并收起浮层", async () => {
  const view = await renderPopover();

  const themeRow = findButton(
    (text) =>
      text.includes(zh("auth.popover.theme")) &&
      text.includes(zh("settings.appearance.themePreset.light")),
  );
  await act(async () => {
    themeRow.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });

  const violetOption = findButton((text) =>
    text.includes(zh("settings.appearance.themePreset.violet")),
  );
  await act(async () => {
    violetOption.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 20));
  });

  // 一个预设 = 四轴一次写入（不再是单点 UI_THEME）
  expect(updateCalls).toEqual([
    {
      settings: {
        UI_THEME: "system",
        UI_THEME_PACK: "violet",
        UI_THEME_SURFACE: "default",
        UI_THEME_STYLE: "standard",
      },
    },
  ]);
  expect(document.documentElement.getAttribute("data-pack")).toBe("violet");
  // 选完收起：浮层从 body 卸载，右侧当前值跟着更新成新预设名。
  expect(document.querySelector('[role="menu"]')).toBeNull();
  const bodyText = document.body.textContent ?? "";
  expect(bodyText).not.toContain(zh("settings.appearance.themePreset.light"));
  expect(bodyText).toContain(zh("settings.appearance.themePreset.violet"));

  await view.cleanup();
});

const newerRelease = {
  currentVersion: "0.1.5",
  channel: "stable",
  upToDate: false,
  latest: {
    version: "0.1.6",
    name: "v0.1.6",
    body: "",
    htmlUrl: "",
    publishedAt: "",
  },
  checkedAt: 0,
};

test("有更新时账号面板显示「可更新」+ 版本号", async () => {
  releaseCheckData = newerRelease;
  const view = await renderPopover();

  expect(document.body.textContent).toContain("可更新 · v0.1.6");

  await view.cleanup();
});

test("无更新时账号面板保持「已是最新 · v0.1.5」", async () => {
  const view = await renderPopover();

  expect(document.body.textContent).toContain("已是最新 · v0.1.5");

  await view.cleanup();
});

test("dev 环境点击更新行：跳转「关于」页并给出可见提示", async () => {
  releaseCheckData = newerRelease;
  const view = await renderPopover();

  // dev：updateState.currentVersion 停在 0.0.0 → 更新器不可用（未打包环境）。
  const row = findButton((text) => text.includes("可更新"));
  await act(async () => {
    row.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  expect(useRouter.getState().route).toEqual({ path: "settings", tab: "about" });
  expect(document.body.textContent).toContain(zh("auth.popover.updateDevUnavailable"));
  // 不能静默去触发自动更新。
  expect(startUpdateCalls).toBe(0);

  await view.cleanup();
});

test("下载中：账号面板显示进度，不回退成「可更新」", async () => {
  releaseCheckData = newerRelease;
  useUpdateStore.setState({
    updateState: {
      status: "downloading",
      currentVersion: "0.1.5",
      newVersion: "0.1.6",
      progress: 50,
    },
  });
  const view = await renderPopover();

  expect(document.body.textContent).toContain("正在下载新版本 v0.1.6… 50%");
  expect(document.body.textContent).not.toContain("可更新");

  await view.cleanup();
});
