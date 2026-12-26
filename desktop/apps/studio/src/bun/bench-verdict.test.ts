import { describe, expect, test } from "bun:test";

import {
  computeFailureDiff,
  judgeVerdict,
  INCOMPARABLE_DIFF,
  type QuestionOutcome,
} from "./bench-verdict";

const outcomes = (spec: Record<string, boolean>): QuestionOutcome[] =>
  Object.entries(spec).map(([id, ok]) => ({ id, ok }));

describe("computeFailureDiff", () => {
  test("三类差分各自正确归桶", () => {
    const before = outcomes({
      "gsm8k:1": true,
      "gsm8k:2": true,
      "gsm8k:3": false,
      "ifeval:1": true,
    });
    const after = outcomes({
      "gsm8k:1": true,
      "gsm8k:2": false,
      "gsm8k:3": true,
      "ifeval:1": true,
    });

    const diff = computeFailureDiff(before, after);
    expect(diff.isComparable).toBe(true);
    expect(diff.newFailures).toEqual(["gsm8k:2"]);
    expect(diff.fixed).toEqual(["gsm8k:3"]);
    expect(diff.stillFailing).toEqual([]);
  });

  test("两次全过 → 全零差分", () => {
    const before = outcomes({ "gsm8k:1": true, "gsm8k:2": true });
    const after = outcomes({ "gsm8k:1": true, "gsm8k:2": true });

    const diff = computeFailureDiff(before, after);
    expect(diff.isComparable).toBe(true);
    expect(diff.newFailures).toEqual([]);
    expect(diff.fixed).toEqual([]);
    expect(diff.stillFailing).toEqual([]);
  });

  test("题目集合不一致 → 不可比（哨兵差分）", () => {
    const before = outcomes({ "gsm8k:1": true, "gsm8k:2": true });
    const after = outcomes({ "gsm8k:1": true, "gsm8k:3": true });

    const diff = computeFailureDiff(before, after);
    expect(diff.isComparable).toBe(false);
    expect(diff.newFailures).toEqual(INCOMPARABLE_DIFF.newFailures);
  });

  test("长度相同但 id 不同 → 不可比（防抽样漂移误判）", () => {
    const before = outcomes({ a: true, b: false });
    const after = outcomes({ c: true, d: false });

    const diff = computeFailureDiff(before, after);
    expect(diff.isComparable).toBe(false);
  });

  test("空输入 → 不可比（无可判据不下结论）", () => {
    const diff = computeFailureDiff([], outcomes({ a: true }));
    expect(diff.isComparable).toBe(false);
  });
});

describe("judgeVerdict", () => {
  const comparableDiff = (newFailures: string[]) => ({
    newFailures,
    fixed: [],
    stillFailing: [],
    isComparable: true,
  });

  test("铁律 1：出现新失败题 → REJECT，哪怕总分大涨（一票否决）", () => {
    const judged = judgeVerdict({
      diff: comparableDiff(["gsm8k:2"]),
      scoreDelta: 20,
      improvementThreshold: 2,
    });
    expect(judged.verdict).toBe("REJECT");
    expect(judged.reason).toContain("gsm8k:2");
  });

  test("无新失败 + 分数达阈值 → ACCEPT", () => {
    const judged = judgeVerdict({
      diff: comparableDiff([]),
      scoreDelta: 3,
      improvementThreshold: 2,
    });
    expect(judged.verdict).toBe("ACCEPT");
  });

  test("无新失败 + 分数变化不显著 → NEUTRAL", () => {
    const judged = judgeVerdict({
      diff: comparableDiff([]),
      scoreDelta: 0.5,
      improvementThreshold: 2,
    });
    expect(judged.verdict).toBe("NEUTRAL");
  });

  test("无新失败 + 分数退化 → NEUTRAL（退化兜底归外层连续暂停逻辑，不越权 REJECT）", () => {
    const judged = judgeVerdict({
      diff: comparableDiff([]),
      scoreDelta: -5,
      improvementThreshold: 2,
    });
    expect(judged.verdict).toBe("NEUTRAL");
  });

  test("差分不可比 → NEUTRAL（判据输入不可信时保守处理）", () => {
    const judged = judgeVerdict({
      diff: { newFailures: [], fixed: [], stillFailing: [], isComparable: false },
      scoreDelta: 10,
      improvementThreshold: 2,
    });
    expect(judged.verdict).toBe("NEUTRAL");
    expect(judged.reason).toContain("不可比");
  });

  test("REJECT reason 对超过 5 道新失败的题目做截断展示", () => {
    const judged = judgeVerdict({
      diff: comparableDiff(["a:1", "a:2", "a:3", "a:4", "a:5", "a:6", "a:7"]),
      scoreDelta: 1,
      improvementThreshold: 2,
    });
    expect(judged.verdict).toBe("REJECT");
    expect(judged.reason).toContain("7 道题");
    expect(judged.reason).toContain("等");
  });
});
