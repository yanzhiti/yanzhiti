import { describe, expect, it } from "bun:test";
import { evolveContextWindow } from "./agent-evolve-llm";
import { LOCAL_CONTEXT_WINDOW_DEFAULT, REMOTE_CONTEXT_WINDOW_DEFAULT } from "./agent-context";

describe("evolveContextWindow", () => {
  it("本地跟随 SERVER_CTX_SIZE", () => {
    expect(evolveContextWindow(false, "16384")).toBe(16384);
    expect(evolveContextWindow(false, 8192)).toBe(8192);
  });

  it("本地非法值回落到本地默认", () => {
    expect(evolveContextWindow(false, "")).toBe(LOCAL_CONTEXT_WINDOW_DEFAULT);
    expect(evolveContextWindow(false, "abc")).toBe(LOCAL_CONTEXT_WINDOW_DEFAULT);
    expect(evolveContextWindow(false, 0)).toBe(LOCAL_CONTEXT_WINDOW_DEFAULT);
  });

  it("【核心回归】云端用远端窗口，不再硬编码 32768", () => {
    expect(evolveContextWindow(true, "")).toBe(REMOTE_CONTEXT_WINDOW_DEFAULT);
    expect(evolveContextWindow(true, "8192")).toBe(REMOTE_CONTEXT_WINDOW_DEFAULT);
    expect(REMOTE_CONTEXT_WINDOW_DEFAULT).toBeGreaterThan(32768);
  });
});
