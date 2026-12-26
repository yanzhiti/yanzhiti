import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 模拟用户在**核心聊天主屏（AgentWindow）**里走一遍最典型的流程：
 *   打开应用 → 自动建/复用会话 → 在输入框打字 → 点「发送」→ 用户消息气泡出现。
 *
 * 这是其它 *simulated-user 文件没覆盖到的盲区（它们扫了 14 个页面 + 设置页，
 * 但没碰聊天主工作区）。聊天是用户每天真正在用的核心路径，白屏问题又最容易让人
 * 怀疑"前端挂了"，所以单独补一条端到端式的交互验证。
 *
 * 机制沿用项目既有约定：happy-dom 装 DOM + `mock.module("@lib/rpc")` 用显式 handler
 * 兜底已知方法、未知方法走 Proxy 安全默认值（避免"某方法没 mock"被误判成页面崩溃）；
 * 真正信号是 act() 里抛异常、渲染出 i18n 裸 key、渲染出 undefined/NaN/[object Object]。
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
  system: { loadAvg: [0, 0, 0], totalMem: 16e9, freeMem: 8e9, disk: { total: 1e12, free: 5e11 } },
};
const fallbackResponse = new Proxy(RESPONSE_DEFAULTS, {
  get(t, prop) {
    if (prop in t) return t[prop as string];
    return magic();
  },
});

