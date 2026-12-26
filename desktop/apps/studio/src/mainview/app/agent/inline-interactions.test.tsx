import { Window } from "happy-dom";
import { mock, test as bunTest } from "bun:test";
import type { QueryClient as QueryClientType } from "@tanstack/react-query";

/** 用显式导入的 test，避免依赖注入的全局名。 */
const test = bunTest;

/**
 * 提问卡（QuestionPendingCard）「上一题」链路的回归测试。
 *
 * 背景：曾引入 isNavigatingBack flag 让「返回后改选」不自动前进，且只在
 * commit 前进时重置——审查后按「返回后改选立即自动前进」的语义整个移除。
 * 必须成立的行为：
 *   1. 答第 1 题 → 150ms 自动前进到第 2 题；
 *   2. 点「上一题」回到第 1 题，已选答案被恢复；
 *   3. 回去后改选另一选项 → 仍在 150ms 后自动前进（不被任何 flag 抑制）；
 *   4. 第 2 题点「提交」→ respondAgentQuestion 收到两题的答案。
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
  "HTMLTextAreaElement",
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

/** respondAgentQuestion 收到的最终提交；null = 尚未提交。 */
let submitted: { id: string; answers: string[][] } | null = null;

mock.module("@lib/rpc", () => ({
  rpcClient: {
    respondAgentQuestion: async (args: { id: string; answers: string[][] }) => {
      submitted = args;
      return { ok: true };
    },
  },
}));

const { act, createElement, StrictMode: _StrictMode } = await import("react");
const { createRoot } = await import("react-dom/client");
const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
const { QuestionPendingCard } = await import("./inline-interactions");

let container: HTMLElement;
let root: ReturnType<typeof createRoot>;
let queryClient: QueryClientType;

async function setup() {
  for (const el of Array.from(document.body.children)) el.remove();
  submitted = null;
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  queryClient = new QueryClient({
    defaultOptions: { mutations: { retry: false } },
  });
}

async function renderCard(pending: {
  id: string;
  questions: { question: string; header: string; options: { label: string }[] }[];
}) {
  await act(async () => {
    root.render(
      createElement(
        QueryClientProvider,
        { client: queryClient },
        createElement(QuestionPendingCard, {
          pending: {
            id: pending.id,
            conversationId: 1,
            messageId: null,
            questions: pending.questions,
            createdAt: Date.now(),
            expiresAt: Number.MAX_SAFE_INTEGER,
          },
        }),
      ),
    );
  });
}

/** 组件文本快照，用于断言进度与选项。 */
function bodyText(): string {
  return container.textContent ?? "";
}

function optionButton(label: string): HTMLButtonElement | null {
  return (
    [...container.querySelectorAll<HTMLButtonElement>("button")].find(
      (b) => b.textContent === label,
    ) ?? null
  );
}

function buttonByText(label: string): HTMLButtonElement | null {
  return (
    [...container.querySelectorAll<HTMLButtonElement>("button")].find(
      (b) => b.textContent?.trim() === label,
    ) ?? null
  );
}

async function clickButton(label: string) {
  const btn = optionButton(label) ?? buttonByText(label);
  if (!btn) throw new Error(`button not found: ${label}`);
  await act(async () => {
    btn.click();
    // 单选自动前进是 150ms 的真实定时器
    await new Promise((resolve) => setTimeout(resolve, 200));
  });
}

async function teardown() {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  queryClient.clear();
}

const twoQuestions = {
  id: "q-1",
  questions: [
    { question: "用哪个后端？", header: "后端", options: [{ label: "本地" }, { label: "云端" }] },
    { question: "要联网吗？", header: "网络", options: [{ label: "离线" }, { label: "在线" }] },
  ],
};

test("答第 1 题自动前进，上一题恢复选择，改选仍自动前进，提交带两题答案", async () => {
  await setup();
  try {
    await renderCard(twoQuestions);

    // 初始在第 1 题（1 / 2），「上一题」不出现
    if (!bodyText().includes("第 1 / 2 个问题")) throw new Error("应停在第 1 题");
    if (buttonByText("上一步") && buttonByText("上一步")!.offsetParent !== null) {
      // 上一步按钮只在 index>0 渲染；初始不该有
      throw new Error("第 1 题不应出现「上一步」");
    }

    // 1. 答第 1 题 → 150ms 自动前进
    await clickButton("本地");
    if (!bodyText().includes("第 2 / 2 个问题")) throw new Error("答完第 1 题应自动前进到第 2 题");

    // 2. 回到第 1 题，恢复已选「本地」
    await clickButton("上一步");
    if (!bodyText().includes("第 1 / 2 个问题")) throw new Error("点上一题应回到第 1 题");
    const localBtn = optionButton("本地");
    if (!localBtn || !localBtn.className.includes("border-primary")) {
      throw new Error("回到第 1 题应恢复「本地」的选中态");
    }

    // 3. 改选「云端」→ 仍应 150ms 自动前进（isNavigatingBack 已移除，不再抑制）
    await clickButton("云端");
    if (!bodyText().includes("第 2 / 2 个问题")) {
      throw new Error("返回后改选应立即自动前进到第 2 题");
    }

    // 4. 第 2 题点「提交」→ 两题答案按序提交
    await clickButton("离线");
    await clickButton("提交");
    if (!submitted) throw new Error("提交应调用 respondAgentQuestion");
    if (submitted.id !== "q-1") throw new Error("提交 id 不对: " + submitted.id);
    // 第 1 题最终选「云端」，第 2 题选「离线」
    if (submitted.answers[0]![0] !== "云端") {
      throw new Error("第 1 题答案应是改选后的「云端」: " + JSON.stringify(submitted.answers));
    }
    if (submitted.answers[1]![0] !== "离线") {
      throw new Error("第 2 题答案应是「离线」: " + JSON.stringify(submitted.answers));
    }
  } finally {
    await teardown();
  }
});
