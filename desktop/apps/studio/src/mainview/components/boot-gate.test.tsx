import { afterAll, describe, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

// 与 cloud-model-select.test.tsx 同一套 happy-dom 全局注入，afterAll 还原。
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
  "Element",
  "Node",
  "Text",
  "DocumentFragment",
  "SVGElement",
  "Event",
  "CustomEvent",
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

// 可编程的 RPC mock：每个用例自己决定 getSettings 是通是挂。
let getSettingsImpl: () => Promise<unknown> = async () => ({});
mock.module("@lib/rpc", () => ({
  rpcClient: {
    getSettings: () => getSettingsImpl(),
  },
}));

const { act, createElement, StrictMode } = await import("react");
const { createRoot } = await import("react-dom/client");
const { BootGate } = await import("./boot-gate");
const { translate } = await import("../../shared/i18n");

const connectingText = translate("zh", "boot.connecting");

const roots: Array<{ unmount: () => void }> = [];

function renderGate(childrenText = "业务界面") {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  roots.push(root);
  act(() => {
    root.render(
      createElement(
        StrictMode,
        null,
        createElement(BootGate, null, createElement("div", { id: "real-app" }, childrenText)),
      ),
    );
  });
  return container;
}

afterAll(() => {
  for (const root of roots) root.unmount();
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

describe("BootGate 启动就绪门控", () => {
  test("RPC 通 → 立即挂载业务界面，不留 splash", async () => {
    getSettingsImpl = async () => ({});
    const container = renderGate();
    // setReady 在 render 之后的微任务里触发，包进 act 刷掉更新。
    await act(async () => {
      await Promise.resolve();
    });
    expect(container.querySelector("#real-app")).not.toBeNull();
    expect(container.textContent).not.toContain(connectingText);
  });

  test("RPC 一直不通 → 停留在连接提示，不挂载业务界面", async () => {
    getSettingsImpl = () => Promise.reject(new Error("RPC request timed out."));
    const container = renderGate();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 120));
    });
    expect(container.querySelector("#real-app")).toBeNull();
    expect(container.textContent).toContain(connectingText);
  });

  test("首次失败、重试后通 → 最终挂载业务界面", async () => {
    let calls = 0;
    getSettingsImpl = () => {
      calls += 1;
      return calls === 1 ? Promise.reject(new Error("not ready")) : Promise.resolve({});
    };
    const container = renderGate();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 800));
    });
    expect(calls).toBeGreaterThanOrEqual(2);
    expect(container.querySelector("#real-app")).not.toBeNull();
  });
});
