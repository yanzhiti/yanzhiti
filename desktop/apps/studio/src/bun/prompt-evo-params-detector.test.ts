import { describe, expect, it } from "bun:test";
import {
  DEFAULT_AB_TEST_TASKS,
  DEFAULT_WIN_THRESHOLD,
  DEFAULT_MAX_HISTORY,
  getPromptEvoParams,
} from "./prompt-evo-params-detector";

describe("prompt-evo-params-detector", () => {
  it("默认值与原常量一致（向后兼容）", () => {
    expect(DEFAULT_AB_TEST_TASKS).toBe(5);
    expect(DEFAULT_WIN_THRESHOLD).toBe(5);
    expect(DEFAULT_MAX_HISTORY).toBe(5);
  });

  it("中等版本 + 中等变异 → 默认参数", () => {
    const p = getPromptEvoParams(10, 5);
    expect(p.abTestTasks).toBe(DEFAULT_AB_TEST_TASKS);
    expect(p.winThreshold).toBe(DEFAULT_WIN_THRESHOLD);
    expect(p.maxHistory).toBe(DEFAULT_MAX_HISTORY);
  });

  it("历史版本多（>20）→ 更多测试任务 + 保留更多历史", () => {
    const p = getPromptEvoParams(30, 5);
    expect(p.abTestTasks).toBe(8);
    expect(p.maxHistory).toBe(10);
  });

  it("历史版本少（<5）→ 更少测试任务", () => {
    const p = getPromptEvoParams(3, 5);
    expect(p.abTestTasks).toBe(3);
  });

  it("变异次数多（>10）→ 更低胜出阈值", () => {
    const p = getPromptEvoParams(10, 15);
    expect(p.winThreshold).toBe(3);
  });

  it("变异次数少（<3）→ 更高胜出阈值", () => {
    const p = getPromptEvoParams(10, 2);
    expect(p.winThreshold).toBe(8);
  });

  it("所有参数在钳位区间内", () => {
    const cases: [number, number][] = [
      [0, 0],
      [1, 1],
      [10, 5],
      [50, 20],
      [100, 50],
    ];
    for (const [v, m] of cases) {
      const r = getPromptEvoParams(v, m);
      expect(r.abTestTasks).toBeGreaterThanOrEqual(2);
      expect(r.abTestTasks).toBeLessThanOrEqual(10);
      expect(r.winThreshold).toBeGreaterThanOrEqual(1);
      expect(r.winThreshold).toBeLessThanOrEqual(15);
      expect(r.maxHistory).toBeGreaterThanOrEqual(3);
      expect(r.maxHistory).toBeLessThanOrEqual(20);
      expect(Number.isInteger(r.abTestTasks)).toBe(true);
      expect(Number.isInteger(r.winThreshold)).toBe(true);
      expect(Number.isInteger(r.maxHistory)).toBe(true);
    }
  });
});
