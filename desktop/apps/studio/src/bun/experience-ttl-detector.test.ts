import { describe, expect, it } from "bun:test";
import { detectExperienceTtlMs } from "./experience-ttl-detector";

const DAY = 24 * 60 * 60 * 1000;

describe("detectExperienceTtlMs", () => {
  it("空池默认 90 天", () => {
    expect(detectExperienceTtlMs({ totalExperiences: 0, avgSuccessCount: 0 })).toBe(90 * DAY);
  });

  it("池子大且成功率高 → 90 - 20 + 20 = 90 天", () => {
    expect(detectExperienceTtlMs({ totalExperiences: 150, avgSuccessCount: 6 })).toBe(90 * DAY);
  });

  it("池子大且成功率低 → 90 - 20 - 15 = 55 天", () => {
    expect(detectExperienceTtlMs({ totalExperiences: 150, avgSuccessCount: 0.2 })).toBe(55 * DAY);
  });

  it("中等池中等成功率 → 90 - 10 + 10 = 90 天", () => {
    expect(detectExperienceTtlMs({ totalExperiences: 60, avgSuccessCount: 3 })).toBe(90 * DAY);
  });

  it("小池高成功率 → 90 + 20 = 110 天", () => {
    expect(detectExperienceTtlMs({ totalExperiences: 5, avgSuccessCount: 8 })).toBe(110 * DAY);
  });

  it("不低于下限 30 天", () => {
    const ttl = detectExperienceTtlMs({ totalExperiences: 200, avgSuccessCount: 0.1 });
    expect(ttl).toBeGreaterThanOrEqual(30 * DAY);
  });

  it("不超过上限 180 天", () => {
    const ttl = detectExperienceTtlMs({ totalExperiences: 0, avgSuccessCount: 100 });
    expect(ttl).toBeLessThanOrEqual(180 * DAY);
  });
});
