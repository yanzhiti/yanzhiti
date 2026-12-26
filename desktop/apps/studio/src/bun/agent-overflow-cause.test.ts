import { describe, expect, test } from "bun:test";
import { classifyOverflowCause } from "./agent-context-fit";

/**
 * H3（第三批 / 修 F1 缺陷）：compact.overflow 增加 cause 字段区分成因，
 * 纯增量日志、不改 fits 判定。conv29 的 134 条曾全贴「单条消息就超窗」，
 * 实际 133 条是历史累积（history 达 21 万）。
 */
describe("H3 overflow 成因分类", () => {
  test("首轮小历史 = single_message（seq58: history 9094 / fitWindow 9830）", () => {
    expect(classifyOverflowCause(9094, 9830)).toBe("single_message");
  });

  test("历史累积 = history_accumulation（seq989: history 210228 / fitWindow 9830）", () => {
    expect(classifyOverflowCause(210228, 9830)).toBe("history_accumulation");
  });

  test("边界：history ≤ fitWindow*1.5 归 single，超过归 accumulation", () => {
    expect(classifyOverflowCause(14745, 9830)).toBe("single_message"); // =1.5×
    expect(classifyOverflowCause(14746, 9830)).toBe("history_accumulation"); // >1.5×
  });

  test("fitWindow 为 0 时不除零，归 accumulation", () => {
    expect(classifyOverflowCause(9000, 0)).toBe("history_accumulation");
  });
});
