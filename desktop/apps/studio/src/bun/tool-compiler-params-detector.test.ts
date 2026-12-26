import { describe, expect, test } from "bun:test";

import { getToolCompilerParams } from "./tool-compiler-params-detector";

describe("getToolCompilerParams", () => {
  test("默认（中等数据）→ 基线值", () => {
    const p = getToolCompilerParams(100, 5, 8);
    expect(p.minSupport).toBe(5);
    expect(p.minConfidence).toBe(0.05);
    expect(p.maxComposite).toBe(20);
    expect(p.maxLen).toBe(5);
  });

  test("轨迹多 → 提高支持度门槛", () => {
    const p = getToolCompilerParams(300, 5, 8);
    expect(p.minSupport).toBe(10);
    expect(p.minConfidence).toBe(0.08);
  });

  test("轨迹少 → 降低支持度门槛", () => {
    const p = getToolCompilerParams(10, 5, 8);
    expect(p.minSupport).toBe(3);
    expect(p.minConfidence).toBe(0.03);
  });

  test("已有复合工具多 → 降低上限", () => {
    const p = getToolCompilerParams(100, 18, 8);
    expect(p.maxComposite).toBe(10);
  });

  test("轨迹长 → 提高最大子序列长度", () => {
    const p = getToolCompilerParams(100, 5, 20);
    expect(p.maxLen).toBe(7);
  });

  test("轨迹短 → 降低最大子序列长度", () => {
    const p = getToolCompilerParams(100, 5, 3);
    expect(p.maxLen).toBe(3);
  });

  test("空轨迹 → 保持默认", () => {
    const p = getToolCompilerParams(0, 0, 0);
    expect(p.minSupport).toBe(5);
    expect(p.maxLen).toBe(3); // avgLen < 5 triggers
  });
});
