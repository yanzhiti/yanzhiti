import { afterAll, afterEach, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 执行轨迹的运行态 —— 这是"它还在干活吗"在界面上唯一的线索。
 *
 * 已发生的问题：跑动中的轨迹和跑完的轨迹长得一模一样（同样的标题、同样的绿点），
 * 中间几秒没有新事件时更是彻底静止，旁观者分不出它是还在执行还是已经收工。
 * 这里钉住四件事：
 *   1. 跑动中标题带「处理中 · N 秒」，且没有任何新事件时秒数自己往前走；
 *   2. 没有工具在跑时，轨迹末尾有一条"还在干活"的转圈行；
 *   3. 工具自己那行在转圈时不再叠加一条（同一时刻只留一处动画）；
 *   4. 跑完：标题变「已处理 · N 秒」，转圈全部消失。
 */

// happy-dom 提供真实 DOM（定时器 / 查询选择器都要用），afterAll 还原全局。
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
] as const;
const savedGlobals = new Map<string, unknown>();
for (const key of DOM_GLOBALS) {
  const value = (dom as unknown as Record<string, unknown>)[key];
  if (value === undefined) continue;
  savedGlobals.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = value;
}
(globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

// 渲染这条消息会连带加载 RPC 客户端（Electroview 需要浏览器环境），这里给个空壳。
// 复制回落测试会用到 webviewClipboardWrite（主进程剪贴板桥），用数组记录调用。
const bridgeWriteCalls: string[] = [];
mock.module("@lib/rpc", () => ({
  rpcClient: {
    webviewClipboardWrite: async ({ text }: { text: string }) => {
      bridgeWriteCalls.push(text);
      return { ok: true };
    },
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { AgentAssistantMessage } = await import("./message");
const { useChatStore } = await import("@stores/chat");
const { translate } = await import("../../../shared/i18n");
type AgentEventRow = import("../../../bun/agent").AgentEventRow;

const zh = (key: string, params?: Record<string, string>) => translate("zh", key, params);
const MESSAGE_ID = 10;
const CONVERSATION_ID = 1;

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

afterEach(async () => {
  // 必须卸载：计时器（秒数跳动）不停的话，React 的调度会在 DOM 全局被还原之后再跑一次。
  if (mounted) {
    const { root } = mounted;
    mounted = null;
    await act(async () => {
      root.unmount();
    });
  }
  for (const el of Array.from(document.body.children)) el.remove();
  useChatStore.getState().setActiveConversation(null);
});

/** 当前挂着的这棵树（afterEach 负责卸载）。 */
let mounted: { root: ReturnType<typeof createRoot>; container: HTMLElement } | null = null;

let nextEventId = 1;
function event(overrides: Partial<AgentEventRow> & { kind: AgentEventRow["kind"] }): AgentEventRow {
  return {
    id: nextEventId++,
    conversationId: CONVERSATION_ID,
    messageId: MESSAGE_ID,
    toolName: "bash",
    args: JSON.stringify({ command: "ls" }),
    output: "",
    isError: 0,
    subagentId: null,
    toolCallId: null,
    createdAt: Date.now(),
    ...overrides,
  };
}

/** 跑动中的一轮：起点按第一条事件算（刷新窗口后就只有这一份时间可用）。 */
const startedAgo = (ms: number) => Date.now() - ms;

async function renderMessage({
  events = [],
  streaming,
  content = "",
}: {
  events?: AgentEventRow[];
  streaming: boolean;
  content?: string;
}) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const root = createRoot(container);
  mounted = { root, container };
  await act(async () => {
    root.render(
      createElement(
        QueryClientProvider,
        { client },
        createElement(AgentAssistantMessage, {
          message: {
            id: MESSAGE_ID,
            conversationId: CONVERSATION_ID,
            role: "assistant" as const,
            content,
            createdAt: startedAgo(3000),
          },
          conversationId: CONVERSATION_ID,
          events,
          streaming,
        }),
      ),
    );
  });
  return container;
}

const label = (container: HTMLElement) =>
  container.querySelector(".tool-group-label")?.textContent ?? "";
/** 标题里的秒数（「处理中 · 3.0 秒」→ 3.0）。 */
function secondsOf(container: HTMLElement): number {
  const match = /·\s*([\d.]+)\s*/.exec(label(container));
  if (!match) throw new Error(`标题里没有秒数：${label(container)}`);
  return Number(match[1]);
}

/**
 * 等到标题里的秒数真的往前走（静默期里没有新事件、没有新正文）。
 *
 * 不能写死"睡 1200ms 再看"：秒数由 1s 的 interval 驱动，全量套件并行时定时器
 * 被拖慢就会错过那一跳，测试假红——而产品行为（秒数自己在走）其实是对的。
 * 这里改成轮询到它跳动为止，超时仍未动才算真失败。
 */
async function waitForSecondsToAdvance(
  container: HTMLElement,
  from: number,
  timeoutMs = 8000,
): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 200));
    });
    if (secondsOf(container) > from) return true;
  }
  return false;
}

