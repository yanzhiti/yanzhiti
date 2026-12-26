/**
 * 置信度阈值自适应单测。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import { db } from "./db";
import { agentFeedback, agentTrajectories } from "./db/schema";
import {
  DEFAULT_CONFIDENCE_THRESHOLD,
  getConfidenceThreshold,
  invalidateConfidenceThresholdCache,
} from "./confidence-threshold-detector";

beforeEach(() => {
  db.delete(agentFeedback).run();
  db.delete(agentTrajectories).run();
  invalidateConfidenceThresholdCache();
});

describe("getConfidenceThreshold：默认阈值", () => {
  test("空库时返回默认阈值", () => {
    const t = getConfidenceThreshold();
    expect(t).toBe(DEFAULT_CONFIDENCE_THRESHOLD);
  });
});

describe("getConfidenceThreshold：钳位", () => {
  test("始终在 [0.20, 0.50] 范围内", () => {
    for (let i = 0; i < 50; i++) {
      db.insert(agentFeedback).values({ kind: "tool", isNegative: 1, comment: null }).run();
    }
    invalidateConfidenceThresholdCache();
    const t = getConfidenceThreshold();
    expect(t).toBeGreaterThanOrEqual(0.2);
    expect(t).toBeLessThanOrEqual(0.5);
  });
});

describe("getConfidenceThreshold：TTL 缓存", () => {
  test("连续调用返回相同值", () => {
    const t1 = getConfidenceThreshold();
    const t2 = getConfidenceThreshold();
    expect(t1).toBe(t2);
  });

  test("刷新缓存后可能变化", () => {
    invalidateConfidenceThresholdCache();
    const t2 = getConfidenceThreshold();
    expect(t2).toBeGreaterThanOrEqual(0.2);
    expect(t2).toBeLessThanOrEqual(0.5);
  });
});
