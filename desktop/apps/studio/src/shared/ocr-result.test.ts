import { describe, expect, test } from "bun:test";

import { ocrFatalError } from "./ocr-result";

describe("ocrFatalError — 多页 OCR 整篇失败判定", () => {
  test("首页成功、后续页失败 → 不抛，保留已识别结果", () => {
    expect(ocrFatalError([{ text: "第一页正文" }, { text: "", error: "第 2 页 HTTP 500" }])).toBeNull();
  });

  test("中间页失败不影响其它成功页", () => {
    expect(
      ocrFatalError([{ text: "甲" }, { text: "", error: "识别失败" }, { text: "丙" }]),
    ).toBeNull();
  });

  test("所有页都失败 → 报第一页的真实错误", () => {
    expect(ocrFatalError([{ text: "", error: "首页失败" }, { text: "", error: "次页失败" }])).toBe("首页失败");
  });

  test("成功但全空文本 → 识别结果为空", () => {
    expect(ocrFatalError([{ text: "   " }, { text: "" }])).toBe("识别结果为空");
  });

  test("空数组 → 识别结果为空", () => {
    expect(ocrFatalError([])).toBe("识别结果为空");
  });
});
