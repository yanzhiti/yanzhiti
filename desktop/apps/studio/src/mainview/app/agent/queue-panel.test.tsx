import { afterAll, afterEach, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 队列操作竞态回归（#20）。
 *
 * 已发生的问题：旧实现的「立即插话」按钮在 mutationFn 闭包里重读 messages 数组，
 * refetchInterval 2s 刷新后 messages[index] 可能指向不同消息或 undefined ——
 * 用户想执行消息 B，实际发出去的是别的内容或空内容。
 *
 * 修复后整条链路按落库行 id 寻址：列表返回 {id, content}，执行 / 移除都只传 id，
 * 内容与定位由后端按自己的权威队列解析。前端闭包里不再携带内容，即使队列在
 * 轮询窗口内变化也不会错位。这里钉住：点某行的「立即执行」时，后端收到的是
 * 那一行的稳定 id。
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

/** 记录 runQueuedAgentMessage 收到的参数。 */
let runCalls: { conversationId: number; id: number }[] = [];

/** 队列数据：第一次返回两条，后续 refetch 只返回一条（模拟 A 被消费掉）。 */
let queueCallCount = 0;
let queueMessages: { id: number; content: string }[] = [
  { id: 11, content: "消息A" },
  { id: 12, content: "消息B" },
];

mock.module("@lib/rpc", () => ({
  rpcClient: {
    listQueuedAgentMessages: async () => {
      queueCallCount++;
      return { messages: queueMessages };
    },
    removeQueuedAgentMessage: async () => {
      // 模拟 remove 后队列刷新：A 被删了，只剩 B
      queueMessages = [{ id: 12, content: "消息B" }];
      return { messages: queueMessages };
    },
    runQueuedAgentMessage: async (params: { conversationId: number; id: number }) => {
      runCalls.push(params);
      return { ok: true };
    },
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { AgentQueuePanel } = await import("./queue-panel");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

afterEach(() => {
  runCalls = [];
  queueCallCount = 0;
  queueMessages = [
    { id: 11, content: "消息A" },
    { id: 12, content: "消息B" },
  ];
  if (mounted) {
    const { root } = mounted;
    mounted = null;
    act(() => {
      root.unmount();
    });
  }
  for (const el of Array.from(document.body.children)) el.remove();
});

let mounted: { root: ReturnType<typeof createRoot>; container: HTMLElement } | null = null;

function renderQueuePanel() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchInterval: false },
      mutations: { retry: false },
    },
  });
  const root = createRoot(container);
  act(() => {
    root.render(
      createElement(
        QueryClientProvider,
        { client: queryClient },
        createElement(AgentQueuePanel, { conversationId: 1 }),
      ),
    );
  });
  mounted = { root, container };
  return { root, container };
}

test("点「立即执行」传的是该行的稳定 id，不受队列刷新影响（#20 回归）", async () => {
  const { container } = renderQueuePanel();

  // 等队列数据加载
  await act(async () => {
    await new Promise((r) => setTimeout(r, 100));
  });

  // 面板默认折叠，先点头部展开
  const headButton = container.querySelector(".composer-panel-head") as HTMLButtonElement;
  await act(async () => {
    headButton.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 50));
  });

  // 队列有两条消息，每条有 run + remove 两个按钮，共 4 个（在 panel body 内）
  // DOM 顺序：runA(0), removeA(1), runB(2), removeB(3)
  const allButtons = Array.from(
    container.querySelectorAll(".composer-panel-body button"),
  ) as HTMLButtonElement[];
  expect(allButtons.length).toBe(4);

  // 点第二条消息的「立即执行」按钮（index 2 = id 12「消息B」那行）
  const runButtonB = allButtons[2]!;

  await act(async () => {
    runButtonB.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 100));
  });

  // 后端收到的必须是「消息B」那行的 id（12），而不是下标或闭包重读的内容
  expect(runCalls).toHaveLength(1);
  expect(runCalls[0]).toEqual({ conversationId: 1, id: 12 });
});
