import { test, expect, describe } from "bun:test";
import { shouldSplitAt, SENTENCE_END_CHARS, PAUSE_CHARS, ALL_PUNCT } from "./split-detector";

describe("split-detector", () => {
  test("句末标点总是断", () => {
    const cases = ["这是一句话。", "这是一个问题？", "这是一个感叹！", "第一项；第二项；"];
    for (const text of cases) {
      for (let i = 0; i < text.length; i++) {
        if (SENTENCE_END_CHARS.has(text[i]!)) {
          const result = shouldSplitAt(text, i, i);
          expect(result.shouldSplit).toBe(true);
        }
      }
    }
  });

  test("逗号后是连接词则不断", () => {
    const cases = [
      { text: "今天天气很好，但是明天会下雨。", pos: 6, len: 6 },
      { text: "好的，请问您还有其他问题吗？", pos: 2, len: 2 },
      { text: "好的，我现在就用中文回答您的问题。", pos: 2, len: 2 },
      { text: "好的，那我们就先讨论第一个议题。", pos: 2, len: 2 },
    ];
    for (const { text, pos, len } of cases) {
      const result = shouldSplitAt(text, pos, len);
      expect(result.shouldSplit).toBe(false);
    }
  });

  test("逗号后非连接词且长度足够则断", () => {
    const cases = [
      { text: "测试已经全部通过了，可以合并到主分支。", pos: 9, len: 9 },
      { text: "这个问题可以分为两种情况，一种是单机模式，另一种是集群模式。", pos: 12, len: 12 },
    ];
    for (const { text, pos, len } of cases) {
      const result = shouldSplitAt(text, pos, len);
      expect(result.shouldSplit).toBe(true);
    }
  });

  test("未闭合括号内不断", () => {
    const text = "这是一个例子（注意，这里有逗号），外面也有逗号。";
    for (let i = 0; i < text.length; i++) {
      if (PAUSE_CHARS.has(text[i]!) && i < 15) {
        const result = shouldSplitAt(text, i, i);
        expect(result.shouldSplit).toBe(false);
      }
    }
  });

  test("概率值在 [0,1] 范围内", () => {
    const text = "测试通过，可以合并。";
    for (let i = 0; i < text.length; i++) {
      if (ALL_PUNCT.has(text[i]!)) {
        const result = shouldSplitAt(text, i, i);
        expect(result.probability).toBeGreaterThanOrEqual(0);
        expect(result.probability).toBeLessThanOrEqual(1);
      }
    }
  });

  test("长累积片段倾向断", () => {
    const longText =
      "我们需要在保证质量的前提下尽快发布所以每个环节都要严格把控不能为了赶进度而牺牲测试，这点很重要。";
    const commaPos = longText.indexOf("，");
    const result = shouldSplitAt(longText, commaPos, commaPos);
    expect(result.shouldSplit).toBe(true);
  });
});