test("跑动中标题报「处理中 · N 秒」，静默期里秒数自己往前走", async () => {
  const container = await renderMessage({
    streaming: true,
    events: [
      event({ kind: "tool_start", createdAt: startedAgo(3000) }),
      event({ kind: "tool_end", createdAt: startedAgo(2500) }),
    ],
  });

  // 秒数取界面上真实渲染出的值再回填模板，不写死 "3.0 秒"：startedAgo(3000) 之后
  // 只要渲染耗时超过 50ms（并行跑全量套件时很常见）就显示 3.1，写死会假红。
  const first = secondsOf(container);
  expect(first).toBeGreaterThanOrEqual(3);
  expect(first).toBeLessThan(4);
  expect(label(container)).toContain(
    zh("chat.working.duration", { duration: `${first.toFixed(1)} 秒` }),
  );

  // 什么都不发生（没有新事件、没有新正文）：秒数也得继续走 —— 等模型决定
  // 下一步的那几秒正是最像"卡死了"的时候。
  expect(await waitForSecondsToAdvance(container, first)).toBe(true);
  expect(label(container)).toContain(
    zh("chat.working.duration", { duration: `${secondsOf(container).toFixed(1)} 秒` }),
  );
});

test("没有工具在跑：轨迹末尾有一条「正在工作中」的转圈行", async () => {
  const container = await renderMessage({
    streaming: true,
    events: [
      event({ kind: "tool_start", createdAt: startedAgo(3000) }),
      event({ kind: "tool_end", createdAt: startedAgo(2500) }),
    ],
  });

  const tail = container.querySelector(".working-indicator");
  expect(tail?.textContent).toContain(zh("agent.working"));
  expect(container.querySelectorAll(".tool-spinner").length).toBe(1); // 标题那一个
});

/**
 * 回合刚开跑：行已经建好，一个字、一条事件都还没有（建会话 / 起推理服务 / 模型加载中）。
 *
 * 这正是"点发送之后立刻要给出反馈"的那一屏 —— 界面此前要等第一个增量才建得出这条
 * 消息，这几十秒里屏幕上什么都没有，看着就是程序挂了。这一行必须有「处理中 · N 秒」
 * 与末尾的转圈行，且秒数自己在走。
 */
test("回合刚开跑（无正文无事件）：也有「处理中 · N 秒」和转圈行，秒数自己在走", async () => {
  const container = await renderMessage({ streaming: true });

  expect(container.querySelector(".run-status")).not.toBeNull();
  expect(container.querySelector(".working-indicator")).not.toBeNull();

  // 同上：秒数按界面真实值断言，别写死 3.0。
  const first = secondsOf(container);
  expect(first).toBeGreaterThanOrEqual(3);
  expect(first).toBeLessThan(4);
  expect(label(container)).toContain(
    zh("chat.working.duration", { duration: `${first.toFixed(1)} 秒` }),
  );

  expect(await waitForSecondsToAdvance(container, first)).toBe(true);
});

