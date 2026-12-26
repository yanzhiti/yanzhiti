import { describe, expect, it } from "bun:test";
import { getExperiencePoolParams } from "./experience-pool-params-detector";

describe("experience-pool-params-detector", () => {
  it("默认参数（空池）", () => {
    const p = getExperiencePoolParams(0, 0);
    expect(p.maxInject).toBe(2);
    expect(p.maxStrategyChars).toBe(200);
  });

  it("池小(<5)→注入2条+策略长", () => {
    const p = getExperiencePoolParams(3, 1);
    expect(p.maxInject).toBe(2);
    expect(p.maxStrategyChars).toBe(200);
  });

  it("池中(6-20)→默认3条+150字符", () => {
    const p = getExperiencePoolParams(10, 3);
    expect(p.maxInject).toBe(3);
    expect(p.maxStrategyChars).toBe(150);
  });

  it("池中大(21-50)→注入4条+120字符", () => {
    const p = getExperiencePoolParams(30, 3);
    expect(p.maxInject).toBe(4);
    expect(p.maxStrategyChars).toBe(120);
  });

  it("池大(>50)→注入5条+100字符", () => {
    const p = getExperiencePoolParams(100, 3);
    expect(p.maxInject).toBe(5);
    expect(p.maxStrategyChars).toBe(100);
  });

  it("高平均成功次数(>5)→多注入1条", () => {
    const p = getExperiencePoolParams(10, 8);
    expect(p.maxInject).toBe(4);
    expect(p.maxStrategyChars).toBe(150);
  });

  it("高平均成功次数不超上限5", () => {
    const p = getExperiencePoolParams(100, 10);
    expect(p.maxInject).toBe(5);
    expect(p.maxStrategyChars).toBe(100);
  });

  it("低平均成功次数(<2)且池非空→少注入1条", () => {
    const p = getExperiencePoolParams(10, 1);
    expect(p.maxInject).toBe(2);
    expect(p.maxStrategyChars).toBe(150);
  });

  it("低平均成功次数但池小(<5)→不减", () => {
    const p = getExperiencePoolParams(3, 0.5);
    expect(p.maxInject).toBe(2);
    expect(p.maxStrategyChars).toBe(200);
  });

  it("低平均成功次数不破下限2", () => {
    const p = getExperiencePoolParams(30, 0.5);
    expect(p.maxInject).toBe(3);
    expect(p.maxStrategyChars).toBe(120);
  });
});
