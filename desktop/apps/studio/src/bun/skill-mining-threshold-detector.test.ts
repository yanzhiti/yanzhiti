/**
 * 技能挖掘阈值自适应单测。
 *
 * 验证 predictMiningThresholds 在不同系统状态下返回合理的阈值，
 * 且始终 >= 默认值（向后兼容）。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import { db } from "./db";
import { agentFeedback, agentMinedSkills, agentTrajectories } from "./db/schema";
import {
  DEFAULT_MIN_CONFIDENCE,
  DEFAULT_MIN_SUPPORT,
  predictMiningThresholds,
} from "./skill-mining-threshold-detector";

beforeEach(() => {
  db.delete(agentTrajectories).run();
  db.delete(agentMinedSkills).run();
  db.delete(agentFeedback).run();
});

describe("predictMiningThresholds：默认阈值", () => {
  test("空库时返回默认阈值", () => {
    const t = predictMiningThresholds(0);
    expect(t.minSupport).toBe(DEFAULT_MIN_SUPPORT);
    expect(t.minConfidence).toBe(DEFAULT_MIN_CONFIDENCE);
  });

  test("少量数据时仍返回默认阈值", () => {
    for (let i = 0; i < 5; i++) {
      db.insert(agentTrajectories)
        .values({ intent: "search", intentText: "search", steps: "[]", ok: 1 })
        .run();
    }
    const t = predictMiningThresholds(3);
    expect(t.minSupport).toBe(DEFAULT_MIN_SUPPORT);
    expect(t.minConfidence).toBe(DEFAULT_MIN_CONFIDENCE);
  });
});

describe("predictMiningThresholds：自适应更严格", () => {
  test("大量数据 + 健康 + 技能多 → 最严格", () => {
    for (let i = 0; i < 100; i++) {
      db.insert(agentTrajectories)
        .values({ intent: "search", intentText: "search", steps: "[]", ok: 1 })
        .run();
    }
    for (let i = 0; i < 10; i++) {
      db.insert(agentMinedSkills)
        .values({ skillId: `skill_${i}`, intent: "x", steps: "[]", confidence: 0.8, support: 5 })
        .run();
    }
    // 插入正反馈让 competence 高
    for (let i = 0; i < 20; i++) {
      db.insert(agentFeedback)
        .values({ kind: "tool", isNegative: 0, rating: null, conversationId: null, comment: null })
        .run();
    }
    const t = predictMiningThresholds(50);
    expect(t.minSupport).toBeGreaterThanOrEqual(5);
    expect(t.minConfidence).toBeGreaterThanOrEqual(0.7);
  });

  test("技能多（>=10）→ 更严格", () => {
    for (let i = 0; i < 10; i++) {
      db.insert(agentMinedSkills)
        .values({ skillId: `skill_${i}`, intent: "x", steps: "[]", confidence: 0.8, support: 5 })
        .run();
    }
    const t = predictMiningThresholds(5);
    expect(t.minSupport).toBeGreaterThanOrEqual(5);
    expect(t.minConfidence).toBeGreaterThanOrEqual(0.7);
  });

  test("意图数据多（>=30）→ 适度更严格", () => {
    const t = predictMiningThresholds(30);
    expect(t.minSupport).toBeGreaterThanOrEqual(4);
    expect(t.minConfidence).toBeGreaterThanOrEqual(0.65);
  });
});

describe("predictMiningThresholds：永不低于默认值", () => {
  test("任何状态下 minSupport >= DEFAULT_MIN_SUPPORT", () => {
    for (let i = 0; i < 200; i++) {
      db.insert(agentTrajectories)
        .values({ intent: "x", intentText: "x", steps: "[]", ok: 1 })
        .run();
    }
    const t = predictMiningThresholds(100);
    expect(t.minSupport).toBeGreaterThanOrEqual(DEFAULT_MIN_SUPPORT);
    expect(t.minConfidence).toBeGreaterThanOrEqual(DEFAULT_MIN_CONFIDENCE);
  });
});
