/**
 * useChatInputDraft 行为测试
 *
 * 需求规范 (Trae-like behavior):
 * - 聊天输入框内容在刷新页面 / 重启前后端后必须保留 (localStorage 持久化)
 * - 仅当用户实际发送消息后才从输入框清除
 * - 每个 agent 拥有独立的草稿
 *
 * TDD 流程:先写测试,运行以验证现有实现;若失败则修复实现。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook } from "@testing-library/react";
import { act } from "react";
import {
  useChatInputDraft,
  getDraftStorageKey,
  markDraftSuppressed,
  isDraftSuppressed,
  resetDraftSuppressed,
} from "./useChatInputDraft";

// ---------------------------------------------------------------------------
// Real DOM textarea inside a .sender container
// ---------------------------------------------------------------------------

let senderEl: HTMLDivElement;
let textareaEl: HTMLTextAreaElement;
const unmountFns: Array<() => void> = [];

function mountSender() {
  senderEl = document.createElement("div");
  senderEl.className = "yanzhiti-sender";
  textareaEl = document.createElement("textarea");
  senderEl.appendChild(textareaEl);
  document.body.appendChild(senderEl);
}

function unmountSender() {
  senderEl?.remove();
}

function fireInput(textarea: HTMLTextAreaElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLTextAreaElement.prototype,
    "value",
  )?.set;
  setter?.call(textarea, value);
  textarea.dispatchEvent(new Event("input", { bubbles: true }));
}

/** Render the hook with given args; auto-tracks unmount for afterEach cleanup. */
function renderDraftHook(
  ...args: Parameters<typeof useChatInputDraft>
) {
  const result = renderHook(
    (p: Parameters<typeof useChatInputDraft>) => useChatInputDraft(...p),
    { initialProps: args },
  );
  unmountFns.push(result.unmount);
  return result;
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("useChatInputDraft", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    localStorage.clear();
    resetDraftSuppressed();
    unmountFns.length = 0;
    mountSender();
  });

  afterEach(() => {
    // Unmount all hooks rendered during this test (wrapped in act so React
    // actually runs the cleanup function and removes the document-level
    // input listener — otherwise stale listeners leak into the next test).
    while (unmountFns.length) {
      const fn = unmountFns.pop()!;
      try {
        act(() => fn());
      } catch {
        /* already unmounted */
      }
    }
    vi.useRealTimers();
    vi.clearAllMocks();
    resetDraftSuppressed();
    unmountSender();
  });

  // ── 持久化:刷新页面后恢复 ───────────────────────────────────────────────

  it("刷新页面后,从 localStorage 恢复未发送的输入内容", async () => {
    const stored = {
      value: "正在输入尚未发送的文字",
      selectionStart: 5,
      selectionEnd: 5,
    };
    localStorage.setItem(
      getDraftStorageKey("agent-A"),
      JSON.stringify(stored),
    );

    renderDraftHook(() => true, "agent-A");

    // Advance past the 100ms interval tick AND the subsequent requestAnimationFrame
    await act(async () => {
      await vi.advanceTimersByTimeAsync(200);
    });

    expect(textareaEl.value).toBe(stored.value);
    expect(textareaEl.selectionStart).toBe(5);
    expect(textareaEl.selectionEnd).toBe(5);
  });

  it("重启前端后(vite 重启),localStorage 仍在,草稿依然恢复", async () => {
    localStorage.setItem(
      getDraftStorageKey("agent-A"),
      JSON.stringify({ value: "草稿留存", selectionStart: 4, selectionEnd: 4 }),
    );

    renderDraftHook(() => true, "agent-A");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(textareaEl.value).toBe("草稿留存");

    // unmount 模拟 vite 关闭,renderDraftHook 模拟重启后页面加载
    const firstUnmount = unmountFns.pop();
    act(() => firstUnmount?.());
    unmountSender();
    mountSender();
    renderDraftHook(() => true, "agent-A");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(200);
    });
    expect(textareaEl.value).toBe("草稿留存");
  });

  it("重启后端不影响前端 localStorage,草稿依然保留", async () => {
    localStorage.setItem(
      getDraftStorageKey("agent-A"),
      JSON.stringify({
        value: "后端重启前的草稿",
        selectionStart: 9,
        selectionEnd: 9,
      }),
    );

    renderDraftHook(() => true, "agent-A");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(textareaEl.value).toBe("后端重启前的草稿");
  });

  // ── 持久化:输入触发保存 ───────────────────────────────────────────────

  it("用户输入 300ms 后,将草稿写入 localStorage", async () => {
    renderDraftHook(() => true, "agent-B");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });

    fireInput(textareaEl, "新输入的内容");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(299);
    });
    expect(localStorage.getItem(getDraftStorageKey("agent-B"))).toBeNull();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    const raw = localStorage.getItem(getDraftStorageKey("agent-B"));
    expect(raw).not.toBeNull();
    expect(JSON.parse(raw!).value).toBe("新输入的内容");
  });

  it("输入框清空时,从 localStorage 删除草稿条目", async () => {
    localStorage.setItem(
      getDraftStorageKey("agent-B"),
      JSON.stringify({ value: "old", selectionStart: 0, selectionEnd: 0 }),
    );
    renderDraftHook(() => true, "agent-B");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });

    fireInput(textareaEl, "");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(localStorage.getItem(getDraftStorageKey("agent-B"))).toBeNull();
  });

  // ── 持久化:unmount 时执行最终保存 ───────────────────────────────────

  it("组件卸载时,把当前 textarea 内容最终写入 localStorage", async () => {
    const { unmount } = renderDraftHook(() => true, "agent-C");
    // 从 unmountFns 中移除,本测试自行管理
    unmountFns.length = 0;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });

    fireInput(textareaEl, "卸载前的内容");

    act(() => {
      unmount();
    });

    const raw = localStorage.getItem(getDraftStorageKey("agent-C"));
    expect(raw).not.toBeNull();
    expect(JSON.parse(raw!).value).toBe("卸载前的内容");
  });

  // ── 发送后才清除 ───────────────────────────────────────────────────

  it("发送消息(handleBeforeSubmit)后,localStorage 草稿被清除", async () => {
    localStorage.setItem(
      getDraftStorageKey("agent-D"),
      JSON.stringify({
        value: "即将发送",
        selectionStart: 4,
        selectionEnd: 4,
      }),
    );

    const { unmount } = renderDraftHook(() => true, "agent-D");
    unmountFns.length = 0;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(textareaEl.value).toBe("即将发送");

    // 模拟 useChatOptions.handleBeforeSubmit 的行为
    localStorage.removeItem(getDraftStorageKey("agent-D"));
    markDraftSuppressed();

    act(() => {
      unmount();
    });

    expect(localStorage.getItem(getDraftStorageKey("agent-D"))).toBeNull();
    expect(isDraftSuppressed()).toBe(false); // unmount 后 reset
  });

  it("发送后即便 textarea 仍有残留内容,也不会把草稿写回 localStorage", async () => {
    const { unmount } = renderDraftHook(() => true, "agent-E");
    unmountFns.length = 0;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });

    fireInput(textareaEl, "发送瞬间残留");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(localStorage.getItem(getDraftStorageKey("agent-E"))).not.toBeNull();

    markDraftSuppressed();

    // 模拟发送:清除 localStorage,然后 unmount(suppressed 阻止再次写入)
    localStorage.removeItem(getDraftStorageKey("agent-E"));
    act(() => {
      unmount();
    });

    expect(localStorage.getItem(getDraftStorageKey("agent-E"))).toBeNull();
  });

  it("发送后再次输入,会重新建立新的草稿", async () => {
    localStorage.setItem(
      getDraftStorageKey("agent-I"),
      JSON.stringify({ value: "已发送", selectionStart: 3, selectionEnd: 3 }),
    );
    const first = renderDraftHook(() => true, "agent-I");
    unmountFns.length = 0;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(textareaEl.value).toBe("已发送");

    // 模拟发送
    localStorage.removeItem(getDraftStorageKey("agent-I"));
    markDraftSuppressed();
    act(() => first.unmount());

    // 模拟发送完成后的重新挂载:重置 suppressed,新 textarea,新 hook
    resetDraftSuppressed();
    unmountSender();
    mountSender();
    renderDraftHook(() => true, "agent-I");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    // 此时 textarea 应为空(localStorage 没有草稿)
    expect(textareaEl.value).toBe("");

    // 用户输入新内容 → 新草稿建立
    fireInput(textareaEl, "新的一轮输入");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    const raw = localStorage.getItem(getDraftStorageKey("agent-I"));
    expect(raw).not.toBeNull();
    expect(JSON.parse(raw!).value).toBe("新的一轮输入");
  });

  // ── 多 agent 隔离 ─────────────────────────────────────────────────

  it("不同 agentId 使用不同的 localStorage key", async () => {
    // 第一个 agent 输入并保存
    renderDraftHook(() => true, "agent-X");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });

    fireInput(textareaEl, "X 的草稿");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });

    expect(localStorage.getItem(getDraftStorageKey("agent-X"))).toContain(
      "X 的草稿",
    );

    // 切换到另一个 agent(先卸载前一个,模拟离开 ChatPage)
    const prevUnmount = unmountFns.pop();
    act(() => prevUnmount?.());
    unmountSender();
    mountSender();
    renderDraftHook(() => true, "agent-Y");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });

    // Y 没有 draft,textarea 应为空
    expect(textareaEl.value).toBe("");
    expect(localStorage.getItem(getDraftStorageKey("agent-Y"))).toBeNull();
    // X 的草稿仍然保留
    expect(localStorage.getItem(getDraftStorageKey("agent-X"))).toContain(
      "X 的草稿",
    );
  });

  // ── 边界 ─────────────────────────────────────────────────────────

  it("isChatActive 返回 false 时不挂载监听", async () => {
    renderDraftHook(() => false, "agent-F");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
    });

    expect(textareaEl.value).toBe("");
    expect(localStorage.getItem(getDraftStorageKey("agent-F"))).toBeNull();
  });

  it("localStorage 中存在损坏 JSON 时,静默忽略", async () => {
    localStorage.setItem(getDraftStorageKey("agent-G"), "{not json");
    renderDraftHook(() => true, "agent-G");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(textareaEl.value).toBe("");
  });

  it("textarea 延迟出现时,在 2s 内持续轮询直到恢复成功", async () => {
    localStorage.setItem(
      getDraftStorageKey("agent-H"),
      JSON.stringify({ value: "延迟恢复", selectionStart: 4, selectionEnd: 4 }),
    );

    // 让 textarea 一开始不可见
    unmountSender();

    renderDraftHook(() => true, "agent-H");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });

    // 500ms 后 textarea 出现
    mountSender();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });

    expect(textareaEl.value).toBe("延迟恢复");
  });

  it("textarea 在 2s 内一直未出现,放弃恢复且不抛错", async () => {
    localStorage.setItem(
      getDraftStorageKey("agent-H2"),
      JSON.stringify({ value: "永不恢复", selectionStart: 5, selectionEnd: 5 }),
    );
    unmountSender();

    renderDraftHook(() => true, "agent-H2");

    // 2 秒(20 次 × 100ms)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    // 无 textarea 也无报错(此处仅验证不抛异常)
  });

  // ── 页面卸载:beforeunload 同步保存 ──────────────────────────────

  it("beforeunload 事件触发时,同步保存当前 textarea 内容到 localStorage", async () => {
    renderDraftHook(() => true, "agent-J");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });

    fireInput(textareaEl, "刷新前未保存的内容");

    // 不推进 300ms(模拟用户在防抖完成前刷新页面)
    // beforeunload 应同步保存,不依赖防抖定时器
    window.dispatchEvent(new Event("beforeunload"));

    const raw = localStorage.getItem(getDraftStorageKey("agent-J"));
    expect(raw).not.toBeNull();
    expect(JSON.parse(raw!).value).toBe("刷新前未保存的内容");
  });

  it("restore 时的 input 事件不触发防抖保存(避免覆盖)", async () => {
    // 预存草稿
    localStorage.setItem(
      getDraftStorageKey("agent-K"),
      JSON.stringify({
        value: "已保存的草稿",
        selectionStart: 6,
        selectionEnd: 6,
      }),
    );

    renderDraftHook(() => true, "agent-K");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });

    // restore 已完成,textarea 应有值
    expect(textareaEl.value).toBe("已保存的草稿");

    // 推进 300ms — 如果 restore 的 input 事件触发了防抖,
    // 且此时 textarea 被 React 重置为空,saveDraft 会删除草稿
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });

    // 草稿应仍然存在(restore 的 input 事件被抑制)
    const raw = localStorage.getItem(getDraftStorageKey("agent-K"));
    expect(raw).not.toBeNull();
    expect(JSON.parse(raw!).value).toBe("已保存的草稿");
  });
});
