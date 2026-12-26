import { afterAll, afterEach, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 流式渲染性能基准（棘轮 / Ratchet）
 *
 * 方法论来源：docs/performance-optimization-guide.md
 * 「只要能量出来，就能变快」—— 用确定性计数（组件渲染次数）而非真实耗时，
 * 同一输入恒定不变，适合做 CI 棘轮：数字只许降不许升。
 *
 * 测量方式：模拟 N 个 token 流入 StreamBatcher → flush → appendBatch → store 更新
 * → 父组件重渲染 → Markdown 渲染。计 Markdown 组件渲染次数。
 *
 * 优化记录：
 * - 2026-10-14 基线建立：50 token 直写 appendChunk → 50 次 Markdown 渲染（1:1 无合并）
 * - 2026-10-14 帧合并上线：50 token 经 StreamBatcher 合并为 1 次 flush → 1 次渲染
 *
 * 棘轮规则：优化后手动调低 BASELINE 常量，数字只许降不许升。
 */

// ── happy-dom 环境（与 message.test.tsx 同款）──
const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "HTMLElement",
  "Element",
  "Node",
  "Text",
  "MutationObserver",
  "CustomEvent",
  "Event",
  "ResizeObserver",
  "getComputedStyle",
] as const;
const savedGlobals = new Map<string, unknown>();
for (const key of DOM_GLOBALS) {
  const value = (dom as unknown as Record<string, unknown>)[key];
  if (value === undefined) continue;
  savedGlobals.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = value;
}
(globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

// ── 计数器：Markdown 渲染次数（棘轮指标）──
let markdownRenderCount = 0;

// Mock Markdown 组件：不渲染真实 Streamdown（那会拖慢测试且引入环境依赖），
// 只计渲染次数——每次渲染 = 一次全量 markdown 重解析。
mock.module("@components/markdown", () => ({
  Markdown: function MarkdownSpy() {
    markdownRenderCount += 1;
    return null; // 不需要真实 DOM 节点，只计数
  },
}));

// RPC 空壳（渲染消息组件会连带加载 RPC 客户端）
mock.module("@lib/rpc", () => ({ rpcClient: {} }));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { AgentAssistantMessage } = await import("./message");
const { useChatStore } = await import("@stores/chat");
const { StreamBatcher } = await import("@lib/stream-batcher");
type AgentEventRow = import("../../../bun/agent").AgentEventRow;

const CONVERSATION_ID = 1;
const MESSAGE_ID = 42;

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

afterEach(async () => {
  if (mounted) {
    const { root } = mounted;
    mounted = null;
    await act(async () => {
      root.unmount();
    });
  }
  for (const el of Array.from(document.body.children)) el.remove();
  useChatStore.getState().setActiveConversation(null);
  useChatStore.getState().setActiveMessages([]);
  useChatStore.getState().setStreaming(false);
  markdownRenderCount = 0;
});

let mounted: { root: ReturnType<typeof createRoot>; container: HTMLElement } | null = null;

/**
 * 渲染一条流式中的助手消息，返回容器。
 * 消息内容从 store 的 activeMessages 读（模拟真实链路：
 * batcher flush → appendBatch → store 更新 → 父组件重渲染 → message prop 变化）。
 */
async function renderStreamingMessage() {
  useChatStore.getState().setActiveConversation(CONVERSATION_ID);
  useChatStore.getState().setActiveMessages([
    {
      id: MESSAGE_ID,
      conversationId: CONVERSATION_ID,
      role: "assistant",
      content: "",
      createdAt: Date.now(),
    },
  ]);
  useChatStore.getState().setStreaming(true);

  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  mounted = { root, container };

  await act(async () => {
    root.render(
      createElement(QueryClientProvider, { client }, createElement(StreamingMessageBridge, null)),
    );
  });
  return container;
}

/**
 * 桥接组件：从 store 读最新消息并传给 AgentAssistantMessage。
 * 真实链路里这一层是 AgentConversation（读 activeMessages → map 渲染），
 * 这里最小化到单条消息，排除侧栏 / 输入框等无关重渲染。
 */
function StreamingMessageBridge() {
  const messages = useChatStore((s) => s.activeMessages);
  const streaming = useChatStore((s) => s.streaming);
  const msg = messages.find((m) => m.id === MESSAGE_ID);
  if (!msg) return null;
  return createElement(AgentAssistantMessage, {
    message: msg,
    conversationId: CONVERSATION_ID,
    events: [] as AgentEventRow[],
    streaming,
  });
}

// ── 棘轮基线 ──
// 帧合并后：N 个 token 经 StreamBatcher 合并为 1 次 flush → 1 次 Markdown 渲染。
// 优化前基线是 TOKEN_COUNT（50），现在拧紧到 1。
// 如果未来回归（每 token 直写 store），这个数字会弹回 50，测试立刻红。
const TOKEN_COUNT = 50;
const BASELINE_MARKDOWN_RENDERS = 1; // 帧合并后：一帧一次渲染

test("流式 N 个 token 经帧合并 → Markdown 渲染次数 ≤ 棘轮基线", async () => {
  await renderStreamingMessage();
  // 初始内容为空 → tail 为空 → Markdown 未渲染
  expect(markdownRenderCount).toBe(0);

  // 模拟真实链路：RPC chatChunk → batcher.push（缓冲，不触发 store 更新）
  const batcher = new StreamBatcher((entries) => {
    const store = useChatStore.getState();
    for (const e of entries) {
      store.appendBatch(e.conversationId, e.messageId, e.content, e.reasoning);
    }
  });

  const token = "这是测试用的中文token，模拟流式输出。";
  for (let i = 0; i < TOKEN_COUNT; i++) {
    batcher.push(CONVERSATION_ID, MESSAGE_ID, token, "content");
  }

  // push 阶段：token 全在缓冲区，store 未更新，Markdown 未渲染
  expect(markdownRenderCount).toBe(0);

  // 模拟 rAF 触发：一次 flush 把 50 个 token 合并写入 store
  await act(async () => {
    batcher.flush();
  });

  // 棘轮断言：帧合并后 50 token → 1 次 Markdown 渲染
  expect(markdownRenderCount).toBeLessThanOrEqual(BASELINE_MARKDOWN_RENDERS);

  console.log(
    `[perf-baseline] ${TOKEN_COUNT} tokens → Markdown renders: ${markdownRenderCount} (ratchet: ≤${BASELINE_MARKDOWN_RENDERS})`,
  );
});

test("多帧流入：每帧 flush 一次 → 渲染次数 = 帧数（而非 token 数）", async () => {
  await renderStreamingMessage();
  expect(markdownRenderCount).toBe(0);

  const batcher = new StreamBatcher((entries) => {
    const store = useChatStore.getState();
    for (const e of entries) {
      store.appendBatch(e.conversationId, e.messageId, e.content, e.reasoning);
    }
  });

  const token = "帧合并测试token。";
  const FRAMES = 5;
  const TOKENS_PER_FRAME = 10;

  for (let f = 0; f < FRAMES; f++) {
    for (let i = 0; i < TOKENS_PER_FRAME; i++) {
      batcher.push(CONVERSATION_ID, MESSAGE_ID, token, "content");
    }
    await act(async () => {
      batcher.flush();
    });
  }

  // 5 帧 × 10 token = 50 token，但只有 5 次 Markdown 渲染
  expect(markdownRenderCount).toBe(FRAMES);
});

test("已完成消息（非流式）内容不变 → Markdown 不重渲染", async () => {
  // 非流式场景：消息内容固定，不应触发 Markdown 重渲染
  useChatStore.getState().setActiveConversation(CONVERSATION_ID);
  useChatStore.getState().setActiveMessages([
    {
      id: MESSAGE_ID,
      conversationId: CONVERSATION_ID,
      role: "assistant",
      content: "这是一条已完成的消息。",
      createdAt: Date.now(),
    },
  ]);
  useChatStore.getState().setStreaming(false);

  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  mounted = { root, container };

  await act(async () => {
    root.render(
      createElement(QueryClientProvider, { client }, createElement(StreamingMessageBridge, null)),
    );
  });

  const rendersAfterMount = markdownRenderCount;

  // 触发一次无关的 store 更新（不改变消息内容）
  await act(async () => {
    useChatStore.getState().setPendingPrompt("无关更新");
  });

  // 非流式 + 内容不变 → Markdown 渲染次数不应增加
  expect(markdownRenderCount).toBe(rendersAfterMount);
});
