/**
 * 行为规范：useAuthStatus hook
 *
 * 职责：挂载时调用 authApi.getStatus()，将 enabled 写入 authEnabled。
 * 失败时保持 false（不抛错）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { useAuthStatus } from "../useAuthStatus";

const { mockGetStatus } = vi.hoisted(() => ({
  mockGetStatus: vi.fn(),
}));

vi.mock("@/api/modules/auth", () => ({
  authApi: {
    getStatus: mockGetStatus,
  },
}));

describe("useAuthStatus", () => {
  beforeEach(() => {
    mockGetStatus.mockReset();
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("初始 authEnabled 为 false", () => {
    mockGetStatus.mockReturnValue(new Promise(() => {})); // never resolves
    const { result } = renderHook(() => useAuthStatus());
    expect(result.current.authEnabled).toBe(false);
  });

  it("getStatus 返回 enabled=true 时 authEnabled 变为 true", async () => {
    mockGetStatus.mockResolvedValue({ enabled: true, has_users: true });
    const { result } = renderHook(() => useAuthStatus());
    await waitFor(() => {
      expect(result.current.authEnabled).toBe(true);
    });
  });

  it("getStatus 返回 enabled=false 时 authEnabled 保持 false", async () => {
    mockGetStatus.mockResolvedValue({ enabled: false, has_users: false });
    const { result } = renderHook(() => useAuthStatus());
    await waitFor(() => {
      expect(result.current.authEnabled).toBe(false);
    });
  });

  it("getStatus 失败时 authEnabled 保持 false（不抛错）", async () => {
    mockGetStatus.mockRejectedValue(new Error("network"));
    const { result } = renderHook(() => useAuthStatus());
    // 等待微任务队列清空
    await new Promise((r) => setTimeout(r, 0));
    expect(result.current.authEnabled).toBe(false);
  });
});
