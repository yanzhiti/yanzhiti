/**
 * 反馈闭环单测：三类负样本（工具失败 / 用户低分 / 压缩丢指令）与飞轮统计。
 *
 * 反馈表是**跨会话**的样本池，所以这些用例直接写真实 DB，并在 `beforeEach` 清表。
 */
import { beforeEach, describe, expect, test } from "bun:test";

import { db } from "./db";
import { agentFeedback } from "./db/schema";
import {
  NEGATIVE_RATING_THRESHOLD,
  feedbackStats,
  listNegatives,
  recordCompactionLoss,
  recordCorrectionEvent,
  recordToolOutcome,
  recordUserRating,
  topFailingTools,
} from "./agent-feedback";

beforeEach(() => {
  db.delete(agentFeedback).run();
});

describe("recordToolOutcome：工具反馈（D1）", () => {
  test("成功不算负样本，失败算", () => {
    recordToolOutcome({ toolName: "read_file", ok: true });
    recordToolOutcome({ toolName: "bash", ok: false, error: "command not found" });
    expect(feedbackStats().toolFailures).toBe(1);
    expect(listNegatives()).toHaveLength(1);
    expect(listNegatives()[0]!.toolName).toBe("bash");
  });

  test("失败时把报错写进 comment（自愈要看得到具体原因）", () => {
    recordToolOutcome({ toolName: "bash", ok: false, error: "ENOENT: no such file" });
    expect(listNegatives()[0]!.comment).toContain("ENOENT");
  });

  test("没给 error 时也有兜底说明，不留下空 comment", () => {
    recordToolOutcome({ toolName: "bash", ok: false });
    expect(listNegatives()[0]!.comment).toContain("bash");
  });
});

describe("recordUserRating：用户评分（A1）", () => {
  test("低分进负样本，高分不进", () => {
    recordUserRating({ rating: 1 });
    recordUserRating({ rating: 5 });
    const stats = feedbackStats();
    expect(stats.userRatings).toBe(2);
    expect(stats.userNegative).toBe(1);
  });

  test("评分被夹到 1~5（界面传错也不能污染样本池）", () => {
    recordUserRating({ rating: 99 });
    recordUserRating({ rating: -3 });
    expect(feedbackStats().userNegative).toBe(1);
    expect(feedbackStats().userRatings).toBe(2);
  });

  test("刚好等于阈值算负样本", () => {
    recordUserRating({ rating: NEGATIVE_RATING_THRESHOLD });
    expect(feedbackStats().userNegative).toBe(1);
  });
});

describe("recordCompactionLoss：压缩丢指令（B1）", () => {
  test("丢了就记一条并返回丢失条数", () => {
    expect(recordCompactionLoss({ lost: ["不要动数据库", "只在 src 下改"] })).toBe(2);
    expect(feedbackStats().compactionLosses).toBe(1);
  });

  test("没丢就不记（不能把压缩刷成负样本大户）", () => {
    expect(recordCompactionLoss({ lost: [] })).toBe(0);
    expect(feedbackStats().compactionLosses).toBe(0);
  });
});

describe("feedbackStats / topFailingTools：飞轮统计", () => {
  test("空库时统计全 0，不抛错", () => {
    expect(feedbackStats().total).toBe(0);
    expect(feedbackStats().negativeRate).toBe(0);
  });

  test("负样本率按真实比例算", () => {
    recordToolOutcome({ toolName: "a", ok: false });
    recordToolOutcome({ toolName: "b", ok: true });
    recordToolOutcome({ toolName: "c", ok: true });
    recordToolOutcome({ toolName: "d", ok: true });
    expect(feedbackStats().negativeRate).toBe(0.25);
  });

  test("按工具名聚合失败次数，失败多的排前面", () => {
    for (let i = 0; i < 3; i += 1) recordToolOutcome({ toolName: "bash", ok: false });
    for (let i = 0; i < 1; i += 1) recordToolOutcome({ toolName: "read_file", ok: false });
    const top = topFailingTools();
    expect(top[0]).toEqual({ toolName: "bash", failures: 3 });
    expect(top[1]).toEqual({ toolName: "read_file", failures: 1 });
  });

  test("成功的调用不进失败榜", () => {
    recordToolOutcome({ toolName: "bash", ok: true });
    expect(topFailingTools()).toHaveLength(0);
  });

  test("用户修正事件不污染工具统计（kind=correction 独立分类）", () => {
    // 用户推翻 Agent 判定 → isNegative=1，但这不是工具调用失败
    recordCorrectionEvent({
      originalDecision: "ask",
      userDecision: "override",
      permission: "bash",
      pattern: "npm test",
      timestamp: Date.now(),
    });
    recordToolOutcome({ toolName: "bash", ok: true });
    const stats = feedbackStats();
    // correction 事件不算工具失败、不膨胀工具总数
    expect(stats.toolTotal).toBe(1);
    expect(stats.toolFailures).toBe(0);
    // correction 事件不进失败工具榜
    expect(topFailingTools()).toHaveLength(0);
  });
});
