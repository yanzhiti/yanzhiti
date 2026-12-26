import { describe, expect, it } from "bun:test";
import { detectDedupWindowMs } from "./dedup-window-detector";

const MIN = 60 * 1000;

describe("detectDedupWindowMs", () => {
  it("空池 10 - 2 = 8 分钟", () => {
    expect(detectDedupWindowMs({ totalExperiences: 0 })).toBe(8 * MIN);
  });

  it("小池（5条）= 10 分钟", () => {
    expect(detectDedupWindowMs({ totalExperiences: 5 })).toBe(10 * MIN);
  });

  it("中等池（60条）= 10 + 5 = 15 分钟", () => {
    expect(detectDedupWindowMs({ totalExperiences: 60 })).toBe(15 * MIN);
  });

  it("大池（150条）= 10 + 10 = 20 分钟", () => {
    expect(detectDedupWindowMs({ totalExperiences: 150 })).toBe(20 * MIN);
  });

  it("不低于下限 5 分钟", () => {
    expect(detectDedupWindowMs({ totalExperiences: 0 })).toBeGreaterThanOrEqual(5 * MIN);
  });

  it("不超过上限 30 分钟", () => {
    expect(detectDedupWindowMs({ totalExperiences: 1000 })).toBeLessThanOrEqual(30 * MIN);
  });

  it("池越大窗口越长", () => {
    const small = detectDedupWindowMs({ totalExperiences: 10 });
    const large = detectDedupWindowMs({ totalExperiences: 200 });
    expect(large).toBeGreaterThan(small);
  });
});
