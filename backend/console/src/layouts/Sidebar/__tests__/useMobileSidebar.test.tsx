/**
 * 行为规范：useMobileSidebar hook
 *
 * 职责：监听 (max-width: 768px) 媒体查询，移动端自动 collapsed=true。
 * 暴露 { isMobile, collapsed, setCollapsed } 供主组件编排。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, act } from "@testing-library/react";
import { useMobileSidebar } from "../useMobileSidebar";

function makeMql(matches: boolean): MediaQueryList {
  const listeners = new Set<(e: MediaQueryListEvent) => void>();
  return {
    matches,
    media: "(max-width: 768px)",
    onchange: null,
    addEventListener: vi.fn(
      (
        _type: string,
        cb: (e: MediaQueryListEvent) => void,
      ) => {
        listeners.add(cb);
      },
    ),
    removeEventListener: vi.fn(
      (_type: string, cb: (e: MediaQueryListEvent) => void) => {
        listeners.delete(cb);
      },
    ),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(),
  } as unknown as MediaQueryList;
}

describe("useMobileSidebar", () => {
  let originalMatchMedia: typeof window.matchMedia;

  beforeEach(() => {
    originalMatchMedia = window.matchMedia;
  });
  afterEach(() => {
    window.matchMedia = originalMatchMedia;
    vi.restoreAllMocks();
  });

  it("桌面端 isMobile=false、collapsed=false", () => {
    window.matchMedia = vi.fn().mockReturnValue(makeMql(false)) as never;
    const { result } = renderHook(() => useMobileSidebar());
    expect(result.current.isMobile).toBe(false);
    expect(result.current.collapsed).toBe(false);
  });

  it("移动端 isMobile=true、collapsed=true", () => {
    window.matchMedia = vi.fn().mockReturnValue(makeMql(true)) as never;
    const { result } = renderHook(() => useMobileSidebar());
    expect(result.current.isMobile).toBe(true);
    expect(result.current.collapsed).toBe(true);
  });

  it("媒体查询 change 事件触发状态更新", () => {
    const mql = makeMql(false);
    window.matchMedia = vi.fn().mockReturnValue(mql) as never;
    const { result } = renderHook(() => useMobileSidebar());
    expect(result.current.isMobile).toBe(false);

    // 模拟切到移动端
    act(() => {
      Object.defineProperty(mql, "matches", { value: true, writable: true });
      const handler = (mql.addEventListener as ReturnType<typeof vi.fn>).mock
        .calls[0][1] as (e: MediaQueryListEvent) => void;
      handler({ matches: true } as MediaQueryListEvent);
    });
    expect(result.current.isMobile).toBe(true);
    expect(result.current.collapsed).toBe(true);
  });

  it("setCollapsed 可手动切换折叠状态", () => {
    window.matchMedia = vi.fn().mockReturnValue(makeMql(false)) as never;
    const { result } = renderHook(() => useMobileSidebar());
    expect(result.current.collapsed).toBe(false);
    act(() => {
      result.current.setCollapsed(true);
    });
    expect(result.current.collapsed).toBe(true);
    act(() => {
      result.current.setCollapsed(false);
    });
    expect(result.current.collapsed).toBe(false);
  });

  it("卸载时移除事件监听", () => {
    const mql = makeMql(false);
    window.matchMedia = vi.fn().mockReturnValue(mql) as never;
    const { unmount } = renderHook(() => useMobileSidebar());
    unmount();
    expect(mql.removeEventListener).toHaveBeenCalled();
  });
});
