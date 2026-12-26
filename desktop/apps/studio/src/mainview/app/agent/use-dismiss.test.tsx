import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

// composer-controls 同模块其它导出依赖 rpc；本测试只用 useDismiss，这里把它 mock 掉，
// 避免导入时初始化 Electroview（没有 window.__electrobun 会直接抛错）。
mock.module("@lib/rpc", () => ({ rpcClient: {} }));

/**
 * useDismiss：点开浮层后点外部 / 按 Esc 关掉，点浮层内部不关。
 *
 * 已发生的故障（可用工具面板）：面板在卡片区、扳手按钮在工具条，两者是分离的 DOM。
 * 直接给面板套 useDismiss 时，点扳手按钮被判成"点外部"→ 先 close、再被按钮 onClick
 * 反向 toggle，结果按钮点不动（开着的面板关不掉）。修法是让 useDismiss 支持豁免
 * "触发器 ref"：点触发器内部不算外部，开关完全交给触发器自己的 onClick。
 */
const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "HTMLElement",
  "HTMLDivElement",
  "HTMLButtonElement",
  "Element",
  "Node",
  "Event",
  "PointerEvent",
  "KeyboardEvent",
] as const;
const saved = new Map<string, unknown>();
for (const key of DOM_GLOBALS) {
  const value = (dom as unknown as Record<string, unknown>)[key];
  if (value === undefined) continue;
  saved.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = value;
}
(globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

afterAll(() => {
  for (const [key, value] of saved) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
});

const { act, createElement, useRef } = await import("react");
const { createRoot } = await import("react-dom/client");
const { useDismiss } = await import("./composer-controls");

/**
 * 渲染一个浮层 + 一个豁免按钮 + 一个外部节点。
 * 用 ref callback 在渲染时直接捕获真实 DOM 节点，避免 querySelector 的时序问题。
 */
async function mount(close: () => void) {
  const host = dom.document.createElement("div");
  dom.document.body.appendChild(host);
  const root = createRoot(host as unknown as Element);
  const nodes: { panel?: HTMLElement; trigger?: HTMLElement; outside?: HTMLElement } = {};

  function Harness() {
    const triggerRef = useRef<HTMLButtonElement>(null);
    const panelRef = useDismiss(true, close, [triggerRef]);
    return createElement(
      "div",
      null,
      createElement(
        "button",
        {
          ref: (el: HTMLButtonElement | null) => {
            triggerRef.current = el;
            nodes.trigger = el as unknown as HTMLElement;
          },
        },
        "open",
      ),
      createElement(
        "div",
        {
          ref: (el: HTMLDivElement | null) => {
            (panelRef as { current: HTMLDivElement | null }).current = el;
            nodes.panel = el as unknown as HTMLElement;
          },
        },
        "panel",
      ),
      createElement(
        "div",
        {
          ref: (el: HTMLDivElement | null) => {
            nodes.outside = el as unknown as HTMLElement;
          },
        },
        "outside",
      ),
    );
  }

  await act(async () => {
    root.render(createElement(Harness));
  });

  return {
    unmount: async () => {
      await act(async () => {
        root.unmount();
      });
      host.remove();
    },
    panel: nodes.panel!,
    trigger: nodes.trigger!,
    outside: nodes.outside!,
  };
}

function pointerDown(node: HTMLElement) {
  const PointerEventCtor = (
    globalThis as unknown as { PointerEvent: new (t: string, o?: object) => Event }
  ).PointerEvent;
  node.dispatchEvent(new PointerEventCtor("pointerdown", { bubbles: true, cancelable: true }));
}

test("useDismiss 豁免触发器：点内部/触发器不关，点外部/Esc 关", async () => {
  let closeCount = 0;
  const m = await mount(() => {
    closeCount++;
  });
  expect(m.panel).toBeDefined();
  expect(m.trigger).toBeDefined();
  expect(m.outside).toBeDefined();

  // 点面板内部：不关
  pointerDown(m.panel);
  expect(closeCount).toBe(0);

  // 点豁免的扳手按钮：不关（关键回归点——否则按钮点不动）
  pointerDown(m.trigger);
  expect(closeCount).toBe(0);

  // 点外部节点：关
  pointerDown(m.outside);
  expect(closeCount).toBe(1);

  // 按 Esc：再关一次
  const KeyboardEventCtor = (
    globalThis as unknown as { KeyboardEvent: new (t: string, o?: object) => Event }
  ).KeyboardEvent;
  (globalThis as unknown as { window: { dispatchEvent: (e: Event) => void } }).window.dispatchEvent(
    new KeyboardEventCtor("keydown", { key: "Escape", bubbles: true }),
  );
  expect(closeCount).toBe(2);

  await m.unmount();
});
