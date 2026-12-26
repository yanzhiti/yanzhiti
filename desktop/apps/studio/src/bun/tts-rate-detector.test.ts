import { test, expect, describe } from "bun:test";
import { predictTtsRate } from "./tts-rate-detector";

describe("tts-rate-detector", () => {
  test("队列积压时加速", () => {
    const result = predictTtsRate("好的。", 5, 1);
    expect(result.rateClass).toBe(2);
    expect(result.ratePercent).toBe("+20%");
  });

  test("队列空+短句时减速", () => {
    const result = predictTtsRate("好的。", 0, 1);
    expect(result.rateClass).toBe(0);
    expect(result.ratePercent).toBe("-10%");
  });

  test("中等长度+队列浅时正常", () => {
    const result = predictTtsRate("测试已经全部通过了，可以合并到主分支。", 1, 3);
    expect(result.rateClass).toBe(1);
    expect(result.ratePercent).toBe("+0%");
  });

  test("长句+队列深时加速", () => {
    const longText =
      "这个功能分为三个阶段，第一阶段是数据收集，第二阶段是模型训练，第三阶段是部署上线。";
    const result = predictTtsRate(longText, 3, 5);
    expect(result.rateClass).toBe(2);
  });

  test("极短句+队列空时减速", () => {
    const result = predictTtsRate("是的。", 0, 1);
    expect(result.rateClass).toBe(0);
  });

  test("短句+队列深时加速", () => {
    const result = predictTtsRate("好的。", 3, 1);
    expect(result.rateClass).toBe(2);
  });

  test("ratePercent 格式正确", () => {
    for (let q = 0; q <= 5; q++) {
      const result = predictTtsRate("测试文本。", q, 1);
      expect(["-10%", "+0%", "+20%"]).toContain(result.ratePercent);
    }
  });
});
