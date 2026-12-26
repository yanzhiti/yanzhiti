/**
 * 周期进化间隔自适应单测。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import { db } from "./db";
import { agentFeedback, agentTrajectories } from "./db/schema";
import {
  getPeriodicEvolutionInterval,
  invalidatePeriodicEvolutionIntervalCache,
} from "./periodic-evolution-interval-detector";

beforeEach(() => {
  db.delete(agentFeedback).run();
  db.delete(agentTrajectories).run();
  invalidatePeriodicEvolutionIntervalCache();
});

describe("getPeriodicEvolutionInterval：默认间隔", () => {
  test("空库时在合理范围内", () => {
    const t = getPeriodicEvolutionInterval();
    expect(t).toBeGreaterThanOrEqual(3600000);
    expect(t).toBeLessThanOrEqual(172800000);
  });
});

describe("getPeriodicEvolutionInterval：钳位", () => {
  test("始终在 [1h, 48h] 范围内", () => {
    for (let i = 0; i < 50; i++) {
      db.insert(agentFeedback).values({ kind: "tool", isNegative: 1, comment: null }).run();
    }
    invalidatePeriodicEvolutionIntervalCache();
    const t = getPeriodicEvolutionInterval();
    expect(t).toBeGreaterThanOrEqual(3600000);
    expect(t).toBeLessThanOrEqual(172800000);
  });
});

describe("getPeriodicEvolutionInterval：TTL 缓存", () => {
  test("连续调用返回相同值", () => {
    const t1 = getPeriodicEvolutionInterval();
    const t2 = getPeriodicEvolutionInterval();
    expect(t1).toBe(t2);
  });

  test("刷新缓存后重新计算", () => {
    const t1 = getPeriodicEvolutionInterval();
    invalidatePeriodicEvolutionIntervalCache();
    const t2 = getPeriodicEvolutionInterval();
    expect(t2).toBeGreaterThanOrEqual(3600000);
    expect(t2).toBeLessThanOrEqual(172800000);
    expect(t1).toBe(t2);
  });
});