test("工具自己那行在转圈时，不再叠加一条（同一时刻只有一处动画）", async () => {
  const container = await renderMessage({
    streaming: true,
    events: [event({ kind: "tool_start", createdAt: startedAgo(1000) })],
  });

  expect(container.querySelector(".working-indicator")).toBeNull();
  // 标题 + 那一行工具：转圈在工具行上
  expect(container.querySelectorAll(".tool-spinner").length).toBe(2);
});

test("跑完：标题变「已处理 · N 秒」，转圈全部消失", async () => {
  await act(async () => {
    useChatStore.getState().setActiveConversation(CONVERSATION_ID);
    useChatStore.getState().setMessageStats(CONVERSATION_ID, MESSAGE_ID, {
      conversationId: CONVERSATION_ID,
      messageId: MESSAGE_ID,
      tokens: 120,
      tokensPerSec: 30,
      elapsedMs: 12_000,
      source: "estimate",
    });
  });

  const container = await renderMessage({
    streaming: false,
    content: "干完了",
    events: [
      event({ kind: "tool_start", createdAt: startedAgo(12_000) }),
      event({ kind: "tool_end", createdAt: startedAgo(11_000) }),
    ],
  });

  expect(label(container)).toBe(zh("chat.worked", { duration: "12.0 秒" }));
  expect(container.querySelectorAll(".tool-spinner").length).toBe(0);
  expect(container.querySelector(".working-indicator")).toBeNull();

  await act(async () => {
    useChatStore.getState().removeMessage(CONVERSATION_ID, MESSAGE_ID);
  });
});

/**
 * 工具行分组（同行里「查阅 · 2 搜索, 1 列表」那一行）。
 *
 * 已发生的问题：一次调研十几个 read / grep，一个调用占一行，时间轴被过程铺满 ——
 * 四十行工具里三十行是 read_file，模型说的话反而要翻半天。这里钉住：相邻同类
 * 收成一行并报出计数、不展开也能从 title 看到文件名、展开后每次调用都还在，
 * 而**单独一次**调用仍走带参数的那一行（收成「查阅 · 1 文件」是净损失）。
 */
const toolCall = (
  toolName: string,
  args: Record<string, unknown>,
  createdAt: number,
  output = "ok",
): AgentEventRow[] => [
  event({ kind: "tool_start", toolName, args: JSON.stringify(args), createdAt }),
  event({ kind: "tool_end", toolName, output, createdAt }),
];

test("分组行：相邻的读取 / 搜索收成一行，报出「2 文件, 1 搜索」", async () => {
  const container = await renderMessage({
    streaming: false,
    content: "看完了。",
    events: [
      ...toolCall("read_file", { path: "src/a.ts" }, startedAgo(4000)),
      ...toolCall("read_file", { path: "src/b.ts" }, startedAgo(3000)),
      ...toolCall("grep", { pattern: "useState" }, startedAgo(2000)),
    ],
  });

  const rows = Array.from(container.querySelectorAll(".msg-timeline .tool-row"));
  expect(rows).toHaveLength(1);
  expect(rows[0]!.textContent).toContain(zh("agent.tool.family.browse"));
  expect(rows[0]!.textContent).toContain("2 文件, 1 搜索");
  // 不展开也知道读了哪些文件（title 里按行列出每次调用的参数）
  const title = rows[0]!.querySelector("button")?.getAttribute("title") ?? "";
  expect(title).toContain("a.ts");
  expect(title).toContain("b.ts");
  expect(title).toContain("useState");
});

test("分组行：点开是每一次调用，各自还能再展开看细节", async () => {
  const container = await renderMessage({
    streaming: false,
    content: "看完了。",
    events: [
      ...toolCall("read_file", { path: "src/a.ts" }, startedAgo(3000)),
      ...toolCall("read_file", { path: "src/b.ts" }, startedAgo(2000)),
    ],
  });

  const head = container.querySelector(".msg-timeline .tool-row-header") as HTMLElement;
  expect(container.querySelectorAll(".msg-timeline .tool-row")).toHaveLength(1);

  await act(async () => {
    head.click();
  });

  const rows = Array.from(container.querySelectorAll(".msg-timeline .tool-row"));
  expect(rows).toHaveLength(3); // 分组行 + 两条成员行
  const text = container.querySelector(".msg-timeline")?.textContent ?? "";
  expect(text).toContain("a.ts");
  expect(text).toContain("b.ts");
});

