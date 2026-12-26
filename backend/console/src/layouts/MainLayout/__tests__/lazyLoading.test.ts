/**
 * 行为规范：MainLayout 懒加载治理
 *
 * 目标：将 MainLayout 中直接 import 的 Chat 和 CodingPage 改为
 * 通过 `lazyWithRetry` 懒加载，减少首屏 bundle 体积。
 *
 * 守门员测试：通过源码静态分析验证
 * 1. Chat 和 CodingPage 使用 lazyWithRetry 加载
 * 2. 不再直接 import 这两个页面的默认导出
 * 3. 使用 Suspense 包裹（lazy 组件必须置于 Suspense 内）
 *
 * 防止静默退化：任何回归到直接 import 的改动都会让本测试失败。
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const MAIN_LAYOUT_PATH = join(__dirname, "..", "index.tsx");
const source = readFileSync(MAIN_LAYOUT_PATH, "utf-8");

describe("MainLayout lazy loading", () => {
  it("使用 lazyWithRetry 加载 Chat", () => {
    expect(source).toMatch(/lazyWithRetry\(\(\) => import\(["'`].*pages\/Chat/);
  });

  it("使用 lazyWithRetry 加载 CodingPage", () => {
    expect(source).toMatch(/lazyWithRetry\(\(\) => import\(["'`].*pages\/Coding/);
  });

  it("包含 Suspense 包裹", () => {
    expect(source).toMatch(/Suspense/);
  });

  it("不直接 import Chat 默认导出", () => {
    expect(source).not.toMatch(
      /^import\s+Chat\s+from\s+["'`].*pages\/Chat["'`]/m,
    );
  });

  it("不直接 import CodingPage 默认导出", () => {
    expect(source).not.toMatch(
      /^import\s+CodingPage\s+from\s+["'`].*pages\/Coding["'`]/m,
    );
  });
});
