import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 能力总览卡回归：Agent 首屏空态的「你的 Agent 能做什么」卡。
 * 三态渲染（本地绿/在线蓝/未配置灰）+ 未就绪行的「去配置」入口是核心行为
 * ——丢了入口，用户就回到「知道缺什么但不知道去哪补」的老问题。
 */
const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "location",
  "history",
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

mock.module("@lib/rpc", () => ({
  rpcClient: {
    getCapabilityOverview: async () => ({
      items: [
        { id: "listen", tier: "local" },
        { id: "speak", tier: "cloud" },
        { id: "see", tier: "none" },
        { id: "draw", tier: "local" },
        { id: "move", tier: "cloud" },
      ],
    }),
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { CapabilityCard } = await import("./capability-card");
const { useAppStore } = await import("@stores/app");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

async function renderCard() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(QueryClientProvider, { client }, createElement(CapabilityCard, null)),
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return {
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

test("五行能力齐备 + 三态文案通俗（本地/在线/未配置）", async () => {
  const { cleanup } = await renderCard();
  const text = document.body.textContent ?? "";
  expect(text).toContain("你的 Agent 能做什么");
  expect(text).toContain("听 · 语音转文字");
  expect(text).toContain("说 · 开口说话");
  expect(text).toContain("看 · 识别图片里的文字");
  expect(text).toContain("画 · 生成图片");
  expect(text).toContain("动 · 生成视频");
  // 三种 tier 的通俗文案都出现（local/cloud/none 各至少一行）。
  expect(text).toContain("本地运行（离线、免费）");
  expect(text).toContain("在线运行（需联网）");
  expect(text).toContain("还没配置");
  await cleanup();
});

test("未就绪行有「去配置」入口，本地行没有（不给多余动作）", async () => {
  const { cleanup } = await renderCard();
  const buttons = [...document.querySelectorAll("button")].filter(
    (b) => (b.textContent ?? "").trim() === "去配置",
  );
  // mock：speak=cloud、see=none、move=cloud 三行非 local → 三个入口。
  expect(buttons.length).toBe(3);
  await cleanup();
});

test("点「去配置」跳对应功能页（听/说→语音页）", async () => {
  useAppStore.getState().setActiveApp("agent");
  const { cleanup } = await renderCard();
  const buttons = [...document.querySelectorAll("button")].filter(
    (b) => (b.textContent ?? "").trim() === "去配置",
  );
  // 第一个非 local 行是 speak → voice 页。
  await act(async () => {
    buttons[0]!.click();
  });
  expect(useAppStore.getState().activeApp).toBe("voice");
  await cleanup();
});
