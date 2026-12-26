import { expect, test } from "bun:test";

import { islandSupportedOn } from "./island-platform";

/**
 * 灵动岛只在 Windows 提供。macOS 的窗口层级 / 光标采样链路与岛的交互模型冲突，
 * 产品上直接隐藏：不启动岛窗，也不在设置 / 托盘暴露入口。
 *
 * 未知平台按「支持」处理，避免新增平台时误伤；macOS 必须显式关掉。
 */
test("macOS 不支持灵动岛，其它平台默认支持", () => {
  expect(islandSupportedOn("darwin")).toBe(false);
  expect(islandSupportedOn("win32")).toBe(true);
  expect(islandSupportedOn("linux")).toBe(true);
  expect(islandSupportedOn(undefined)).toBe(true);
});
