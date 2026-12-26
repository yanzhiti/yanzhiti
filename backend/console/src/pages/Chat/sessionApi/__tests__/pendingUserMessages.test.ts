/**
 * 行为规范：pendingUserMessages 纯函数单元测试
 *
 * 锁定 src/pages/Chat/sessionApi/pendingUserMessages.ts 中
 * sessionStorage 读写/清除行为。这些函数用于在页面刷新后恢复
 * 用户最后一条未持久化消息。
 */
import { describe, it, expect, beforeEach } from "vitest";

import {
  savePendingUserMessage,
  loadPendingUserMessage,
  clearPendingUserMessage,
} from "../pendingUserMessages";

beforeEach(() => {
  sessionStorage.clear();
});

describe("savePendingUserMessage / loadPendingUserMessage", () => {
  it("save then load returns the saved text", () => {
    savePendingUserMessage("session-1", "hello world");
    expect(loadPendingUserMessage("session-1")).toBe("hello world");
  });

  it("load returns empty string for unknown session id", () => {
    expect(loadPendingUserMessage("never-saved")).toBe("");
  });

  it("isolates storage per session id", () => {
    savePendingUserMessage("a", "text-a");
    savePendingUserMessage("b", "text-b");
    expect(loadPendingUserMessage("a")).toBe("text-a");
    expect(loadPendingUserMessage("b")).toBe("text-b");
  });

  it("overwrites previous value on re-save", () => {
    savePendingUserMessage("s", "first");
    savePendingUserMessage("s", "second");
    expect(loadPendingUserMessage("s")).toBe("second");
  });
});

describe("clearPendingUserMessage", () => {
  it("clear removes the saved entry, load returns empty", () => {
    savePendingUserMessage("session-2", "to be cleared");
    expect(loadPendingUserMessage("session-2")).toBe("to be cleared");
    clearPendingUserMessage("session-2");
    expect(loadPendingUserMessage("session-2")).toBe("");
  });

  it("clear on unknown key does not throw", () => {
    expect(() => clearPendingUserMessage("never-existed")).not.toThrow();
  });
});
