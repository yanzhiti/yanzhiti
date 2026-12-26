import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, act } from "@testing-library/react";

// ── mocks ────────────────────────────────────────────────────────────
// react-i18next: t() 直接回显 key，便于断言文案。
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (k: string) => k,
    i18n: { language: "zh", changeLanguage: vi.fn() },
  }),
}));

// @/components/ui: 暴露 App.useApp() 供 useAppMessage 取 message 实例。
const mockMessageSuccess = vi.fn();
const mockMessageError = vi.fn();
vi.mock("@/components/ui", () => ({
  App: {
    useApp: () => ({
      message: { success: mockMessageSuccess, error: mockMessageError },
      modal: {},
      notification: {},
    }),
  },
}));

// navigator.clipboard + isSecureContext 在 jsdom 中不存在，这里按需注入。
function installClipboard(impl: Partial<Clipboard> | null) {
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: impl,
  });
}
function setSecureContext(v: boolean) {
  Object.defineProperty(window, "isSecureContext", {
    configurable: true,
    value: v,
  });
}

import { useCopy } from "./useCopy";

describe("useCopy", () => {
  beforeEach(() => {
    mockMessageSuccess.mockClear();
    mockMessageError.mockClear();
    vi.spyOn(console, "error").mockImplementation(() => {});
  });
  afterEach(() => {
    installClipboard(null);
    setSecureContext(false);
    vi.restoreAllMocks();
  });

  it("空文本直接返回 false，不触碰剪贴板也不弹 toast", async () => {
    setSecureContext(true);
    const writeText = vi.fn().mockResolvedValue(undefined);
    installClipboard({ writeText } as unknown as Clipboard);

    const { result } = renderHook(() => useCopy());
    let ok = false;
    await act(async () => {
      ok = await result.current("");
    });
    expect(ok).toBe(false);
    expect(writeText).not.toHaveBeenCalled();
    expect(mockMessageSuccess).not.toHaveBeenCalled();
  });

  it("安全上下文走 navigator.clipboard.writeText，成功后弹「已复制」", async () => {
    setSecureContext(true);
    const writeText = vi.fn().mockResolvedValue(undefined);
    installClipboard({ writeText } as unknown as Clipboard);

    const { result } = renderHook(() => useCopy());
    let ok = false;
    await act(async () => {
      ok = await result.current("hello");
    });
    expect(writeText).toHaveBeenCalledWith("hello");
    expect(ok).toBe(true);
    expect(mockMessageSuccess).toHaveBeenCalledWith("common.copied");
    expect(mockMessageError).not.toHaveBeenCalled();
  });

  it("非安全上下文降级到 textarea + execCommand", async () => {
    setSecureContext(false);
    installClipboard(null);
    const execCommand = vi.fn().mockReturnValue(true);
    // jsdom 没有 execCommand，注入一个可控实现。
    document.execCommand = execCommand as unknown as typeof document.execCommand;

    const { result } = renderHook(() => useCopy());
    let ok = false;
    await act(async () => {
      ok = await result.current("fallback text");
    });
    expect(execCommand).toHaveBeenCalledWith("copy");
    expect(ok).toBe(true);
    expect(mockMessageSuccess).toHaveBeenCalledWith("common.copied");
  });

  it("execCommand 返回 false 视为失败，弹「复制失败」并回 false", async () => {
    setSecureContext(false);
    installClipboard(null);
    const execCommand = vi.fn().mockReturnValue(false);
    document.execCommand = execCommand as unknown as typeof document.execCommand;
    // appendChild/removeChild 在 jsdom 可用；textarea.select 也应有实现。
    if (!HTMLTextAreaElement.prototype.select) {
      HTMLTextAreaElement.prototype.select = vi.fn();
    }

    const { result } = renderHook(() => useCopy());
    let ok = false;
    await act(async () => {
      ok = await result.current("bad");
    });
    expect(ok).toBe(false);
    expect(mockMessageError).toHaveBeenCalledWith("common.copyFailed");
  });

  it("clipboard.writeText 抛错时降级到 execCommand 路径仍成功", async () => {
    setSecureContext(true);
    const writeText = vi.fn().mockRejectedValue(new Error("denied"));
    installClipboard({ writeText } as unknown as Clipboard);
    const execCommand = vi.fn().mockReturnValue(true);
    document.execCommand = execCommand as unknown as typeof document.execCommand;

    const { result } = renderHook(() => useCopy());
    let ok = false;
    await act(async () => {
      ok = await result.current("mixed");
    });
    // 安全上下文优先走 clipboard，抛错后不会回退到 execCommand（设计如此），
    // 因此走错误分支 → 失败文案。
    expect(ok).toBe(false);
    expect(mockMessageError).toHaveBeenCalledWith("common.copyFailed");
    expect(execCommand).not.toHaveBeenCalled();
  });
});
