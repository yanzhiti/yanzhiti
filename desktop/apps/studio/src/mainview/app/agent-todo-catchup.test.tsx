import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 待办清单 / 方案任务面板的「推送丢失兜底追平」回归测试。
 *
 * 背景：todo_write / plan-tasks 的界面更新依赖实时推送，而推送会丢（窗口被
 * 系统节流、webview 刷新、信道丢包）—— 事件流早有 4s tail 轮询兜底，这两个
 * 面板此前没有，表现为"Agent 跑完了任务栏还停在旧状态"。
 *
 * 本文件模拟推送完全丢失：后端数据（DB 账本）变了，但从不发推送，断言
 * 兜底轮询能把它追平 —— todos 靠 running 终态的补拉，plan-tasks 靠活跃期
 * 的 refetchInterval。
 *
 * 机制沿用 simulated-user 测试的约定：happy-dom + `mock.module("@lib/rpc")`，
 * handler 做成可变的，测试中段改返回值模拟"后端已变、推送没来"。
 */

const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "location",
  "history",
  "localStorage",
  "sessionStorage",
  "HTMLElement",
  "HTMLDivElement",
  "HTMLButtonElement",
  "HTMLInputElement",
  "HTMLTextAreaElement",
  "HTMLSelectElement",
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

/** 递归安全值：既能当空数组用，也能继续取属性，避免 undefined.map() 崩。 */
function magic(): unknown {
  const fn = function () {} as unknown as Record<string, unknown>;
  return new Proxy(fn, {
    get(_t, prop) {
      if (prop === Symbol.iterator) return function* () {};
      if (prop === "then") return undefined;
      if (prop === "length") return 0;
      if (prop === "map" || prop === "filter" || prop === "slice") return () => [];
      if (prop === "find" || prop === "some" || prop === "every") return () => undefined;
      if (prop === "toString") return () => "";
      if (prop === Symbol.toPrimitive) return () => 0;
      if (prop === "valueOf") return () => 0;
      if (typeof prop === "symbol") return undefined;
      return magic();
    },
    apply() {
      return magic();
    },
  });
}

const RESPONSE_DEFAULTS: Record<string, unknown> = {
  ok: true,
  settings: {},
  models: [],
  items: [],
  list: [],
  data: [],
  documents: [],
  skills: [],
  sessions: [],
  messages: [],
  providers: [],
  servers: [],
  backups: [],
  rows: [],
  entries: [],
  results: [],
  total: 0,
  hasMore: false,
  status: "stopped",
  snapshots: [],
  events: [],
  interactions: [],
  artifacts: [],
  tools: [],
  system: { loadAvg: [0, 0, 0], totalMem: 16e9, freeMem: 8e9, disk: { total: 1e12, free: 5e11 } },
};
const fallbackResponse = new Proxy(RESPONSE_DEFAULTS, {
  get(t, prop) {
    if (prop in t) return t[prop as string];
    return magic();
  },
});

/**
 * 可变 handler：测试中段改写返回值，模拟"后端已变、推送没送到"。
 * calls 记录各方法被调用的次数，用于断言轮询确实发生了。
 */
const handlers: Record<string, (args: unknown) => unknown> = {};
const calls: Record<string, number> = {};

mock.module("@lib/rpc", () => {
  const explicit: Record<string, unknown> = {
    getSettings: async () => ({ settings: {} }),
    getAgentWorkspace: async () => ({ workspace: "" }),
    listConversations: async () => ({ conversations: [] }),
    createAgentSession: async () => ({
      session: {
        id: 1,
        title: "兜底追平测试会话",
        app: "agent",
        modelId: null,
        pinned: 0,
        createdAt: Date.now(),
        updatedAt: Date.now(),
        workspace: "",
        sessionWorkspace: "",
        messageCount: 0,
      },
    }),
    getConversation: async () => ({
      conversation: { id: 1, workspace: "", messageCount: 0 },
      messages: [],
    }),
    getAgentRunState: async () => ({ running: false }),
    sendAgentMessage: async () => ({ ok: true }),
    listAgentTodos: wrap("listAgentTodos"),
    listAgentEvents: wrap("listAgentEvents"),
    getAgentPlanTasks: wrap("getAgentPlanTasks"),
  };
  function wrap(name: string) {
    return async (args: unknown) => {
      calls[name] = (calls[name] ?? 0) + 1;
      const handler = handlers[name];
      return handler ? handler(args) : fallbackResponse;
    };
  }
  return {
    rpcClient: new Proxy(explicit, {
      get(t, prop) {
        if (typeof prop !== "string") return undefined;
        if (prop in t) return t[prop];
        // 未显式 mock 的方法走兜底：记数并返回安全默认值。
        return async (args: unknown) => {
          calls[prop] = (calls[prop] ?? 0) + 1;
          const handler = handlers[prop];
          return handler ? handler(args) : fallbackResponse;
        };
      },
    }),
  };
});

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { AgentWindow } = await import("./agent-screen");
const { AgentPlanTasksPanel } = await import("./agent/plan-tasks-panel");
const { useAgentStore } = await import("@stores/agent");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

