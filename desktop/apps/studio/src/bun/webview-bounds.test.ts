import { describe, expect, test } from "bun:test";

import {
  expectedCssViewport,
  framesEqual,
  isMinimizedFrame,
  maximizedTargetFrame,
  shouldResyncContentBounds,
  shouldResyncWebviewBounds,
  type FrameInsets,
} from "./webview-bounds";

const F = (x = 0, y = 0, width = 1920, height = 1032) => ({ x, y, width, height });

describe("isMinimizedFrame", () => {
  test("正常帧不是最小化", () => {
    expect(isMinimizedFrame(F(0, 0))).toBe(false);
    expect(isMinimizedFrame(F(120, 120, 900, 700))).toBe(false);
  });

  test("Windows 最小化坐标（-32000）识别为最小化", () => {
    expect(isMinimizedFrame(F(-32000, -32000, 160, 28))).toBe(true);
    expect(isMinimizedFrame(F(-32000, 0, 900, 700))).toBe(true);
    expect(isMinimizedFrame(F(0, -32000, 900, 700))).toBe(true);
  });
});

describe("framesEqual", () => {
  test("四字段全等才相等", () => {
    expect(framesEqual(F(), F())).toBe(true);
    expect(framesEqual(F(0, 0, 1920, 1032), F(0, 0, 1920, 1031))).toBe(false);
    expect(framesEqual(F(0, 0, 1920, 1032), F(1, 0, 1920, 1032))).toBe(false);
    expect(framesEqual(F(0, 0, 1920, 1032), F(0, 1, 1920, 1032))).toBe(false);
  });
});

describe("shouldResyncWebviewBounds", () => {
  test("首轮（last=null）只记录不同步", () => {
    expect(shouldResyncWebviewBounds(null, F())).toBe(false);
  });

  test("帧未变化不同步（含从非 null 到相等）", () => {
    expect(shouldResyncWebviewBounds(F(), F())).toBe(false);
  });

  test("几何任一字段变化就同步", () => {
    expect(shouldResyncWebviewBounds(F(0, 0, 1920, 1032), F(0, 0, 1920, 950))).toBe(true);
    expect(shouldResyncWebviewBounds(F(0, 0, 900, 700), F(0, 0, 1920, 1032))).toBe(true);
    expect(shouldResyncWebviewBounds(F(200, 200, 900, 700), F(0, 0, 900, 700))).toBe(true);
  });

  test("最小化状态下不触发同步", () => {
    expect(shouldResyncWebviewBounds(F(), F(-32000, -32000, 160, 28))).toBe(false);
  });

  test("从最小化还原（last 是最小化坐标）触发同步", () => {
    expect(shouldResyncWebviewBounds(F(-32000, -32000, 160, 28), F())).toBe(true);
  });
});

describe("maximizedTargetFrame", () => {
  const INS_8: FrameInsets = { left: 8, top: 0, right: 8, bottom: 8 };

  test("工作区按边框外扩，客户区恰好铺满工作区", () => {
    // 工作区 1920×1032，hiddenInset 窗口边框：左 8 / 右 8 / 底 8 / 顶 0
    const t = maximizedTargetFrame(F(0, 0, 1920, 1032), INS_8);
    expect(t).toEqual({ x: -8, y: 0, width: 1936, height: 1040 });
    // 客户区 = 目标帧 - 边框 == 工作区
    expect(t.x + INS_8.left).toBe(0);
    expect(t.y + INS_8.top).toBe(0);
    expect(t.x + t.width - INS_8.right).toBe(1920);
    expect(t.y + t.height - INS_8.bottom).toBe(1032);
  });

  test("工作区不在原点（多显示器负坐标）同样成立", () => {
    const area = F(-1920, 0, 2560, 1400);
    const t = maximizedTargetFrame(area, INS_8);
    expect(t).toEqual({ x: -1928, y: 0, width: 2576, height: 1408 });
  });

  test("insets 为 null 降级回「帧 = 工作区」旧行为", () => {
    expect(maximizedTargetFrame(F(0, 0, 1920, 1032), null)).toEqual(F(0, 0, 1920, 1032));
  });

  test("非法 insets（负值 / 非有限值 / 超大值）降级回旧行为", () => {
    expect(maximizedTargetFrame(F(), { left: -1, top: 0, right: 8, bottom: 8 })).toEqual(F());
    expect(maximizedTargetFrame(F(), { left: NaN, top: 0, right: 8, bottom: 8 })).toEqual(F());
    expect(maximizedTargetFrame(F(), { left: 100, top: 0, right: 8, bottom: 8 })).toEqual(F());
  });

  test("边框全 0（Linux/macOS 或度量退化）目标帧等于工作区", () => {
    expect(
      maximizedTargetFrame(F(0, 0, 1920, 1032), { left: 0, top: 0, right: 0, bottom: 0 }),
    ).toEqual(F(0, 0, 1920, 1032));
  });
});