test("单独一次调用不成组：那一行仍带参数（读到哪个文件）", async () => {
  const container = await renderMessage({
    streaming: false,
    content: "看完了。",
    events: toolCall("read_file", { path: "src/a.ts" }, startedAgo(2000)),
  });

  expect(container.querySelector(".msg-timeline .tool-row-counts")).toBeNull();
  expect(container.querySelector(".msg-timeline")?.textContent).toContain("a.ts");
});

/**
 * list_dir 展开区：输出按文件列表画（目录 / 文件各一个图标），参数直接给路径。
 * 原先是 JSON 参数 + 等宽原文两块代码样，看的人要自己在脑内把每行还原成文件。
 */
test("list_dir 展开区：输出画成文件列表，参数显示路径而非 JSON", async () => {
  const container = await renderMessage({
    streaming: false,
    content: "看完了。",
    events: toolCall(
      "list_dir",
      { path: "src" },
      startedAgo(2000),
      "agent/\nmain.ts\nutils.ts",
    ),
  });

  await act(async () => {
    (container.querySelector(".msg-timeline .tool-row-header") as HTMLElement).click();
  });

  const rows = Array.from(container.querySelectorAll(".tool-file-row"));
  expect(rows).toHaveLength(3);
  expect(rows[0]!.classList.contains("dir")).toBe(true);
  expect(rows[0]!.textContent).toBe("agent");
  expect(rows[1]!.classList.contains("dir")).toBe(false);
  expect(rows[1]!.textContent).toBe("main.ts");
  // 参数块是路径本身，不再是 {"path": ...}
  const detail = container.querySelector(".msg-timeline .tool-row-body")?.textContent ?? "";
  expect(detail).toContain("src");
  expect(detail).not.toContain('"path"');
});

test("分组行：跑动中只要还有一次调用没结果，就还在转圈", async () => {
  const container = await renderMessage({
    streaming: true,
    content: "",
    events: [
      ...toolCall("read_file", { path: "src/a.ts" }, startedAgo(3000)),
      event({
        kind: "tool_start",
        toolName: "grep",
        args: JSON.stringify({ pattern: "x" }),
        createdAt: startedAgo(1000),
      }),
    ],
  });

  const rows = Array.from(container.querySelectorAll(".msg-timeline .tool-row"));
  expect(rows).toHaveLength(1);
  expect(rows[0]!.querySelector(".tool-spinner")).not.toBeNull();
});

/**
 * 子智能体那一行：类型与任务描述各占一格（「子智能体 探索 · 找配置」）。
 *
 * 已发生的问题：写入端在 `subagent_start` 的 output 里拼了 `探索：找配置`，界面上
 * 原样画出来，同一段信息里类型与描述糊在一起；这个前缀是**写入格式**，不该出现在
 * 界面上 —— 类型有结构化参数，老记录才回到前缀。
 */
test("子智能体一行：类型与描述分格，不把 `探索：` 前缀画到界面上", async () => {
  const container = await renderMessage({
    streaming: false,
    content: "调研完了。",
    events: [
      event({
        kind: "subagent_start",
        toolName: "task",
        subagentId: "s1",
        output: "探索：找配置",
        args: JSON.stringify({ subagent_type: "explore", description: "找配置" }),
      }),
      event({ kind: "tool_start", toolName: "grep", subagentId: "s1", args: '{"pattern":"x"}' }),
      event({ kind: "tool_end", toolName: "grep", subagentId: "s1", output: "hit" }),
      event({
        kind: "subagent_end",
        toolName: "task",
        subagentId: "s1",
        output: "完成：配置在 a.ts",
      }),
    ],
  });

  const head = container.querySelector(".subagent-head");
  expect(head?.textContent).toContain(zh("agent.subagent.label"));
  expect(head?.textContent).toContain(zh("agent.subagent.type.explore"));
  expect(head?.textContent).toContain("找配置");
  expect(head?.textContent).not.toContain("探索：");
});

