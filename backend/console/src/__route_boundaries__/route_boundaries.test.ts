/**
 * 行为规范（M1-W3）：路由级 ErrorBoundary 守门员
 *
 * 目标：MainLayout 和 AdminLayout 的子路由必须用 PageBoundary（组合
 * RouteErrorBoundary + ChunkErrorBoundary）包裹，确保单页崩溃不影响全应用。
 *
 * 规范来源：REFACTOR_INSIGHTS.md M1-W3 第 136 行 + 第六节验收 ③
 *  - "Chat/Coding/Inbox 子树加 boundary"
 *  - "ErrorBoundary 引用文件数 ≥ 6"
 *
 * 防止静默退化：任何移除 PageBoundary 包裹的操作都会让本测试失败，
 * 强制开发者在删除路由级边界前先确认影响范围。
 *
 * 与 __error_boundary_budget__/error_boundary_budget.test.ts 互补：
 *  - 后者管"全局 ErrorBoundary 引用文件数 ≥ 6"（KPI 总量）
 *  - 本测试管"MainLayout/AdminLayout 子路由是否被 PageBoundary 包裹"（结构正确性）
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const SRC_ROOT = join(__dirname, "..");

function readSrc(rel: string): string {
  return readFileSync(join(SRC_ROOT, rel), "utf-8");
}

/** 统计源码中 `<PageBoundary` 出现次数（含 JSX 标签起始） */
function countPageBoundary(src: string): number {
  return (src.match(/<PageBoundary\b/g) ?? []).length;
}

describe("M1-W3 路由级 ErrorBoundary 守门员", () => {
  it("MainLayout 的子路由均被 PageBoundary 包裹（≥ 2 处）", () => {
    const src = readSrc("layouts/MainLayout/index.tsx");
    const count = countPageBoundary(src);
    expect(
      count,
      `MainLayout 中 <PageBoundary> 出现 ${count} 次，期望 ≥ 2（/chat/* 与 /coding）`,
    ).toBeGreaterThanOrEqual(2);
  });

  it("AdminLayout 的子路由均被 PageBoundary 包裹（≥ 4 处）", () => {
    const src = readSrc("layouts/AdminLayout/index.tsx");
    const count = countPageBoundary(src);
    expect(
      count,
      `AdminLayout 中 <PageBoundary> 出现 ${count} 次，期望 ≥ 4`,
    ).toBeGreaterThanOrEqual(4);
  });

  it("MainLayout + AdminLayout 合计 PageBoundary 使用 ≥ 4 处（KPI 倍增）", () => {
    const main = readSrc("layouts/MainLayout/index.tsx");
    const admin = readSrc("layouts/AdminLayout/index.tsx");
    const mainCount = countPageBoundary(main);
    const adminCount = countPageBoundary(admin);
    const total = mainCount + adminCount;
    expect(
      total,
      `MainLayout(${mainCount}) + AdminLayout(${adminCount}) = ${total}，期望 ≥ 4`,
    ).toBeGreaterThanOrEqual(4);
  });

  it("AdminLayout 无裸 Page 组件（所有静态路由 element 应通过 PageBoundary）", () => {
    const src = readSrc("layouts/AdminLayout/index.tsx");
    // 匹配 element={<XxxComponent ...（单行）或 element={\n  <XxxComponent ...（多行）
    // 排除 element={<PageBoundary ...> 形式
    const bareRouteRegex = /element=\{\s*<(?!PageBoundary)[A-Z]\w*/g;
    const bare = src.match(bareRouteRegex) ?? [];
    expect(
      bare.length,
      `AdminLayout 中存在 ${bare.length} 处未用 PageBoundary 包裹的静态路由 element：\n${bare.join("\n")}`,
    ).toBe(0);
  });

  it("MainLayout 的 Chat/CodingPage 路由被 PageBoundary 包裹（按组件名精确校验）", () => {
    const src = readSrc("layouts/MainLayout/index.tsx");
    // DefaultRedirect 是 redirect 组件，不需要 boundary（任务规范明确）；
    // 这里只针对 Chat 与 CodingPage 两个真实 Page 组件，校验其 element 含 PageBoundary。
    for (const comp of ["Chat", "CodingPage"]) {
      // 找到 element={...<comp ...} 块：用最简正则定位 comp 出现位置，向上回溯查 PageBoundary
      const compIdx = src.indexOf(`<${comp}`);
      expect(
        compIdx,
        `MainLayout 中未找到 <${comp} /> 路由`,
      ).toBeGreaterThan(-1);
      // 回溯最近一个 element={ 边界
      const elementIdx = src.lastIndexOf("element={", compIdx);
      const blockEnd = src.indexOf("}", compIdx);
      const block = src.slice(elementIdx, blockEnd + 1);
      expect(
        block.includes("PageBoundary"),
        `MainLayout 中 <${comp} /> 所在路由未用 PageBoundary 包裹：\n${block}`,
      ).toBe(true);
    }
  });
});
