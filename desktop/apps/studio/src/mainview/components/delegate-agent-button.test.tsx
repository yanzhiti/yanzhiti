import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 「转给 Agent 安装」共用按钮的链路回归。
 *
 * 锁的行为：点击按钮 → 创建新 Agent 会话 → 模式切 Goal → 任务描述（含步骤 /
 * 验收标准 / 失败原因）注入 pendingPrompt → 导航到 Agent 页面。
 * 这是所有引擎安装失败逃生口的共用链路（语音 / 通话 / OCR / 本地模型 / 设置），
 * 按钮只是薄壳，链路断在哪一环，哪个页面的兜底就失效。
 *
 * happy-dom 提供 DOM（Button 是 Radix 系），afterAll 还原全局。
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

/** createAgentSession 调用记录。 */
const createdSessions: Array<Record<string, unknown>> = [];

mock.module("@lib/rpc", () => ({
  rpcClient: {
    createAgentSession: async (p: Record<string, unknown>) => {
      createdSessions.push(p);
      return {
        session: {
          id: 42,
          title: "",
          workspace: "",
          sessionWorkspace: null,
          archived: false,
          pinned: false,
          running: false,
          createdAt: Date.now(),
          updatedAt: Date.now(),
          messageCount: 0,
        },
      };
    },
  },
}));

// providers 顶层会建 QueryClient 并拉起 UI 组件树；链路只用到 invalidateQueries，mock 掉。
// Providers 组件本身也得有（mock.module 是整体替换 + 进程级生效，缺导出会毒化
// 之后加载的测试文件 —— 见 mock-hygiene.test.ts 的规矩）。
mock.module("@components/providers", () => ({
  queryClient: { invalidateQueries: () => {} },
  Providers: ({ children }: { children: React.ReactNode }) => children,
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { DelegateAgentButton } = await import("./delegate-agent-button");
const { useChatStore } = await import("@stores/chat");
const { useAgentStore } = await import("@stores/agent");
const { useAppStore } = await import("@stores/app");

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

async function renderButton() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(DelegateAgentButton, { target: "whisper", context: { error: "下载超时" } }),
    );
  });
  return {
    clickDelegate: async () => {
      const btn = [...document.querySelectorAll("button")].find((b) =>
        (b.textContent ?? "").includes("转给 Agent"),
      );
      expect(btn).not.toBeUndefined();
      await act(async () => {
        btn!.click();
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0));
      });
    },
    cleanup: async () => {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

test("点击后建新会话并切到 Goal 模式、导航到 Agent", async () => {
  useAgentStore.getState().setMode("agent");
  useAppStore.getState().setActiveApp("voice");
  const { clickDelegate, cleanup } = await renderButton();

  await clickDelegate();

  expect(createdSessions.length).toBe(1);
  expect(useAgentStore.getState().mode).toBe("goal");
  expect(useAppStore.getState().activeApp).toBe("agent");
  await cleanup();
});

test("任务描述含步骤 / 验收标准 / 失败原因（Goal 模式第一轮就能开干）", async () => {
  useChatStore.getState().setPendingPrompt(null as unknown as string);
  const { clickDelegate, cleanup } = await renderButton();

  await clickDelegate();

  const prompt = useChatStore.getState().pendingPrompt ?? "";
  // 引擎与平台包名写进了步骤（装错位置应用识别不到）。
  expect(prompt).toContain("whisper.cpp");
  expect(prompt).toContain("whisper-bin-x64.zip");
  // 结构化的 Goal 任务段落。
  expect(prompt).toContain("步骤建议");
  expect(prompt).toContain("验收标准");
  // 失败原因拼进了「遇到的错误」。
  expect(prompt).toContain("下载超时");
  // 落盘目录提示（Agent 需要知道装到哪）。
  expect(prompt).toContain("engines/whispercpp");
  await cleanup();
});

test("每个 target 都有专属模板（不会都落到兜底文案）", async () => {
  const { buildGoalPrompt } = await import("@lib/delegate-to-agent");
  const expectations: Array<[Parameters<typeof buildGoalPrompt>[0], string[]]> = [
    ["whisper", ["engines/whispercpp/current", "whisper-cli"]],
    ["audiocpp", ["engines/audiocpp/v0.7.3", "audiocpp_cli"]],
    ["ppocr", ["engines/paddleocr", "paddleocr"]],
    ["llamacpp", ["engines/llamacpp/current", "llama-server"]],
    ["jev", ["engines/jev", "transformers"]],
    ["mflux", ["mflux", "HF_ENDPOINT"]],
    ["homebrew", ["Homebrew", "tesseract"]],
    ["comfyui", ["ComfyUI", "8188"]],
  ];
  for (const [target, needles] of expectations) {
    const prompt = buildGoalPrompt(target, { error: "x" });
    for (const needle of needles) {
      expect(prompt).toContain(needle);
    }
    expect(prompt).toContain("验收标准");
  }
});
