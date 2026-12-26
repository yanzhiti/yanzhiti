import { describe, expect, test } from "bun:test";
import {
  detectHallucination,
  extractHallucinationFeatures,
  HALLUCINATION_MODEL_META,
} from "./hallucination-detector";

const HALLUCINATIONS = [
  "字幕制作",
  "字幕製作",
  "Thank you for watching",
  "Please subscribe",
  "[BLANK_AUDIO]",
  "[MUSIC]",
  "[silence]",
  "(upbeat music)",
  "I'm sorry, but",
  "The following is",
  "你说的对",
  "好的，我是",
  "so thank you",
  "字幕组製作",
  "thanks for watching guys",
  "[music playing]",
  "[ Silence ]",
  "I am sorry but",
  "the following content is",
  "好的 我是",
  "please sub and like",
  "字幕制作\n字幕制作\n字幕制作",
  "[BLANK_AUDIO]\n[BLANK_AUDIO]",
];

const NORMALS = [
  "你好，今天天气真好",
  "Hello, how are you today?",
  "我想订一张去北京的机票",
  "会议将在下午三点开始",
  "The meeting will start at 3 PM",
  "请把这份文件翻译成英文",
  "这个算法的时间复杂度是 O(n log n)",
  "如果你有任何问题，请随时联系我",
  "I'm sorry to hear that, please take care",
  "The following steps are needed to complete the setup",
  "Thank you for your help, I really appreciate it",
  "好的，我明白了，马上处理",
  "你说得对，我们应该这样做",
];

describe("hallucination-detector", () => {
  test("模型元信息完整", () => {
    expect(HALLUCINATION_MODEL_META.modelType).toBe("logistic_regression");
    expect(HALLUCINATION_MODEL_META.features).toHaveLength(12);
    expect(HALLUCINATION_MODEL_META.testAccuracy).toBeGreaterThan(0.95);
  });

  test("空文本判为幻觉", () => {
    expect(detectHallucination("").isHallucination).toBe(true);
    expect(detectHallucination("   ").isHallucination).toBe(true);
  });

  test("已知幻觉样本被检测", () => {
    let correct = 0;
    for (const t of HALLUCINATIONS) if (detectHallucination(t).isHallucination) correct++;
    expect(correct).toBeGreaterThanOrEqual(HALLUCINATIONS.length - 2);
  });

  test("正常转写不误判", () => {
    let fp = 0;
    for (const t of NORMALS) if (detectHallucination(t).isHallucination) fp++;
    expect(fp).toBeLessThanOrEqual(2);
  });

  test("泛化：变体幻觉被检测", () => {
    const variants = [
      "字幕组製作",
      "THANK YOU FOR WATCHING",
      "thanks for watching guys",
      "[music playing]",
      "[ Silence ]",
      "I am sorry but",
      "the following content is",
      "好的 我是",
      "please sub and like",
    ];
    for (const t of variants) {
      expect(detectHallucination(t).isHallucination).toBe(true);
    }
  });

  test("特征数组长度 12 且非 NaN", () => {
    const feats = extractHallucinationFeatures("Hello world 你好世界");
    expect(feats).toHaveLength(12);
    for (let i = 0; i < 12; i++) expect(Number.isFinite(feats[i])).toBe(true);
  });

  test("概率在 [0,1]", () => {
    for (const t of [...HALLUCINATIONS.slice(0, 5), ...NORMALS.slice(0, 5)]) {
      const r = detectHallucination(t);
      expect(r.probability).toBeGreaterThanOrEqual(0);
      expect(r.probability).toBeLessThanOrEqual(1);
    }
  });
});
