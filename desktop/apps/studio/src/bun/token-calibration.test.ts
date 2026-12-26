import { beforeEach, describe, expect, test } from "bun:test";

import { getTokenCalibrationRatio, recordTokenCalibration } from "./token-calibration";
import { getSetting, updateSettings } from "./db/settings";

/** 直接落一个原始 JSON（模拟跨进程写入 / 手工编辑后的任意状态）。 */
function seedRaw(raw: string) {
  updateSettings({ TOKEN_CALIBRATION: raw });
}

beforeEach(() => {
  updateSettings({ TOKEN_CALIBRATION: "" });
});

describe("recordTokenCalibration", () => {
  test("首次样本：ratio = 实测 / 估算", () => {
    recordTokenCalibration("qwen4-14b", 100, 62);
    expect(getTokenCalibrationRatio("qwen4-14b")).toBe(0.62);
  });

  test("多次样本滚动平均，收敛到稳定值", () => {
    recordTokenCalibration("m", 100, 60);
    recordTokenCalibration("m", 100, 70);
    expect(getTokenCalibrationRatio("m")).toBeCloseTo(0.65, 4);
    recordTokenCalibration("m", 100, 65);
    expect(getTokenCalibrationRatio("m")).toBeCloseTo(0.65, 4);
  });

  test("估算太小的样本丢弃：几十 token 的比值噪声比信号大", () => {
    recordTokenCalibration("m", 10, 9);
    expect(getTokenCalibrationRatio("m")).toBe(1);
  });

  test("离谱比值丢弃：半截回答 / 网关回错 usage 不能污染系数", () => {
    recordTokenCalibration("m", 100, 5); // 0.05
    recordTokenCalibration("m", 100, 900); // 9
    expect(getTokenCalibrationRatio("m")).toBe(1);
  });

  test("模型名归一化：大小写与首尾空白不影响命中", () => {
    recordTokenCalibration("  DeepSeek-V4 ", 100, 55);
    expect(getTokenCalibrationRatio("deepseek-v4")).toBe(0.55);
  });

  test("不同模型互不干扰", () => {
    recordTokenCalibration("a", 100, 60);
    recordTokenCalibration("b", 100, 95);
    expect(getTokenCalibrationRatio("a")).toBe(0.6);
    expect(getTokenCalibrationRatio("b")).toBe(0.95);
  });

  test("持久化：落库后重新读取（settings 表往返）", () => {
    recordTokenCalibration("persisted", 200, 130);
    const raw = getSetting("TOKEN_CALIBRATION");
    expect(raw).toContain("persisted");
    seedRaw(raw); // 模拟下一次进程启动：同一份 JSON 被原样读回
    expect(getTokenCalibrationRatio("persisted")).toBe(0.65);
  });

  test("坏输入一律当作没有校准", () => {
    seedRaw("not json");
    expect(getTokenCalibrationRatio("m")).toBe(1);
    seedRaw('{"m": "不是对象"}');
    expect(getTokenCalibrationRatio("m")).toBe(1);
    seedRaw('{"m": {"ratio": "x", "samples": 1}}');
    expect(getTokenCalibrationRatio("m")).toBe(1);
    seedRaw("[]");
    expect(getTokenCalibrationRatio("m")).toBe(1);
  });

  test("空模型名与非有限数拒绝", () => {
    recordTokenCalibration("", 100, 60);
    recordTokenCalibration(null, 100, 60);
    recordTokenCalibration("m", Number.NaN, 60);
    expect(getTokenCalibrationRatio("m")).toBe(1);
    expect(getTokenCalibrationRatio(null)).toBe(1);
    expect(getTokenCalibrationRatio(undefined)).toBe(1);
  });
});