test("子智能体一行：老记录没有结构化参数时，从 `探索：…` 里切出描述与类型", async () => {
  const container = await renderMessage({
    streaming: false,
    content: "调研完了。",
    events: [
      event({
        kind: "subagent_start",
        toolName: "task",
        subagentId: "s1",
        output: "审阅：看这批改动",
      }),
      event({ kind: "subagent_end", toolName: "task", subagentId: "s1", output: "完成" }),
    ],
  });

  const head = container.querySelector(".subagent-head");
  expect(head?.textContent).toContain(zh("agent.subagent.type.review"));
  expect(head?.textContent).toContain("看这批改动");
  expect(head?.textContent).not.toContain("审阅：");
});

/**
 * 时间轴混排：模型说的话与工具调用**按发生顺序**交替。
 *
 * 已发生的问题：一条助手消息的正文在库里是整轮拼接的一整块，界面于是画成
 * "所有工具在上、所有正文在下" —— 看的人根本读不出"它先说了一句、再调工具、
 * 再接着说"这条线。顺序只能靠 `text` 事件还原（见 agent.ts 的 flushStepText），
 * 这里钉住渲染顺序与"尾巴不重复渲染"。
 */
const textEvent = (output: string, overrides: Partial<AgentEventRow> = {}) =>
  event({ kind: "text", toolName: null, output, ...overrides });
const timelineShape = (container: HTMLElement) =>
  Array.from(container.querySelectorAll(".msg-timeline > *")).map((el) =>
    el.classList.contains("timeline-detail") ? "detail" : "text",
  );

test("时间轴：正文 → 工具 → 正文，按发生顺序排（不再工具全在上、正文全在下）", async () => {
  const container = await renderMessage({
    streaming: false,
    content: "先看一眼工作区。看完了，目录就这些。",
    events: [
      textEvent("先看一眼工作区。"),
      event({ kind: "tool_start", toolName: "bash", args: JSON.stringify({ command: "ls" }) }),
      event({ kind: "tool_end", output: "a.ts" }),
      textEvent("看完了，目录就这些。"),
    ],
  });

  // DOM 顺序 = 时间顺序，而不是"所有工具 / 所有正文"两堆。
  expect(timelineShape(container)).toEqual(["text", "detail", "text"]);
  const blocks = Array.from(container.querySelectorAll(".msg-timeline > *"));
  expect(blocks[0]!.textContent).toContain("先看一眼工作区。");
  expect(blocks[1]!.textContent).toContain("ls");
  expect(blocks[2]!.textContent).toContain("看完了，目录就这些。");
});

test("时间轴：还没落成事件的正文当尾巴渲染，且不与事件里的那段重复", async () => {
  const first = "第一步：先看目录。";
  const streaming = "第二步正在写";
  const container = await renderMessage({
    streaming: true,
    content: first + streaming,
    events: [
      textEvent(first),
      event({ kind: "tool_start", toolName: "list_dir" }),
      event({ kind: "tool_end" }),
    ],
  });

  const text = container.querySelector(".msg-timeline")?.textContent ?? "";
  expect(text).toContain(first);
  expect(text).toContain(streaming);
  // 同一句话出现两次 = 事件与尾巴重复渲染（正是要避免的）。
  expect(text.split(first).length - 1).toBe(1);
});

test("时间轴：老消息没有 text 事件时，整条正文照旧渲染（不受混排改动影响）", async () => {
  const container = await renderMessage({
    streaming: false,
    content: "老消息的正文",
    events: [event({ kind: "tool_start" }), event({ kind: "tool_end" })],
  });
  expect(container.querySelector(".msg-timeline")?.textContent).toContain("老消息的正文");
});

