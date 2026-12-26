import { describe, expect, it } from "bun:test";
import { detectAssessTimeout } from "./assess-timeout-detector";

describe("detectAssessTimeout", () => {
  it("短命令（<50）返回 8s", () => {
    expect(detectAssessTimeout(10)).toBe(8_000);
    expect(detectAssessTimeout(49)).toBe(8_000);
  });

  it("中等命令（50-199）返回 10s", () => {
    expect(detectAssessTimeout(50)).toBe(10_000);
    expect(detectAssessTimeout(100)).toBe(10_000);
    expect(detectAssessTimeout(199)).toBe(10_000);
  });

  it("长命令（≥200）返回 15s", () => {
    expect(detectAssessTimeout(200)).toBe(15_000);
    expect(detectAssessTimeout(500)).toBe(15_000);
  });
});
