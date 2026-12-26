import { test, expect, describe } from "bun:test";
import { predictRrfWeights } from "./rrf-weight-detector";

describe("rrf-weight-detector", () => {
  test("短查询+关键词多→偏关键词", () => {
    const r = predictRrfWeights(5, 40, 10, true, 0.2, true, 2, 0.6);
    expect(r.classId).toBe(0);
    expect(r.kwWeight).toBeGreaterThan(r.vecWeight);
  });

  test("长查询+向量多→偏向量", () => {
    const r = predictRrfWeights(80, 10, 45, true, 0.2, false, 15, 0.6);
    expect(r.classId).toBe(2);
    expect(r.vecWeight).toBeGreaterThan(r.kwWeight);
  });

  test("中等查询+均衡→均衡", () => {
    const r = predictRrfWeights(30, 25, 25, true, 0.4, true, 6, 0.0);
    expect(r.classId).toBe(1);
    expect(r.kwWeight).toBe(r.vecWeight);
  });

  test("无向量路→偏关键词", () => {
    const r = predictRrfWeights(10, 30, 0, false, 0.0, true, 3, 1.0);
    expect(r.classId).toBe(0);
  });

  test("中文短查询→偏关键词", () => {
    const r = predictRrfWeights(6, 35, 15, true, 0.3, true, 2, 0.4);
    expect(r.classId).toBe(0);
  });

  test("英文长查询→偏向量", () => {
    const r = predictRrfWeights(100, 15, 40, true, 0.2, false, 18, 0.5);
    expect(r.classId).toBe(2);
  });

  test("高重叠→均衡", () => {
    const r = predictRrfWeights(20, 30, 30, true, 0.8, true, 5, 0.0);
    expect(r.classId).toBe(1);
  });

  test("关键词远多于向量→偏关键词", () => {
    const r = predictRrfWeights(8, 45, 5, true, 0.1, true, 2, 0.8);
    expect(r.classId).toBe(0);
  });

  test("向量远多于关键词→偏向量", () => {
    const r = predictRrfWeights(60, 5, 45, true, 0.1, false, 12, 0.8);
    expect(r.classId).toBe(2);
  });

  test("概率和为1", () => {
    const r = predictRrfWeights(30, 20, 20, true, 0.3, true, 5, 0.2);
    const sum = r.probabilities[0] + r.probabilities[1] + r.probabilities[2];
    expect(sum).toBeCloseTo(1.0, 5);
  });

  test("权重值正确", () => {
    expect(predictRrfWeights(5, 40, 10, true, 0.2, true, 2, 0.6).kwWeight).toBe(0.7);
    expect(predictRrfWeights(80, 10, 45, true, 0.2, false, 15, 0.6).vecWeight).toBe(0.7);
    expect(predictRrfWeights(30, 25, 25, true, 0.4, true, 6, 0.0).kwWeight).toBe(0.5);
  });
});
