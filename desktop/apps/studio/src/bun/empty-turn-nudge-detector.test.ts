/**
 * 空回合提醒阈值自适应单测。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import { db } from "./db";
import { agentFeedback, agentTrajectories } from "./db/schema";
import {
  DEFAULT_MAX_EMPTY_TURN_NUDGES,
  getMaxEmptyTurnNudges,
  invalidateEmptyTurnNudgeCache,
} from "./empty-turn-nudge-detector";

beforeEach(() => {
  db.delete(agentFeedback).run();
  db.delete(agentTrajectories).run();
  invalidateEmptyTurnNudgeCache();
});

describe("getMaxEmptyTurnNudges：默认阈值", () => {
  test("空库时返回默认阈值", () => {
    const t = getMaxEmptyTurnNudges();
    expect(t).toBe(DEFAULT_MAX_EMPTY_TURN_NUDGES);
  });
});

describe("getMaxEmptyTurnNudges：钳位与整数", () => {
  test("始终在 [1, 3] 范围内且为整数", () => {
    for (let i = 0; i < 50; i++) {
      db.insert(agentFeedback).values({ kind: "tool", isNegative: 1, comment: null }).run();
    }
    invalidateEmptyTurnNudgeCache();
    const t = getMaxEmptyTurnNudges();
    expect(t).toBeGreaterThanOrEqual(1);
    expect(t).toBeLessThanOrEqual(3);
    expect(Number.isInteger(t)).toBe(true);
  });
});

describe("getMaxEmptyTurnNudges：TTL 缓存", () => {
  test("连续调用返回相同值", () => {
    const t1 = getMaxEmptyTurnNudges();
    const t2 = getMaxEmptyTurnNudges();
    expect(t1).toBe(t2);
  });

  test("刷新缓存后重新计算", () => {
    const t1 = getMaxEmptyTurnNudges();
    invalidateEmptyTurnNudgeCache();
    const t2 = getMaxEmptyTurnNudges();
    expect(t2).toBeGreaterThanOrEqual(1);
    expect(t2).toBeLessThanOrEqual(3);
    expect(t1).toBe(DEFAULT_MAX_EMPTY_TURN_NUDGES);
  });
});
