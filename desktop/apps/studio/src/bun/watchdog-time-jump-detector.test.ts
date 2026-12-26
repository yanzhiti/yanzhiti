import { describe, expect, test } from "bun:test";

import { isTickTimeJump, TICK_JUMP_THRESHOLD_MS } from "./watchdog-time-jump-detector";

describe("watchdog 巡检间隔跳变检测", () => {
  test("正常巡检间隔（2s）与 GC 抖动不算跳变", () => {
    expect(isTickTimeJump(0)).toBe(false);
    expect(isTickTimeJump(2_000)).toBe(false);
    expect(isTickTimeJump(15_000)).toBe(false);
    expect(isTickTimeJump(TICK_JUMP_THRESHOLD_MS - 1)).toBe(false);
  });

  test("达到阈值判定为跳变（系统睡眠唤醒）", () => {
    expect(isTickTimeJump(TICK_JUMP_THRESHOLD_MS)).toBe(true);
    // 2026-12 app.log 实测的两个跳变量级：4.5h / 10.6h
    expect(isTickTimeJump(16_284_934)).toBe(true);
    expect(isTickTimeJump(38_272_553)).toBe(true);
  });
});
