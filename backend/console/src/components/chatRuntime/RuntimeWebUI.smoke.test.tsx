// 组件级冒烟测试：验证 RuntimeWebUI 能真正挂载并联通「搜索 / 导出」交互链路。
//
// 动机：本项目纯函数单测无法发现组件作用域内的 ReferenceError（例如曾经出现
// useMemo / Fragment / t 未导入却被使用——纯函数测试全绿、组件一渲染即崩）。
// 本文件用真实渲染把这类问题挡在门外。
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

// react-i18next：t() 回显 key，便于用 key 断言文案。
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k, i18n: { language: "zh" } }),
}));
// 输入框、朗读、Rsi 接口与保活 worker 与本次断言无关，做轻量替身。
vi.mock("./ChatInput", () => ({
  ChatInput: () => <div data-testid="chat-input" />,
}));
vi.mock("./SpeakButton", () => ({ SpeakButton: () => null }));
vi.mock("@/api/modules/rsi", () => ({ rsiApi: {} }));
vi.mock("./sseKeepAlive.worker?worker", () => ({
  default: class {
    postMessage() {}
    terminate() {}
    addEventListener() {}
    removeEventListener() {}
  },
}));

import { AgentScopeRuntimeWebUI } from "./RuntimeWebUI";
import type { IAgentScopeRuntimeWebUIMessage } from "./types";

const messages: IAgentScopeRuntimeWebUIMessage[] = [
  { id: "u1", role: "user", cards: [{ code: "UserCard", data: { input: "你好" } }] },
  {
    id: "a1",
    role: "assistant",
    cards: [
      {
        code: "ResponseCard",
        data: { output: "你好，有什么可以帮你？", thought: "用户在打招呼" },
      },
    ],
  },
];

function makeOptions() {
  const api = {
    getSession: vi.fn(async () => ({ id: "s1", sessionId: "s1", messages })),
    getSessionList: vi.fn(async () => []),
    updateSession: vi.fn(async () => []),
    createSession: vi.fn(async () => []),
    removeSession: vi.fn(async () => []),
  };
  return {
    session: { api, multiple: true },
    api: { fetch: vi.fn(async () => new Response("")) },
    sender: { placeholder: "say something" },
  } as any;
}

describe("AgentScopeRuntimeWebUI 冒烟", () => {
  beforeEach(() => {
    // jsdom 未实现滚动相关 API，组件在搜索定位/贴底滚动时会调用。
    Element.prototype.scrollIntoView = vi.fn();
    Element.prototype.scrollTo = vi.fn() as any;
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("挂载并渲染会话消息（不出 ReferenceError）", async () => {
    render(<AgentScopeRuntimeWebUI sessionId="s1" options={makeOptions()} />);
    await waitFor(() =>
      expect(screen.getByText("你好，有什么可以帮你？")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("chat-input")).toBeInTheDocument();
  });

  it("导出按钮把会话序列化成 Markdown 并触发下载", async () => {
    const createObjectURL = vi.fn((_blob: Blob) => "blob:mock");
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      value: createObjectURL,
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      value: vi.fn(),
    });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});

    render(<AgentScopeRuntimeWebUI sessionId="s1" options={makeOptions()} />);
    const btn = await screen.findByLabelText("chat.exportMarkdown");
    fireEvent.click(btn);

    await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
    const blob = createObjectURL.mock.calls[0][0];
    const text = await blob.text();
    expect(text).toContain("# chat.exportDocTitle");
    expect(text).toContain("## 👤 chat.search.userMessage");
    expect(text).toContain("## 🤖 chat.search.assistantMessage");
    expect(text).toContain("你好，有什么可以帮你？");
    expect(text).toContain("chat.exportThinking");
    // 下载后短暂回显「已导出」
    expect(await screen.findByText("chat.exportDone")).toBeInTheDocument();
  });

  it("Ctrl+F 唤起搜索，输入后命中计数与结果面板可用", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    render(<AgentScopeRuntimeWebUI sessionId="s1" options={makeOptions()} />);
    await waitFor(() =>
      expect(screen.getByText("你好，有什么可以帮你？")).toBeInTheDocument(),
    );

    fireEvent.keyDown(window, { key: "f", ctrlKey: true });
    const input = await screen.findByPlaceholderText("chat.searchPlaceholder");
    fireEvent.change(input, { target: { value: "你好" } });

    // 两条消息都命中 → 计数 1 / 2，结果面板出现
    await waitFor(() => expect(screen.getByText("1 / 2")).toBeInTheDocument());
    expect(screen.getByText("chat.searchResultsHeader")).toBeInTheDocument();
  });
});
