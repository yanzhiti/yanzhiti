/**
 * 低置信度连续触发阈值自适应单测。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import { db } from "./db";
import { agentFeedback, agentTrajectories } from "./db/schema";
import {
  DEFAULT_LOW_CONFIDENCE_STREAK,
  getLowConfidenceStreakThreshold,
  invalidateLowConfidenceStreakCache,
} from "./low-confidence-streak-detector";

beforeEach(() => {
  db.delete(agentFeedback).run();
  db.delete(agentTrajectories).run();
  invalidateLowConfidenceStreakCache();
});

describe("getLowConfidenceStreakThreshold：默认阈值", () => {
  test("空库时返回默认阈值", () => {
    const t = getLowConfidenceStreakThreshold();
    expect(t).toBe(DEFAULT_LOW_CONFIDENCE_STREAK);
  });
});

describe("getLowConfidenceStreakThreshold：钳位与整数", () => {
  test("始终在 [2, 10] 范围内且为整数", () => {
    for (let i = 0; i < 50; i++) {
      db.insert(agentFeedback).values({ kind: "tool", isNegative: 1, comment: null }).run();
    }
    invalidateLowConfidenceStreakCache();
    const t = getLowConfidenceStreakThreshold();
    expect(t).toBeGreaterThanOrEqual(2);
    expect(t).toBeLessThanOrEqual(10);
    expect(Number.isInteger(t)).toBe(true);
  });
});

describe("getLowConfidenceStreakThreshold：TTL 缓存", () => {
  test("连续调用返回相同值", () => {
    const t1 = getLowConfidenceStreakThreshold();
    const t2 = getLowConfidenceStreakThreshold();
    expect(t1).toBe(t2);
  });

  test("刷新缓存后重新计算", () => {
    const t1 = getLowConfidenceStreakThreshold();
    invalidateLowConfidenceStreakCache();
    const t2 = getLowConfidenceStreakThreshold();
    expect(t2).toBeGreaterThanOrEqual(2);
    expect(t2).toBeLessThanOrEqual(10);
    expect(t1).toBe(DEFAULT_LOW_CONFIDENCE_STREAK);
  });
});