describe("shouldResyncContentBounds", () => {
  const PANEL = { width: 440, height: 240 };
  const aligned = { innerW: 440, innerH: 240, stageW: 440, stageH: 240 };

  test("视口与舞台都对齐时不重发", () => {
    expect(shouldResyncContentBounds(aligned, PANEL)).toBe(false);
  });

  test("容差内的取整误差不重发", () => {
    expect(
      shouldResyncContentBounds({ innerW: 438, innerH: 239, stageW: 440, stageH: 240 }, PANEL),
    ).toBe(false);
  });

  test("实机故障：窗口放大到 440×240，页面视口仍停在收起态 176×32", () => {
    expect(
      shouldResyncContentBounds({ innerW: 176, innerH: 32, stageW: 176, stageH: 32 }, PANEL),
    ).toBe(true);
  });

  test("仅舞台矩形落后也要重发（clip-path / 布局视口没铺满）", () => {
    expect(
      shouldResyncContentBounds({ innerW: 440, innerH: 240, stageW: 176, stageH: 32 }, PANEL),
    ).toBe(true);
  });

  test("上报不可信（0 / NaN / 负数）时不误判、不触发重发洪流", () => {
    expect(shouldResyncContentBounds({ innerW: 0, innerH: 0, stageW: 0, stageH: 0 }, PANEL)).toBe(
      false,
    );
    expect(
      shouldResyncContentBounds({ innerW: NaN, innerH: 240, stageW: 440, stageH: 240 }, PANEL),
    ).toBe(false);
    expect(shouldResyncContentBounds(aligned, { width: 0, height: 0 })).toBe(false);
  });
});

describe("expectedCssViewport", () => {
  // 2026-11-19 用户日志的实机数字：210% 缩放屏，ElectroBun scaleFactor 取整为 2、
  // Chromium dpr = 2.0999，页面视口恒等于逻辑帧 × 2/2.1 —— 不换算的话对账永不收敛。
  test("210% 缩放屏：收起态 176×32 → 页面实际 168×30", () => {
    expect(expectedCssViewport({ width: 176, height: 32 }, 2, 2.0999999046325684)).toEqual({
      width: 168,
      height: 30,
    });
  });

  test("210% 缩放屏：展开态 440×240 → 页面实际 419×229", () => {
    expect(expectedCssViewport({ width: 440, height: 240 }, 2, 2.0999999046325684)).toEqual({
      width: 419,
      height: 229,
    });
  });

  test("换算后实机心跳值判定为对齐（不再每轮触发重发）", () => {
    const expected = expectedCssViewport({ width: 176, height: 32 }, 2, 2.0999999046325684);
    expect(
      shouldResyncContentBounds({ innerW: 168, innerH: 31, stageW: 168, stageH: 31 }, expected),
    ).toBe(false);
    const expanded = expectedCssViewport({ width: 440, height: 240 }, 2, 2.0999999046325684);
    expect(
      shouldResyncContentBounds({ innerW: 420, innerH: 229, stageW: 420, stageH: 229 }, expanded),
    ).toBe(false);
  });

  test("内容层真的停在旧尺寸仍然要重发（门禁的本职不失守）", () => {
    const expanded = expectedCssViewport({ width: 440, height: 240 }, 2, 2.0999999046325684);
    expect(
      shouldResyncContentBounds({ innerW: 168, innerH: 31, stageW: 168, stageH: 31 }, expanded),
    ).toBe(true);
  });

  test("scaleFactor === dpr（整数缩放屏）比值 1，等于旧行为", () => {
    expect(expectedCssViewport({ width: 176, height: 32 }, 2, 2)).toEqual({
      width: 176,
      height: 32,
    });
    expect(expectedCssViewport({ width: 440, height: 240 }, 1.5, 1.5)).toEqual({
      width: 440,
      height: 240,
    });
  });

  test("dpr / scaleFactor 非法时退回比值 1（不把门禁变成误报源）", () => {
    expect(expectedCssViewport({ width: 176, height: 32 }, 2, 0)).toEqual({
      width: 176,
      height: 32,
    });
    expect(expectedCssViewport({ width: 176, height: 32 }, 2, NaN)).toEqual({
      width: 176,
      height: 32,
    });
    expect(expectedCssViewport({ width: 176, height: 32 }, 0, 2.1)).toEqual({
      width: 176,
      height: 32,
    });
    expect(expectedCssViewport({ width: 176, height: 32 }, NaN, NaN)).toEqual({
      width: 176,
      height: 32,
    });
  });
});
