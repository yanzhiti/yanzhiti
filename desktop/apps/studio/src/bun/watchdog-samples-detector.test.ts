/**
 * 内存看门狗触发采样数自适应单测。
 */
import { describe, expect, test } from "bun:test";

import {
  DEFAULT_WATCHDOG_SAMPLES_TO_TRIGGER,
  getWatchdogSamplesToTrigger,
} from "./watchdog-samples-detector";

const MB = 1024 * 1024;

describe("getWatchdogSamplesToTrigger：默认值", () => {
  test("双模型+中度低内存返回默认值", () => {
    expect(getWatchdogSamplesToTrigger(2, 400 * MB, 1024 * MB)).toBe(
      DEFAULT_WATCHDOG_SAMPLES_TO_TRIGGER,
    );
  });
});

describe("getWatchdogSamplesToTrigger：模型数量适应", () => {
  test("多模型(>2)提高阈值", () => {
    expect(getWatchdogSamplesToTrigger(3, 400 * MB, 1024 * MB)).toBeGreaterThanOrEqual(5);
  });

  test("单模型降低阈值", () => {
    expect(getWatchdogSamplesToTrigger(1, 400 * MB, 1024 * MB)).toBeLessThanOrEqual(2);
  });
});

describe("getWatchdogSamplesToTrigger：内存紧急适应", () => {
  test("内存极低(<30%水位)降低阈值", () => {
    expect(getWatchdogSamplesToTrigger(2, 100 * MB, 1024 * MB)).toBeLessThanOrEqual(2);
  });
});

describe("getWatchdogSamplesToTrigger：钳位", () => {
  test("始终在 [2, 6] 范围内且为整数", () => {
    for (const rc of [0, 1, 2, 3, 5, 10]) {
      for (const fb of [0, 50, 100, 300, 500, 1024]) {
        for (const mf of [128, 512, 1024, 2048]) {
          const t = getWatchdogSamplesToTrigger(rc, fb * MB, mf * MB);
          expect(t).toBeGreaterThanOrEqual(2);
          expect(t).toBeLessThanOrEqual(6);
          expect(Number.isInteger(t)).toBe(true);
        }
      }
    }
  });
});
