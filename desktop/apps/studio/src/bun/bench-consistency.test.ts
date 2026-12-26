import { describe, expect, test } from "bun:test";

import { computeOutcomeConsistency, type OutcomeRun } from "./bench-consistency";

const run = (spec: Record<string, boolean>): OutcomeRun[] =>
  Object.entries(spec).map(([id, ok]) => ({ id, ok }));

describe("computeOutcomeConsistency", () => {
  test("全程恒定（全过 / 全挂）→ stable，flakyRate=0", () => {
    const stats = computeOutcomeConsistency([
      run({ "gsm8k:1": true, "gsm8k:2": false }),
      run({ "gsm8k:1": true, "gsm8k:2": false }),
      run({ "gsm8k:1": true, "gsm8k:2": false }),
    ]);
    expect(stats.measured).toBe(2);
    expect(stats.stable).toBe(2);
    expect(stats.flaky).toBe(0);
    expect(stats.flakyRate).toBe(0);
    expect(stats.flakyIds).toEqual([]);
  });

  test("同一题忽过忽挂 → flaky", () => {
    const stats = computeOutcomeConsistency([
      run({ "gsm8k:1": true }),
      run({ "gsm8k:1": false }),
      run({ "gsm8k:1": true }),
    ]);
    expect(stats.measured).toBe(1);
    expect(stats.stable).toBe(0);
    expect(stats.flaky).toBe(1);
    expect(stats.flakyRate).toBe(1);
    expect(stats.flakyIds).toEqual(["gsm8k:1"]);
  });

  test("混合 stable 与 flaky → 比例正确", () => {
    const stats = computeOutcomeConsistency([
      run({ a: true, b: true, c: false }),
      run({ a: true, b: false, c: false }),
    ]);
    // a 全过、c 全挂 → stable；b 翻转 → flaky
    expect(stats.measured).toBe(3);
    expect(stats.stable).toBe(2);
    expect(stats.flaky).toBe(1);
    expect(stats.flakyRate).toBeCloseTo(0.3333, 4);
    expect(stats.flakyIds).toEqual(["b"]);
  });

  test("只出现一次的题不纳入统计（默认 minRuns=2）", () => {
    const stats = computeOutcomeConsistency([
      run({ a: true }),
      run({ b: false }),
    ]);
    expect(stats.measured).toBe(0);
    expect(stats.flakyRate).toBeNull();
  });

  test("空输入 / 全 undefined → 无可判据，flakyRate=null", () => {
    expect(computeOutcomeConsistency([]).flakyRate).toBeNull();
    expect(computeOutcomeConsistency([undefined, undefined]).flakyRate).toBeNull();
  });

  test("undefined 轮次被跳过，不干扰统计", () => {
    const stats = computeOutcomeConsistency([
      run({ a: true }),
      undefined,
      run({ a: false }),
    ]);
    expect(stats.measured).toBe(1);
    expect(stats.flaky).toBe(1);
    expect(stats.flakyIds).toEqual(["a"]);
  });

  test("minRuns 可配置", () => {
    const withDefault = computeOutcomeConsistency([
      run({ a: true }),
      run({ a: true }),
    ]);
    const strict = computeOutcomeConsistency(
      [run({ a: true }), run({ a: true })],
      { minRuns: 3 },
    );
    expect(withDefault.measured).toBe(1);
    expect(strict.measured).toBe(0);
    expect(strict.flakyRate).toBeNull();
  });

  test("flakyIds 受 maxReport 截断", () => {
    const spec = { a: true, b: true, c: true, d: true };
    const stats = computeOutcomeConsistency(
      [run(spec), run({ a: false, b: false, c: false, d: false })],
      { maxReport: 2 },
    );
    expect(stats.flaky).toBe(4);
    expect(stats.flakyIds.length).toBe(2);
  });

  test("KI 语义：抖动题被识别，稳定题的『方差为零』被确认", () => {
    // 模拟一个 Agent 在 3 轮里：题 x 永远对（方差零），题 y 永远错（方差零），
    // 题 z 忽对忽错（抖动）。与论文里 NSE 方差为零的组合数对照。
    const stats = computeOutcomeConsistency([
      run({ x: true, y: false, z: true }),
      run({ x: true, y: false, z: false }),
      run({ x: true, y: false, z: false }),
    ]);
    expect(stats.stable).toBe(2); // x, y
    expect(stats.flaky).toBe(1);  // z
    expect(stats.flakyIds).toEqual(["z"]);
  });
});
