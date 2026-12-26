import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 回归测试：知识库侧栏的悬停操作按钮（设置 / 删除图标）曾经是原生 <button>
 * 嵌套在 SidebarMenuButton（本身渲染为 <button>）内部，构成非法的"按钮套按钮"
 * DOM 结构。浏览器对嵌套按钮的点击派发不可靠——用户悬停知识库项、点设置 / 删除
 * 图标时常"点了没反应"。修复后这两个控件改为 <span role="button">。
 *
 * 这里锁定两条契约：① 侧栏渲染树里不存在 <button> 套 <button>；
 *              ② 点击删除控件会弹出确认对话框（交互真的生效）。
 */

const dom = new Window({ url: "http://localhost/" });
const g = globalThis as Record<string, unknown>;
for (const k of [
  "window",
  "document",
  "navigator",
  "location",
  "HTMLElement",
  "Element",
  "Node",
  "Event",
  "MouseEvent",
  "CustomEvent",
  "getComputedStyle",
  "matchMedia",
  "requestAnimationFrame",
  "cancelAnimationFrame",
  "MutationObserver",
  "ResizeObserver",
  "localStorage",
  "sessionStorage",
  "SVGElement",
  "KeyboardEvent",
  "FocusEvent",
]) {
  const v = (dom as unknown as Record<string, unknown>)[k];
  if (v !== undefined) g[k] = v;
}
g.IS_REACT_ACT_ENVIRONMENT = true;
const ElP = (g.Element as { prototype: Record<string, unknown> } | undefined)?.prototype;
if (ElP) {
  if (typeof ElP.hasPointerCapture !== "function") {
    ElP.hasPointerCapture = () => false;
    ElP.setPointerCapture = () => {};
    ElP.releasePointerCapture = () => {};
  }
  if (typeof ElP.scrollIntoView !== "function") ElP.scrollIntoView = () => {};
}

const FAKE_KB = {
  id: 1,
  name: "示例库",
  description: "",
  docCount: 3,
  chunkCount: 10,
  embeddedCount: 10,
  embeddingModel: "m",
  topK: 8,
  embeddingDim: 1536,
  rerankModel: "",
  chunkSize: 512,
  chunkOverlap: 64,
  minScore: 0.2,
  expandNeighbors: false,
  mcpExposed: false,
  createdAt: 0,
  updatedAt: 0,
};

mock.module("@lib/rpc", () => ({
  rpcClient: new Proxy(
    { kbList: async () => ({ kbs: [FAKE_KB] }) },
    {
      get: (target, prop) => {
        if (prop in target) return (target as Record<string, unknown>)[prop as string];
        return async () => ({ kbs: [], docs: [], projects: [], nodes: [], messages: [], data: {} });
      },
    },
  ),
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { useKbStore } = await import("@stores/kb");

afterAll(() => {
  delete g.IS_REACT_ACT_ENVIRONMENT;
});

function hasNestedButton(root: Element): boolean {
  const buttons = root.querySelectorAll("button");
  for (const btn of buttons) {
    if (btn.querySelector("button")) return true;
  }
  return false;
}

test("KbSidebar：无嵌套按钮 + 删除控件能打开确认对话框", async () => {
  const { KbSidebar } = await import("./kb/sidebar");
  const { SidebarProvider } = await import("@ui/sidebar");
  useKbStore.setState({ selectedKbId: 1 });

  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);

  await act(async () => {
    root.render(
      createElement(
        QueryClientProvider,
        { client },
        createElement(SidebarProvider, { defaultOpen: true }, createElement(KbSidebar, {})),
      ),
    );
  });
  await act(async () => {
    await new Promise((r) => setTimeout(r, 50));
  });

  // 契约①：侧栏渲染树里不允许 <button> 套 <button>
  expect(hasNestedButton(document.body)).toBe(false);

  // 契约②：点击删除控件（<span role="button" title 含"删除">）应弹出确认对话框
  const del = ([...document.querySelectorAll("[title]")] as HTMLElement[]).find((e) =>
    (e.getAttribute("title") ?? "").includes("删除"),
  );
  expect(del).not.toBeUndefined();
  expect(document.querySelector('[role="dialog"]')).toBeNull();

  await act(async () => {
    del!.click();
    await new Promise((r) => setTimeout(r, 80));
  });
  expect(document.querySelector('[role="dialog"]')).not.toBeNull();

  await act(async () => {
    root.unmount();
  });
  container.remove();
  document.body.innerHTML = "";
});
