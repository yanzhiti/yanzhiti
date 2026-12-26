import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * ServedModelTerminal 的 useEffect 有 cancelled 守卫：卸载或 model.id 切换后，
 * 迟到的 getServedModelLogs 响应不应再调 setLog。
 *
 * 没有守卫时，迟到的响应会调 setLog(model.id, res.logs)——虽然 model.id 是旧
 * 闭包里的值（不会写错实例），但这是卸载后的废弃状态更新，React 会警告
 * "Can't perform a state update on an unmounted component"，且浪费一次 store 写。
 *
 * 这里钉住：卸载后到达的响应不写入 store。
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
  "Event",
  "CustomEvent",
  "MouseEvent",
  "PointerEvent",
  "MutationObserver",
  "ResizeObserver",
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

let resolveGetLogs: (value: { logs: string }) => void = () => {};
let getLogsCalled = false;

mock.module("@lib/rpc", () => ({
  rpcClient: {
    getServedModelLogs: () => {
      getLogsCalled = true;
      return new Promise<{ logs: string }>((resolve) => {
        resolveGetLogs = resolve;
      });
    },
    clearServedModelLogs: async () => ({ ok: true }),
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { useServedStore } = await import("@stores/served");
const { ServedModelLogs } = await import("./served-models-panel");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

const testModel = {
  id: "test-model",
  modelRef: "test-ref",
  label: "Test Model",
  engine: "llama.cpp" as const,
  port: 8080,
  endpoint: "http://localhost:8080/v1",
  servedName: "test",
  status: "running" as const,
  usesDefaultPort: true,
  isActive: true,
  isDir: false,
};

test("卸载后迟到的日志响应不写入 store（cancelled 守卫）", async () => {
  getLogsCalled = false;
  useServedStore.setState({ models: [testModel], activeId: "test-model", logs: {} });

  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);

  act(() => {
    root.render(createElement(ServedModelLogs));
  });

  await act(async () => {
    await new Promise((r) => setTimeout(r, 0));
  });
  expect(getLogsCalled).toBe(true);

  act(() => {
    root.unmount();
  });

  await act(async () => {
    resolveGetLogs({ logs: "late logs" });
    await new Promise((r) => setTimeout(r, 0));
  });

  expect(useServedStore.getState().logs["test-model"]).toBeUndefined();

  useServedStore.setState({ models: [], activeId: null, logs: {} });
  if (container.parentNode) container.parentNode.removeChild(container);
});
