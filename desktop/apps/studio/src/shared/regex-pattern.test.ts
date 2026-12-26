import { describe, expect, test } from "bun:test";
import { compileWithInlineFlags, normalizeInlineRegexFlags } from "./regex-pattern";

describe("内联 flag 正则归一化", () => {
  test("(?i) 转为 i flag", () => {
    const re = compileWithInlineFlags("(?i)joycode")!;
    expect(re).not.toBeNull();
    expect(re.test("JoyCode Bridge")).toBe(true);
    expect(re.test("nothing here")).toBe(false);
  });

  test("多个内联 flag 合并并去重", () => {
    expect(normalizeInlineRegexFlags("(?i)(?m)^(?i)error", "i")).toEqual({
      source: "^error",
      flags: "im",
    });
  });

  test("保留 baseFlags 中 JS 支持的其它 flag", () => {
    const spec = normalizeInlineRegexFlags("(?s)foo.*bar", "u")!;
    expect(spec.flags).toBe("us");
    expect(new RegExp(spec.source, spec.flags).test("foo\nbar")).toBe(true);
  });

  test("真正非法的模式仍返回 null", () => {
    expect(compileWithInlineFlags("([unclosed")).toBeNull();
    expect(compileWithInlineFlags("(?P<n>python-style)")).toBeNull();
  });

  test("无内联 flag 时原样返回", () => {
    expect(normalizeInlineRegexFlags("error|warn")).toEqual({ source: "error|warn", flags: "" });
  });
});
