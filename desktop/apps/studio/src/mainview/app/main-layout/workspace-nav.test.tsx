import { afterAll, afterEach, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 工作区二级导航的可见性回归。
 *
 * 真实缺陷：设置页左侧同时挂着 rail + 「系统」应用列表 + 设置自己的分类导航，
 * 三层侧栏并排，看起来像设置被塞进了「系统」。根因是二级导航只按 activeApp
 * 推导工作区，而设置页本身不属于任何工作区。
 *
 * 这里用真实渲染断言：设置（以及模型详情 / 文档查看这类全页路由）不挂二级导航，
 * 回到应用界面后二级导航回来。只查源码文本会漏掉「条件写反」这类错误。
 */

const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "location",
  "history",
  "customElements",
  "HTMLElement",
  "HTMLDivElement",
  "HTMLButtonElement",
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
  "MutationObserver",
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

// ---- 最小 store 桩：二级导航只读 route / activeApp，其余只在点击回调里用 ----
type TestRoute = { path: string; id?: string };
let route: TestRoute = { path: "index" };
let activeApp = "command";
const setRoute = (next: TestRoute) => {
  route = next;
};
const setActiveApp = (id: string) => {
  activeApp = id;
};

const chatStub = {
  getState: () => ({
    setActiveConversation: () => {},
    setActiveMessages: () => {},
    setStreaming: () => {},
  }),
};
const agentStub = { getState: () => ({ clear: () => {} }) };

import { mockModulePartial } from "../../../bun/test-mocks";

mock.module("@stores/router", () => ({
  useRouter: <T,>(selector: (state: { route: TestRoute; setRoute: typeof setRoute }) => T) =>
    selector({ route, setRoute }),
}));
mock.module("@stores/app", () => ({
  useAppStore: <T,>(
    selector: (state: { activeApp: string; setActiveApp: typeof setActiveApp }) => T,
  ) => selector({ activeApp, setActiveApp }),
}));
// 替身必须补齐真实模块的全部运行时导出（mock.module 是整体替换 + 进程级生效，
// 缺导出会毒化之后加载的其他测试文件 —— 见 mock-hygiene.test.ts 的规矩），
// 所以这里用 mockModulePartial：铺开真实导出，只覆盖本测试关心的 hook。
const { translate } = await import("../../../shared/i18n");
const realUiLang = await mockModulePartial<typeof import("@stores/ui-lang")>(
  "@stores/ui-lang",
  { useT: () => (key: string) => translate("zh", key) },
);
void realUiLang;
await mockModulePartial<typeof import("@stores/chat")>("@stores/chat", {
  useChatStore: chatStub as never,
});
await mockModulePartial<typeof import("@stores/agent")>("@stores/agent", {
  useAgentStore: agentStub as never,
});

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { WorkspaceNav } = await import("./workspace-nav");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

type Mounted = { root: ReturnType<typeof createRoot>; container: HTMLElement };
const mounted: Mounted[] = [];

async function renderNav(): Promise<HTMLElement> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => {
    root.render(createElement(WorkspaceNav));
  });
  mounted.push({ root, container });
  return container;
}

afterEach(async () => {
  for (const entry of mounted.splice(0)) {
    await act(async () => {
      entry.root.unmount();
    });
    entry.container.remove();
  }
});

test("设置页不挂「系统」二级导航（避免与设置分类导航并排）", async () => {
  activeApp = "command";
  route = { path: "settings" };
  const container = await renderNav();
  expect(container.textContent).toBe("");
  expect(container.querySelector("nav")).toBeNull();
});

test("模型详情 / 文档查看这类全页路由同样不挂二级导航", async () => {
  activeApp = "command";
  route = { path: "model-detail", id: "m1" };
  expect((await renderNav()).querySelector("nav")).toBeNull();

  route = { path: "document", id: "d1" };
  expect((await renderNav()).querySelector("nav")).toBeNull();
});

test("回到应用界面后「系统」二级导航照常显示", async () => {
  activeApp = "command";
  route = { path: "index" };
  const container = await renderNav();
  const nav = container.querySelector("nav");
  expect(nav).not.toBeNull();
  expect(nav?.getAttribute("aria-label")).toBe("系统导航");
  expect(container.textContent).toContain("指挥中心");
  expect(container.textContent).toContain("数字员工控制台");
});
