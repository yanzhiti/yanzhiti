/**
 * 回退冷却时间自适应单测。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import { db } from "./db";
import { agentFeedback, agentTrajectories } from "./db/schema";
import {
  getFallbackCooldownMs,
  invalidateFallbackCooldownCache,
} from "./fallback-cooldown-detector";

beforeEach(() => {
  db.delete(agentFeedback).run();
  db.delete(agentTrajectories).run();
  invalidateFallbackCooldownCache();
});

describe("getFallbackCooldownMs：默认冷却时间", () => {
  test("空库时在合理范围内", () => {
    const t = getFallbackCooldownMs();
    expect(t).toBeGreaterThanOrEqual(15_000);
    expect(t).toBeLessThanOrEqual(300_000);
  });
});

describe("getFallbackCooldownMs：钳位", () => {
  test("始终在 [15s, 5min] 范围内", () => {
    for (let i = 0; i < 50; i++) {
      db.insert(agentFeedback).values({ kind: "tool", isNegative: 1, comment: null }).run();
    }
    invalidateFallbackCooldownCache();
    const t = getFallbackCooldownMs();
    expect(t).toBeGreaterThanOrEqual(15_000);
    expect(t).toBeLessThanOrEqual(300_000);
  });
});

describe("getFallbackCooldownMs：TTL 缓存", () => {
  test("连续调用返回相同值", () => {
    const t1 = getFallbackCooldownMs();
    const t2 = getFallbackCooldownMs();
    expect(t1).toBe(t2);
  });

  test("刷新缓存后重新计算", () => {
    const t1 = getFallbackCooldownMs();
    invalidateFallbackCooldownCache();
    const t2 = getFallbackCooldownMs();
    expect(t2).toBeGreaterThanOrEqual(15_000);
    expect(t2).toBeLessThanOrEqual(300_000);
    expect(t1).toBe(t2);
  });
});
