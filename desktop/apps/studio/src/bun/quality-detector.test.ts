import { describe, expect, test } from "bun:test";
import { assessQuality, extractQualityFeatures, QUALITY_MODEL_META } from "./quality-detector";

const NORMAL_PAIRS: Array<[string, string]> = [
  ["你好世界", "Hello world"],
  ["项目预算是50万元", "The project budget is 500,000 yuan"],
  ["Hello how are you", "你好，你好吗"],
  ["这个算法的时间复杂度是 O(n log n)", "The time complexity is O(n log n)"],
  ["如果延迟超过100毫秒就触发告警", "Trigger alert if delay exceeds 100 ms"],
];

const BAD_PAIRS: Array<[string, string]> = [
  ["你好世界", "Hello world Hello world Hello world"],
  ["项目预算是50万元", "The project budget is yuan"],
  ["Hello how are you", "你好你好你好你好"],
  [
    "会议将在下午三点开始",
    "The meeting will start at 3 PM The meeting will start at 3 PM The meeting will start at 3 PM",
  ],
  ["你好", "你好你好你好你好你好"],
];

describe("quality-detector", () => {
  test("模型元信息完整", () => {
    expect(QUALITY_MODEL_META.modelType).toBe("logistic_regression");
    expect(QUALITY_MODEL_META.testAccuracy).toBeGreaterThan(0.8);
  });

  test("空文本判为质量差", () => {
    expect(assessQuality("", "x").isPoorQuality).toBe(true);
    expect(assessQuality("x", "").isPoorQuality).toBe(true);
  });

  test("正常翻译不误判", () => {
    let fp = 0;
    for (const [s, t] of NORMAL_PAIRS) if (assessQuality(s, t).isPoorQuality) fp++;
    expect(fp).toBeLessThanOrEqual(1);
  });

  test("质量差翻译被检测", () => {
    let correct = 0;
    for (const [s, t] of BAD_PAIRS) if (assessQuality(s, t).isPoorQuality) correct++;
    expect(correct).toBeGreaterThanOrEqual(BAD_PAIRS.length - 1);
  });

  test("特征数组长度 8 且非 NaN", () => {
    const feats = extractQualityFeatures("你好世界", "Hello world");
    expect(feats).toHaveLength(8);
    for (let i = 0; i < 8; i++) expect(Number.isFinite(feats[i])).toBe(true);
  });

  test("概率在 [0,1]", () => {
    for (const [s, t] of [...NORMAL_PAIRS, ...BAD_PAIRS]) {
      const r = assessQuality(s, t);
      expect(r.probability).toBeGreaterThanOrEqual(0);
      expect(r.probability).toBeLessThanOrEqual(1);
    }
  });
});
