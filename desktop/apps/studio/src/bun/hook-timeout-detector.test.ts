import { describe, expect, it } from "bun:test";
import { detectHookTimeout } from "./hook-timeout-detector";

describe("detectHookTimeout", () => {
  it("session_start 返回 10_000", () => {
    expect(detectHookTimeout("session_start")).toBe(10_000);
  });

  it("user_prompt_submit 返回 5_000", () => {
    expect(detectHookTimeout("user_prompt_submit")).toBe(5_000);
  });

  it("未知事件返回 5_000（默认）", () => {
    expect(detectHookTimeout("unknown")).toBe(5_000);
  });
});
