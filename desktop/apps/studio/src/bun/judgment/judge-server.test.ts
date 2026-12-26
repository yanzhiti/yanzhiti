import { describe, test, expect } from "bun:test";
import {
  isJudgeAvailable,
  getJudgeModel,
  getJudgePort,
  resolveJudgeMaxTokens,
  JUDGE_DEFAULT_MAX_TOKENS,
} from "./judge-server";
import { DEFAULT_JUDGE_MODEL } from "../../shared/engines";

describe("B4-T3 judge-server", () => {
  test("判断模型默认 Qwen2.5-1.5B", () => {
    expect(getJudgeModel()).toBe(DEFAULT_JUDGE_MODEL);
    expect(DEFAULT_JUDGE_MODEL).toBe("Qwen2.5-1.5B");
  });

  test("测试环境判断模型不可用", () => {
    expect(isJudgeAvailable()).toBe(false);
  });

  test("端口默认 0（未启动）", () => {
    expect(getJudgePort()).toBe("0");
  });

  test("默认输出预算从 64 提升到 256（JSON 分布不再被截断）", () => {
    expect(JUDGE_DEFAULT_MAX_TOKENS).toBe(256);
    expect(resolveJudgeMaxTokens(undefined)).toBe(256);
  });

  test("显式传入的合法预算优先", () => {
    expect(resolveJudgeMaxTokens(512)).toBe(512);
    expect(resolveJudgeMaxTokens(64)).toBe(64);
  });

  test("非法预算回落到默认值", () => {
    expect(resolveJudgeMaxTokens(0)).toBe(256);
    expect(resolveJudgeMaxTokens(-1)).toBe(256);
    expect(resolveJudgeMaxTokens(NaN)).toBe(256);
  });
});
