import { APP_DISPLAY_NAME } from "../shared/brand";

/**
 * 窗口标题 / 应用菜单 / 日志里用的产品名。
 *
 * 单一来源在 `shared/brand.ts`（前端也要用同一个名字，而前端不能 import bun/）。
 */
export const APP_NAME = APP_DISPLAY_NAME;