test("状态行：跑完显示「已处理 · N 秒」与工具调用次数，工具行按发生顺序在时间轴上", async () => {
  await act(async () => {
    useChatStore.getState().setActiveConversation(CONVERSATION_ID);
    useChatStore.getState().setMessageStats(CONVERSATION_ID, MESSAGE_ID, {
      conversationId: CONVERSATION_ID,
      messageId: MESSAGE_ID,
      tokens: 120,
      tokensPerSec: 30,
      elapsedMs: 12_000,
      source: "estimate",
    });
  });

  const container = await renderMessage({
    streaming: false,
    content: "干完了",
    events: [
      textEvent("先看一眼。"),
      event({ kind: "tool_start", createdAt: startedAgo(11_000) }),
      event({ kind: "tool_end", createdAt: startedAgo(10_000) }),
      textEvent("干完了"),
    ],
  });

  expect(label(container)).toBe(zh("chat.worked", { duration: "12.0 秒" }));
  expect(container.querySelector(".run-status")?.textContent).toContain(
    zh("agent.trace.tools", { count: "1" }),
  );

  await act(async () => {
    useChatStore.getState().removeMessage(CONVERSATION_ID, MESSAGE_ID);
  });
});

test("助手消息操作条：复制后紧接 PDF / HTML / Word，导出组与会话组之间有分隔线", async () => {
  const container = await renderMessage({ streaming: false, content: "一段答案" });
  const buttons = Array.from(
    container.querySelectorAll<HTMLButtonElement>(".msg-actions .msg-action"),
  );
  const labels = buttons.map((b) => b.getAttribute("aria-label") ?? b.getAttribute("title") ?? "");
  expect(labels[0]).toBe(zh("chat.copy"));
  // 用户拍板的顺序：copy → PDF → HTML → Word ┃ regenerate → fork
  expect(labels.slice(1, 4)).toEqual([
    zh("chat.export.pdf"),
    zh("chat.export.html"),
    zh("chat.export.docx"),
  ]);
  expect(labels[4]).toBe(zh("chat.regenerate"));
  expect(labels[5]).toBe(zh("chat.fork"));
  // 低频回流动作只进右键菜单，操作条不变成一排按钮
  expect(labels).not.toContain(zh("chat.export.openInEditor"));
  expect(labels).not.toContain(zh("chat.export.conversation"));
  expect(container.querySelector(".msg-actions .msg-action-sep")).not.toBeNull();
});

// ---------------------------------------------------------------------------
// 复制回落规范：views:// 下 navigator.clipboard 可能不可用（rpc/index.ts 的
// webviewClipboardWrite 注释自证）。消息复制只走 navigator 且静默 catch 的话，
// 用户点复制按钮"没反应"。必须成立：navigator 失败时回落主进程桥。
// ---------------------------------------------------------------------------

/** 把 happy-dom 自带的 navigator.clipboard 换成指定行为的 stub。 */
function stubNavigatorClipboard(mode: "ok" | "throw" | "absent") {
  const value =
    mode === "absent"
      ? undefined
      : {
          writeText: async (text: string) => {
            if (mode === "throw") throw new Error("not allowed");
            return text;
          },
        };
  Object.defineProperty(globalThis.navigator, "clipboard", { value, configurable: true });
}

/** 操作条里的复制按钮。用 CopyIcon 的 lucide 类名定位 —— 语言无关（全量套件里
 * ui-lang store 会被别的测试文件切成英文，aria-label 断言 zh 会找不到按钮）。 */
function copyButton(container: HTMLElement): HTMLButtonElement {
  const btn = Array.from(
    container.querySelectorAll<HTMLButtonElement>(".msg-actions .msg-action"),
  ).find((b) => b.querySelector("svg.lucide-copy"));
  if (!btn) throw new Error("找不到复制按钮");
  return btn;
}

test("消息复制：navigator.clipboard 可用时直接写，不触碰桥", async () => {
  stubNavigatorClipboard("ok");
  bridgeWriteCalls.length = 0;
  const container = await renderMessage({ streaming: false, content: "直接复制" });
  await act(async () => {
    copyButton(container).click();
  });
  expect(bridgeWriteCalls).toHaveLength(0);
});

test("消息复制：navigator.clipboard 失败时回落主进程桥", async () => {
  stubNavigatorClipboard("throw");
  bridgeWriteCalls.length = 0;
  const container = await renderMessage({ streaming: false, content: "桥接复制的内容" });
  await act(async () => {
    copyButton(container).click();
  });
  expect(bridgeWriteCalls).toEqual(["桥接复制的内容"]);
});