mock.module("@lib/rpc", () => {
  const explicit: Record<string, unknown> = {
    getSettings: async () => ({ settings: {} }),
    getAgentWorkspace: async () => ({ workspace: "" }),
    listConversations: async () => ({ conversations: [] }),
    // 自动建会话流程的返回：activateNewSession 需要 id/title/createdAt/updatedAt/sessionWorkspace。
    createAgentSession: async () => ({
      session: {
        id: 1,
        title: "模拟用户测试会话",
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
    listAgentEvents: async () => ({ events: [] }),
    getAgentRunState: async () => ({ running: false }),
    listAgentInteractions: async () => ({ interactions: [] }),
    listAgentTodos: async () => ({ todos: [] }),
    listAgentArtifacts: async () => ({ artifacts: [] }),
    getAgentGoal: async () => ({ goal: null }),
    getAgentPlan: async () => ({ plan: null }),
    listAgentSnapshots: async () => ({ snapshots: [] }),
    listAgentTools: async () => ({ tools: [] }),
    sendAgentMessage: async () => ({ ok: true }),
    updateSettings: async () => ({ settings: {} }),
    stopAgentRun: async () => ({ ok: true }),
    selectChatModel: async () => ({ ok: true }),
    compactAgentConversation: async () => ({
      ok: true,
      dropped: 0,
      tokensBefore: 0,
      tokensAfter: 0,
    }),
    followUpAgentMessage: async () => ({ ok: true }),
    setAgentSessionWorkspace: async () => ({ ok: true }),
    openDirectoryDialog: async () => ({ path: "" }),
    openFileDialog: async () => ({ paths: [] }),
    stageChatImages: async () => ({ images: [] }),
    stageChatFiles: async () => ({ files: [] }),
    discardChatImage: async () => ({ ok: true }),
    getProxyStatus: async () => ({
      mode: "system" as const,
      url: "",
      source: "none" as const,
      allowLocalNetwork: true,
      systemUrl: "",
      pacUrl: null,
      exceptions: [],
    }),
    testProxy: async () => ({ ok: true, url: "", source: "none" }),
    getServerStats: async () => ({
      sessionStartedAt: Date.now(),
      serverStartedAt: 0,
      prefillTokens: 0,
      generationTokens: 0,
      requests: 0,
      prefillTokensPerSec: 0,
      generationTokensPerSec: 0,
      activeModels: [],
      system: {
        loadAvg: [0, 0, 0],
        totalMem: 16e9,
        freeMem: 8e9,
        disk: { total: 1e12, free: 5e11 },
      },
      modelsSize: 0,
      gpus: [],
    }),
    getServerStatus: async () => ({ status: "stopped" as const }),
    listServedModels: async () => ({ models: [] }),
  };
  return {
    rpcClient: new Proxy(explicit, {
      get(t, prop) {
        if (typeof prop !== "string") return undefined;
        if (prop in t) return t[prop];
        return async () => fallbackResponse;
      },
    }),
  };
});

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { AgentWindow } = await import("../agent-screen");
const { useChatStore } = await import("@stores/chat");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

const I18N_KEY_RE =
  /\b(?:settings|kb|agent|skills|memory|models|gateway|market|usage|backup|proxy|common|ui|chat|voice|video|image|translate|prompt|automations|dashboard|terminal|menu|dialog|error)\.[a-zA-Z][a-zA-Z0-9]*(?:\.[a-zA-Z][a-zA-Z0-9]*)+\b/;
const DIRTY_RE = /\b(?:undefined|NaN|\[object Object\])\b/;

async function flush(times = 3) {
  for (let i = 0; i < times; i++) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
  }
}

/**
 * 给受控输入框赋值：必须走「原生 value setter + 派发 input 事件」，否则 React 的
 * 受控组件追踪器看不到变化，onChange 不触发、state 不更新（直接 `el.value = x` 无效）。
 */
function setNativeValue(el: HTMLTextAreaElement | HTMLInputElement, value: string) {
  const w = window as unknown as Record<string, any>;
  const proto = w.HTMLTextAreaElement?.prototype ?? w.HTMLInputElement?.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
  if (setter) setter.call(el, value);
  else (el as HTMLTextAreaElement).value = value;
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

test("模拟用户走核心聊天流：自动建会话→输入→发送→用户消息出现，全程不崩/不漏脏值", async () => {
  const problems: string[] = [];
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);

  try {
    await act(async () => {
      root.render(createElement(QueryClientProvider, { client }, createElement(AgentWindow)));
    });
    // 等待自动建会话（listConversations → createAgentSession → activateNewSession → 切到会话 1）
    await flush(6);
  } catch (err) {
    problems.push(`挂载/自动建会话就抛异常: ${String(err).slice(0, 300)}`);
    expect(problems).toEqual([]);
    return;
  }

  const initialText = document.body.textContent ?? "";
  if (initialText.trim().length === 0) problems.push("初始渲染出空内容（可能是白屏信号）");
  const initKey = initialText.match(I18N_KEY_RE);
  if (initKey) problems.push(`初始渲染出 i18n 裸 key: ${initKey[0]}`);
  const initDirty = initialText.match(DIRTY_RE);
  if (initDirty) problems.push(`初始渲染出脏值: ${initDirty[0]}`);

  // 输入框（受控）与发送按钮必须存在
  const textarea = document.querySelector("textarea.composer-input") as HTMLTextAreaElement | null;
  const sendBtn = document.querySelector("button.send-btn") as HTMLButtonElement | null;
  if (!textarea) problems.push("找不到输入框 textarea.composer-input");
  if (!sendBtn) problems.push("找不到发送按钮 button.send-btn");

  // 模拟用户打字
  const SAMPLE = "模拟用户：你好，这是一次前端模拟测试";
  if (textarea) {
    try {
      await act(async () => {
        setNativeValue(textarea, SAMPLE);
      });
      await flush();
    } catch (err) {
      problems.push(`在输入框打字抛异常: ${String(err).slice(0, 200)}`);
    }
  }

  // 发送按钮在输入后应当可用（canSend = 输入非空 && !busy）
  if (sendBtn) {
    if (sendBtn.disabled) problems.push("输入后发送按钮仍 disabled（canSend 未生效）");
    try {
      await act(async () => {
        sendBtn.click();
      });
      await flush(4);
    } catch (err) {
      problems.push(`点击发送抛异常: ${String(err).slice(0, 200)}`);
    }
  }

  // 核心断言：发送后 store 里应出现一条用户消息，且内容出现在 DOM
  const messages = useChatStore.getState().activeMessages;
  const userMsg = messages.find(
    (m) => m.role === "user" && (m.content ?? "").includes("前端模拟测试"),
  );
  if (!userMsg) {
    problems.push(`发送后 store 未出现用户消息（activeMessages 长度=${messages.length}）`);
  }
  const afterText = document.body.textContent ?? "";
  if (!afterText.includes("前端模拟测试")) {
    problems.push("发送后 DOM 未渲染出用户输入内容（消息气泡没出现）");
  }
  const afterDirty = afterText.match(DIRTY_RE);
  if (afterDirty) problems.push(`交互后渲染出脏值: ${afterDirty[0]}`);
  const afterKey = afterText.match(I18N_KEY_RE);
  if (afterKey) problems.push(`交互后渲染出 i18n 裸 key: ${afterKey[0]}`);

  await act(async () => {
    root.unmount();
  });
  container.remove();
  document.body.innerHTML = "";

  expect(problems).toEqual([]);
  // 自动建会话 + 多轮 flush + 交互，远超 bun 默认 5s 单测上限，显式放宽。
}, 120_000);
