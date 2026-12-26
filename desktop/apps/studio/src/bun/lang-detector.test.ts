import { test, expect, describe } from "bun:test";
import { detectChinese } from "./lang-detector";

describe("lang-detector", () => {
  test("纯中文判中文", () => {
    const texts = [
      "今天天气很好，我们去公园散步吧。",
      "好的，我现在就用中文回答您的问题。",
      "测试已经全部通过了，可以合并到主分支。",
      "好的",
      "是的，没错",
    ];
    for (const text of texts) {
      expect(detectChinese(text).isChinese).toBe(true);
    }
  });

  test("纯英文判非中文", () => {
    const texts = [
      "The weather is nice today.",
      "OK, I will now answer in English.",
      "Hello, how are you?",
      "OK",
      "Yes, exactly",
    ];
    for (const text of texts) {
      expect(detectChinese(text).isChinese).toBe(false);
    }
  });

  test("中文为主的混合文本判中文", () => {
    const texts = [
      "OK 我现在用中文回答您的问题。",
      "好的，the result is good 所以我们继续。",
      "是的，test passed 了，可以合并。",
      "这个 bug 已经 fix 了，请 verify 一下。",
    ];
    for (const text of texts) {
      expect(detectChinese(text).isChinese).toBe(true);
    }
  });

  test("英文为主的混合文本判非中文", () => {
    const texts = [
      "OK I will now answer in English.",
      "Sure, 结果 is good so we continue.",
      "Hello, 我需要 help with something.",
    ];
    for (const text of texts) {
      expect(detectChinese(text).isChinese).toBe(false);
    }
  });

  test("原正则误判的用例", () => {
    expect(detectChinese("OK 我现在用中文回答您的问题。").isChinese).toBe(true);
    expect(detectChinese("好的，the result is good 所以我们继续。").isChinese).toBe(true);
    expect(detectChinese("是的，test passed 了，可以合并。").isChinese).toBe(true);
  });

  test("边界用例", () => {
    expect(detectChinese("").isChinese).toBe(false);
    expect(detectChinese("   ").isChinese).toBe(false);
    expect(detectChinese("12345").isChinese).toBe(false);
    expect(detectChinese("。。。").isChinese).toBe(false);
  });

  test("概率值在 [0,1] 范围内", () => {
    const texts = ["好的", "Hello", "OK 我明白", "123"];
    for (const text of texts) {
      const result = detectChinese(text);
      expect(result.probability).toBeGreaterThanOrEqual(0);
      expect(result.probability).toBeLessThanOrEqual(1);
    }
  });
});
