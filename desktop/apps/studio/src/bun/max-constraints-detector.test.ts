/**
 * 单条消息约束提取上限自适应单测。
 */
import { describe, expect, test } from "bun:test";

import {
  DEFAULT_MAX_CONSTRAINTS_PER_MESSAGE,
  getMaxConstraintsPerMessage,
} from "./max-constraints-detector";

describe("getMaxConstraintsPerMessage：默认值", () => {
  test("中等长度消息返回默认值", () => {
    expect(getMaxConstraintsPerMessage(500)).toBe(DEFAULT_MAX_CONSTRAINTS_PER_MESSAGE);
    expect(getMaxConstraintsPerMessage(1000)).toBe(DEFAULT_MAX_CONSTRAINTS_PER_MESSAGE);
  });
});

describe("getMaxConstraintsPerMessage：长度适应", () => {
  test("长消息(>2000)提高上限", () => {
    expect(getMaxConstraintsPerMessage(3000)).toBeGreaterThanOrEqual(12);
  });

  test("短消息(<200)降低上限", () => {
    expect(getMaxConstraintsPerMessage(100)).toBeLessThanOrEqual(4);
  });
});

describe("getMaxConstraintsPerMessage：钳位", () => {
  test("始终在 [2, 16] 范围内且为整数", () => {
    for (const len of [0, 1, 50, 100, 200, 500, 1000, 2000, 5000, 10000]) {
      const l = getMaxConstraintsPerMessage(len);
      expect(l).toBeGreaterThanOrEqual(2);
      expect(l).toBeLessThanOrEqual(16);
      expect(Number.isInteger(l)).toBe(true);
    }
  });
});
