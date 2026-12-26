/**
 * OPT-A1: useChatFetch 模型校验缓存 — 可见测试（驱动实现）
 *
 * 规范来源：INSIGHT_100_ROUNDS_SPEC.md §4.1 OPT-A1
 *
 * 行为契约：
 * 1. TTL(30s)内重复调用 customFetch，命中缓存，不触发 providerApi.getActiveModels
 * 2. TTL 过期后重新触发 getActiveModels
 * 3. 切换 Agent 后缓存按 agentId 隔离，重新触发 getActiveModels
 * 4. getActiveModels 抛错时回退到 showModelPrompt 并失效缓存
 *
 * 红灯阶段：activeModelsCache 模块尚未集成进 useChatFetch，
 *           缓存命中测试会因为 getActiveModels 被调用2次而失败。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, act } from "@testing-library/react";
import type { MutableRefObject } from "react";

// ---------------------------------------------------------------------------
// Hoisted mocks — 必须在 vi.mock 之前定义
// ---------------------------------------------------------------------------
const {
  mockGetActiveModels,
  mockFetch,
  mockThrottle,
  mockBuildModelError,
} = vi.hoisted(() => ({
  mockGetActiveModels: vi.fn(),
  mockFetch: vi.fn(),
  mockThrottle: vi.fn((r: Response) => r),
  mockBuildModelError: vi.fn(
    () => new Response(null, { status: 503, statusText: "NO_MODEL" }),
  ),
}));

vi.mock("@/api/modules/provider", () => ({
  providerApi: { getActiveModels: mockGetActiveModels },
}));

vi.mock("@/api/authHeaders", () => ({
  buildAuthHeaders: () => ({ Authorization: "Bearer test" }),
}));

vi.mock("@/api/config", () => ({
  getApiUrl: (p: string) => `/api${p}`,
}));

vi.mock("../utils", () => ({
  buildModelError: mockBuildModelError,
  normalizeContentUrls: (c: unknown) => c,
  extractUserMessageText: (m: { content?: string }) => m.content ?? "",
  throttleResponseBody: mockThrottle,
}));

vi.mock("../sessionApi", () => ({
  default: {
    getRealIdForSession: () => undefined,
    setLastUserMessage: vi.fn(),
  },
}));

vi.mock("./autoMode", () => ({
  isAutoModeEnabled: () => false,
  setAutoModeEnabled: vi.fn(),
  AUTO_MODE_STORAGE_KEY: "auto_mode_enabled",
  AUTO_MODE_CHANGED_EVENT: "auto-mode-changed",
}));

// 真实导入：被测 hook + 缓存模块（缓存逻辑需要真实运行）
import { useChatFetch } from "./useChatFetch";
import {
  invalidateActiveModelsCache,
  ACTIVE_MODELS_CACHE_TTL_MS,
} from "./activeModelsCache";

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const VALID_MODELS = {
  active_llm: { provider_id: "openai", model: "gpt-4" },
};

const NO_MODELS = { active_llm: { provider_id: "", model: "" } };

function makeSseResponse(): Response {
  return new Response("data: {\"object\":\"response\",\"status\":\"completed\"}\n\n", {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

function makeInput(text: string) {
  return [{ role: "user", content: text }];
}

function makeParams(agentId: string) {
  return {
    selectedAgent: agentId,
    chatIdRef: { current: undefined } as MutableRefObject<string | undefined>,
    isChatActiveRef: { current: true } as MutableRefObject<boolean>,
    removeAllMessages: vi.fn(),
  };
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("OPT-A1: useChatFetch 模型校验缓存", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(0));

    mockGetActiveModels.mockReset();
    mockFetch.mockReset();
    mockThrottle.mockReset();
    mockThrottle.mockImplementation((r: Response) => r);
    mockBuildModelError.mockReset();
    mockBuildModelError.mockImplementation(
      () => new Response(null, { status: 503, statusText: "NO_MODEL" }),
    );

    mockGetActiveModels.mockResolvedValue(VALID_MODELS);
    mockFetch.mockResolvedValue(makeSseResponse());
    vi.stubGlobal("fetch", mockFetch);

    invalidateActiveModelsCache();

    (window as unknown as Record<string, unknown>).currentSessionId = "sess-1";
    (window as unknown as Record<string, unknown>).currentUserId = "u1";
    (window as unknown as Record<string, unknown>).currentChannel = "console";
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    delete (window as unknown as Record<string, unknown>).currentSessionId;
    delete (window as unknown as Record<string, unknown>).currentUserId;
    delete (window as unknown as Record<string, unknown>).currentChannel;
  });

  it("MFT-001: TTL 内第二次调用命中缓存，getActiveModels 仅被调用1次", async () => {
    const { result } = renderHook(() => useChatFetch(makeParams("agent-a")));

    await act(async () => {
      await result.current.customFetch({ input: makeInput("hello") });
    });
    expect(mockGetActiveModels).toHaveBeenCalledTimes(1);

    // 推进 10s（TTL=30s 内）
    vi.setSystemTime(new Date(10_000));
    await act(async () => {
      await result.current.customFetch({ input: makeInput("world") });
    });

    // 缓存命中 → 不应再次调用 getActiveModels
    expect(mockGetActiveModels).toHaveBeenCalledTimes(1);
    expect(mockFetch).toHaveBeenCalledTimes(2);
  });

  it("MFT-002: TTL 过期后重新触发 getActiveModels", async () => {
    const { result } = renderHook(() => useChatFetch(makeParams("agent-b")));

    await act(async () => {
      await result.current.customFetch({ input: makeInput("first") });
    });
    expect(mockGetActiveModels).toHaveBeenCalledTimes(1);

    // 推进到 TTL + 1ms（过期）
    vi.setSystemTime(new Date(ACTIVE_MODELS_CACHE_TTL_MS + 1));
    await act(async () => {
      await result.current.customFetch({ input: makeInput("second") });
    });

    // 缓存过期 → 应再次调用
    expect(mockGetActiveModels).toHaveBeenCalledTimes(2);
  });

  it("MFT-003: 切换 Agent 后缓存按 agentId 隔离，重新触发 getActiveModels", async () => {
    let { result, rerender } = renderHook(
      ({ agentId }) => useChatFetch(makeParams(agentId)),
      { initialProps: { agentId: "agent-x" } },
    );

    await act(async () => {
      await result.current.customFetch({ input: makeInput("a") });
    });
    expect(mockGetActiveModels).toHaveBeenCalledTimes(1);

    // 切换 Agent（未推进时间，仍在 TTL 内）
    rerender({ agentId: "agent-y" });
    await act(async () => {
      await result.current.customFetch({ input: makeInput("b") });
    });

    // 不同 agentId → 缓存未命中
    expect(mockGetActiveModels).toHaveBeenCalledTimes(2);
  });

  it("MFT-004: getActiveModels 抛错时回退到 showModelPrompt 并失效缓存", async () => {
    mockGetActiveModels.mockRejectedValueOnce(new Error("network down"));

    const { result } = renderHook(() => useChatFetch(makeParams("agent-err")));

    await act(async () => {
      await result.current.customFetch({ input: makeInput("oops") });
    });

    // 错误时显示模型提示
    expect(result.current.showModelPrompt).toBe(true);
    expect(mockBuildModelError).toHaveBeenCalled();

    // 缓存应被失效：再次调用时 getActiveModels 应重新被调用
    // （即使不推进时间）
    mockGetActiveModels.mockResolvedValueOnce(VALID_MODELS);
    await act(async () => {
      await result.current.customFetch({ input: makeInput("retry") });
    });
    expect(mockGetActiveModels).toHaveBeenCalledTimes(2);
  });

  it("MFT-005: active_llm 缺失时返回 buildModelError 且不写入缓存", async () => {
    mockGetActiveModels.mockResolvedValueOnce(NO_MODELS);

    const { result } = renderHook(() => useChatFetch(makeParams("agent-no-llm")));

    await act(async () => {
      await result.current.customFetch({ input: makeInput("hi") });
    });

    expect(result.current.showModelPrompt).toBe(true);
    expect(mockBuildModelError).toHaveBeenCalled();

    // 未写入缓存：再次调用应重新请求
    mockGetActiveModels.mockResolvedValueOnce(VALID_MODELS);
    await act(async () => {
      await result.current.customFetch({ input: makeInput("again") });
    });
    expect(mockGetActiveModels).toHaveBeenCalledTimes(2);
  });
});
