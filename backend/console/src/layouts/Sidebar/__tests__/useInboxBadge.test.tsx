/**
 * 行为规范：useInboxBadge hook
 *
 * 职责：每 6s 轮询 inbox 未读事件 + push 待审批，汇总为 hasInboxUnread。
 * 失败时保持上一次状态（静默退化保护）。
 * 同时根据 collapsed 派生 inboxLabel（展开态 Badge）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, waitFor, act } from "@testing-library/react";
import { useInboxBadge } from "../useInboxBadge";
import type { TFunction } from "i18next";

const { mockGetInboxEvents, mockGetPushMessages } = vi.hoisted(() => ({
  mockGetInboxEvents: vi.fn(),
  mockGetPushMessages: vi.fn(),
}));

vi.mock("@/api/modules/console", () => ({
  consoleApi: {
    getInboxEvents: mockGetInboxEvents,
    getPushMessages: mockGetPushMessages,
  },
}));

const t = ((key: string, fallback?: string) => fallback ?? key) as unknown as TFunction;

describe("useInboxBadge", () => {
  beforeEach(() => {
    mockGetInboxEvents.mockReset();
    mockGetPushMessages.mockReset();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("初始 hasInboxUnread 为 false", () => {
    mockGetInboxEvents.mockResolvedValue({ events: [] });
    mockGetPushMessages.mockResolvedValue({ pending_approvals: [] });
    const { result } = renderHook(() =>
      useInboxBadge({ collapsed: false, t }),
    );
    expect(result.current.hasInboxUnread).toBe(false);
  });

  it("inbox 有未读事件时 hasInboxUnread 变为 true", async () => {
    mockGetInboxEvents.mockResolvedValue({ events: [{ id: "e1" }] });
    mockGetPushMessages.mockResolvedValue({ pending_approvals: [] });
    const { result } = renderHook(() =>
      useInboxBadge({ collapsed: false, t }),
    );
    await waitFor(() => {
      expect(result.current.hasInboxUnread).toBe(true);
    });
  });

  it("push 有待审批时 hasInboxUnread 变为 true", async () => {
    mockGetInboxEvents.mockResolvedValue({ events: [] });
    mockGetPushMessages.mockResolvedValue({
      pending_approvals: [{ id: "p1" }],
    });
    const { result } = renderHook(() =>
      useInboxBadge({ collapsed: false, t }),
    );
    await waitFor(() => {
      expect(result.current.hasInboxUnread).toBe(true);
    });
  });

  it("inbox 和 push 均为空时 hasInboxUnread 保持 false", async () => {
    mockGetInboxEvents.mockResolvedValue({ events: [] });
    mockGetPushMessages.mockResolvedValue({ pending_approvals: [] });
    const { result } = renderHook(() =>
      useInboxBadge({ collapsed: false, t }),
    );
    await waitFor(() => {
      expect(result.current.hasInboxUnread).toBe(false);
    });
  });

  it("API 失败时保持原状态（不抛错、不翻转）", async () => {
    vi.useFakeTimers();
    // 先让状态变 true
    mockGetInboxEvents.mockResolvedValueOnce({ events: [{ id: "e1" }] });
    mockGetPushMessages.mockResolvedValueOnce({ pending_approvals: [] });
    const { result } = renderHook(() =>
      useInboxBadge({ collapsed: false, t }),
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(result.current.hasInboxUnread).toBe(true);
    // 下一次轮询失败
    mockGetInboxEvents.mockRejectedValue(new Error("network"));
    mockGetPushMessages.mockRejectedValue(new Error("network"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    // 仍保持 true
    expect(result.current.hasInboxUnread).toBe(true);
  });

  it("每 6000ms 轮询一次", async () => {
    vi.useFakeTimers();
    mockGetInboxEvents.mockResolvedValue({ events: [] });
    mockGetPushMessages.mockResolvedValue({ pending_approvals: [] });
    renderHook(() => useInboxBadge({ collapsed: false, t }));
    // 初始挂载立即调用一次
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(mockGetInboxEvents).toHaveBeenCalledTimes(1);
    // 推进 5999ms — 不应触发第二次
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5999);
    });
    expect(mockGetInboxEvents).toHaveBeenCalledTimes(1);
    // 再推进 1ms 到 6000ms — 触发轮询
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(mockGetInboxEvents.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("collapsed=true 时 inboxLabel 为 null", () => {
    mockGetInboxEvents.mockResolvedValue({ events: [] });
    mockGetPushMessages.mockResolvedValue({ pending_approvals: [] });
    const { result } = renderHook(() =>
      useInboxBadge({ collapsed: true, t }),
    );
    expect(result.current.inboxLabel).toBeNull();
  });

  it("collapsed=false 时 inboxLabel 非 null", () => {
    mockGetInboxEvents.mockResolvedValue({ events: [] });
    mockGetPushMessages.mockResolvedValue({ pending_approvals: [] });
    const { result } = renderHook(() =>
      useInboxBadge({ collapsed: false, t }),
    );
    expect(result.current.inboxLabel).not.toBeNull();
  });

  it("卸载时清理定时器", async () => {
    vi.useFakeTimers();
    mockGetInboxEvents.mockResolvedValue({ events: [] });
    mockGetPushMessages.mockResolvedValue({ pending_approvals: [] });
    const { unmount } = renderHook(() =>
      useInboxBadge({ collapsed: false, t }),
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    unmount();
    // 卸载后推进时间不应再调用 api
    const callsBefore = mockGetInboxEvents.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(12000);
    });
    expect(mockGetInboxEvents.mock.calls.length).toBe(callsBefore);
  });
});
