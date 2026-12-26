/**
 * 行为规范：sessionUtils 纯函数单元测试
 *
 * 锁定 src/pages/Chat/sessionApi/sessionUtils.ts 中
 * 会话 id 类型判断、生成状态判断、realId 解析三个纯函数行为。
 */
import { describe, it, expect } from "vitest";

import {
  isLocalTimestamp,
  isGenerating,
  resolveRealId,
} from "../sessionUtils";
import type { ChatHistory } from "@/api";

// ---------------------------------------------------------------------------
// isLocalTimestamp
// ---------------------------------------------------------------------------
describe("isLocalTimestamp", () => {
  it("returns true for pure numeric strings", () => {
    expect(isLocalTimestamp("12345")).toBe(true);
    expect(isLocalTimestamp("0")).toBe(true);
    expect(isLocalTimestamp("9999999999999")).toBe(true);
  });

  it("returns false for strings containing letters", () => {
    expect(isLocalTimestamp("12a")).toBe(false);
    expect(isLocalTimestamp("abc")).toBe(false);
  });

  it("returns false for UUIDs", () => {
    expect(
      isLocalTimestamp("550e8400-e29b-41d4-a716-446655440000"),
    ).toBe(false);
  });

  it("returns false for empty string", () => {
    expect(isLocalTimestamp("")).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// isGenerating
// ---------------------------------------------------------------------------
describe("isGenerating", () => {
  it("returns true when status is 'running'", () => {
    expect(isGenerating({ status: "running", messages: [] } as ChatHistory)).toBe(
      true,
    );
  });

  it("returns false for non-running status", () => {
    expect(isGenerating({ status: "idle", messages: [] } as ChatHistory)).toBe(
      false,
    );
    expect(
      isGenerating({ status: "finished", messages: [] } as ChatHistory),
    ).toBe(false);
    expect(isGenerating({ status: "error", messages: [] } as ChatHistory)).toBe(
      false,
    );
  });

  it("returns false when status is missing (issue #4903 — treat as idle)", () => {
    expect(
      isGenerating({ status: undefined } as unknown as ChatHistory),
    ).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// resolveRealId
// ---------------------------------------------------------------------------
describe("resolveRealId", () => {
  it("exact id match: sets realId to the matched session's id and moves to front", () => {
    // A session whose id already equals tempSessionId (e.g. after a prior
    // merge). The function records session.id as realId and keeps id as-is.
    const session = {
      id: "match-id",
      name: "n",
      messages: [],
      sessionId: "console:default",
    };
    const { list, realId } = resolveRealId([session], "match-id");

    expect(realId).toBe("match-id");
    expect(list[0].id).toBe("match-id");
    expect((list[0] as { realId?: string }).realId).toBe("match-id");
    expect(list[0]).toBe(session);
  });

  it("exact id match moves the matched session to the front of the list", () => {
    const a = { id: "a", name: "n", messages: [], sessionId: "sa" };
    const b = { id: "match", name: "n", messages: [], sessionId: "sb" };
    const { list } = resolveRealId([a, b], "match");
    expect(list[0].id).toBe("match");
    expect(list[1].id).toBe("a");
  });

  it("sessionId fallback: sets realId to backend uuid and replaces id with tempSessionId", () => {
    // No exact id match, but a session matches by sessionId and has no realId.
    const session = {
      id: "backend-uuid",
      name: "n",
      messages: [],
      sessionId: "console:user",
    };
    const { list, realId } = resolveRealId([session], "console:user");

    expect(realId).toBe("backend-uuid");
    expect(list[0].id).toBe("console:user");
    expect((list[0] as { realId?: string }).realId).toBe("backend-uuid");
  });

  it("sessionId fallback skips sessions that already have realId (issue #3843)", () => {
    const resolved = {
      id: "other-id",
      name: "n",
      messages: [],
      sessionId: "console:user",
      realId: "already-resolved",
    };
    const { realId } = resolveRealId([resolved], "console:user");
    expect(realId).toBeNull();
  });

  it("returns realId null and unchanged list when no match", () => {
    const session = {
      id: "backend-uuid-3",
      name: "n",
      messages: [],
      sessionId: "console:other",
    };
    const { list, realId } = resolveRealId([session], "no-match-id");
    expect(realId).toBeNull();
    expect(list).toHaveLength(1);
    expect(list[0].id).toBe("backend-uuid-3");
  });

  it("handles empty session list", () => {
    const { list, realId } = resolveRealId([], "whatever");
    expect(realId).toBeNull();
    expect(list).toEqual([]);
  });
});