async function flush(times = 3) {
  for (let i = 0; i < times; i++) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

/** 轮询等待条件成立（真实定时器，上限 10s）。 */
async function waitFor(cond: () => boolean, timeoutMs = 10_000): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (cond()) return true;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  return cond();
}

const DONE_TODOS = [
  { id: 1, seq: 0, content: "步骤一（已完成）", status: "completed", priority: "high" },
];

test("todos 兜底：todo_write 推送丢失时，running 终态补拉能追平 DB 里的完成态", async () => {
  const problems: string[] = [];
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);

  try {
    useAgentStore.getState().setConversationId(null);
    useAgentStore.getState().setTodos([]);
    handlers.listAgentTodos = () => ({ todos: [] });
    handlers.listAgentEvents = () => ({ events: [] });

    await act(async () => {
      root.render(createElement(QueryClientProvider, { client }, createElement(AgentWindow)));
    });
    await flush(6);
  } catch (err) {
    problems.push(`挂载抛异常: ${String(err).slice(0, 300)}`);
    expect(problems).toEqual([]);
    return;
  }

  if (useAgentStore.getState().conversationId !== 1) {
    problems.push(`会话未激活（conversationId=${useAgentStore.getState().conversationId}）`);
    expect(problems).toEqual([]);
    return;
  }

  // 模拟：agent 执行期间 todo_write 落库（全部完成），但 agentTodos 推送丢了。
  handlers.listAgentTodos = () => ({ todos: DONE_TODOS });

  // 模拟一轮运行结束：running true → false，终态补拉应把完成态追平。
  await act(async () => {
    useAgentStore.getState().setRunningFor(1, true);
  });
  await flush(2);
  await act(async () => {
    useAgentStore.getState().setRunningFor(1, false);
  });

  const synced = await waitFor(() =>
    useAgentStore.getState().todos.some((todo) => todo.status === "completed"),
  );
  if (!synced) {
    problems.push(
      `终态补拉未追平 todos（store.todos=${JSON.stringify(useAgentStore.getState().todos)}）`,
    );
  }

  await act(async () => {
    root.unmount();
  });
  container.remove();
  document.body.innerHTML = "";

  expect(problems).toEqual([]);
}, 60_000);

test("plan-tasks 兜底：状态翻转推送丢失时，活跃期的 refetchInterval 能追平", async () => {
  const problems: string[] = [];
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);

  useAgentStore.setState({ plan: { approvedAt: Date.now(), chars: 42 } });
  handlers.getAgentPlanTasks = () => ({
    tasks: [
      {
        id: 1,
        planConversationId: 1,
        conversationId: 2,
        title: "派生任务A",
        body: "",
        status: "running",
        error: null,
        sortOrder: 0,
        createdAt: Date.now(),
        updatedAt: Date.now(),
      },
    ],
    maxParallel: 2,
  });

  try {
    await act(async () => {
      root.render(
        createElement(
          QueryClientProvider,
          { client },
          createElement(AgentPlanTasksPanel, { conversationId: 1 }),
        ),
      );
    });
    await flush(4);
  } catch (err) {
    problems.push(`挂载抛异常: ${String(err).slice(0, 300)}`);
    expect(problems).toEqual([]);
    return;
  }

  const firstCalls = calls.getAgentPlanTasks ?? 0;
  if (firstCalls < 1) problems.push("面板挂载后没有取过任务列表");
  if (!document.body.textContent?.includes("派生任务A")) problems.push("任务标题未渲染");

  // 模拟：任务在后台跑完落库（done），但 agentPlanTasksChanged 推送丢了。
  handlers.getAgentPlanTasks = () => ({
    tasks: [
      {
        id: 1,
        planConversationId: 1,
        conversationId: 2,
        title: "派生任务A",
        body: "",
        status: "done",
        error: null,
        sortOrder: 0,
        createdAt: Date.now(),
        updatedAt: Date.now(),
      },
    ],
    maxParallel: 2,
  });

  // 没有任何推送 / invalidate：只能靠活跃期轮询追平。
  const refetched = await waitFor(() => (calls.getAgentPlanTasks ?? 0) > firstCalls, 12_000);
  if (!refetched) {
    problems.push(`活跃期未发生兜底重取（getAgentPlanTasks 调用数=${calls.getAgentPlanTasks}）`);
  }

  await act(async () => {
    root.unmount();
  });
  container.remove();
  document.body.innerHTML = "";
  useAgentStore.setState({ plan: null });

  expect(problems).toEqual([]);
}, 60_000);
