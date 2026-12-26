import { describe, expect, it } from "bun:test";
import { detectMaxUtteranceSeconds } from "./utterance-max-seconds-detector";

describe("detectMaxUtteranceSeconds", () => {
  it("local 返回 30 秒", () => {
    expect(detectMaxUtteranceSeconds("local")).toBe(30);
  });

  it("cloud 返回 45 秒", () => {
    expect(detectMaxUtteranceSeconds("cloud")).toBe(45);
  });

  it("始终 ≥ 30（不低于默认值）", () => {
    expect(detectMaxUtteranceSeconds("local")).toBeGreaterThanOrEqual(30);
    expect(detectMaxUtteranceSeconds("cloud")).toBeGreaterThanOrEqual(30);
  });
});
