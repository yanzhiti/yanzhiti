import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

/**
 * 虚拟化 CSS 契约测试
 *
 * 行为规范：
 * 1. 离屏的 .yanzhiti-bubble 元素必须通过 content-visibility: auto 跳过渲染/布局/绘制
 * 2. 必须提供 contain-intrinsic-size 以避免离屏元素高度坍缩为 0
 * 3. contain-intrinsic-size 必须使用 `auto <px>` 形式：auto 记住上次渲染高度，<px> 为未渲染过的元素提供估算
 * 4. 估算高度必须为正数（>0），否则滚动条会异常
 *
 * 这些规则注入到全局 layout.css 中，由 App.tsx 导入。
 */
const LAYOUT_CSS_PATH = resolve(__dirname, "layout.css");
const LAYOUT_CSS = readFileSync(LAYOUT_CSS_PATH, "utf-8");

describe("chat virtualization CSS (content-visibility)", () => {
  it("layout.css 对 .yanzhiti-bubble 启用 content-visibility: auto", () => {
    // 正向测试：规则存在且启用 auto
    // 匹配 .yanzhiti-bubble 选择器块内包含 content-visibility: auto
    const blockRegex = /\.yanzhiti-bubble\s*\{[^}]*content-visibility\s*:\s*auto[^}]*\}/s;
    expect(blockRegex.test(LAYOUT_CSS)).toBe(true);
  });

  it("layout.css 为 .yanzhiti-bubble 提供 contain-intrinsic-size", () => {
    // 边界测试：离屏元素必须有估算高度，否则高度坍缩导致滚动条异常
    const blockRegex = /\.yanzhiti-bubble\s*\{[^}]*contain-intrinsic-size\s*:[^;]+;[^}]*\}/s;
    expect(blockRegex.test(LAYOUT_CSS)).toBe(true);
  });

  it("contain-intrinsic-size 使用 auto 关键字 + 正数像素值", () => {
    // 异常测试：必须为 `auto <Npx>` 形式，N 必须 > 0
    const match = LAYOUT_CSS.match(
      /\.yanzhiti-bubble\s*\{[^}]*contain-intrinsic-size\s*:\s*auto\s+(\d+)px[^}]*\}/s,
    );
    expect(match).not.toBeNull();
    const pxValue = parseInt(match![1], 10);
    expect(pxValue).toBeGreaterThan(0);
  });
});
