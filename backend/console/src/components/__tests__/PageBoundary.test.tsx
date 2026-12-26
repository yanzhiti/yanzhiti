/**
 * 行为规范（M1-W3）：PageBoundary 组件
 *
 * PageBoundary 是页面级统一错误边界，组合外层 RouteErrorBoundary（捕获运行时
 * 渲染错误，提供 reload/goBack）与内层 ChunkErrorBoundary（捕获懒加载 chunk
 * 网络失败，提供重试）。
 *
 * 用法：在 MainLayout/AdminLayout 的子路由上包裹：
 *   <Route path="/chat/*" element={<PageBoundary resetKey="chat"><Chat /></PageBoundary>} />
 *
 * 规范来源：REFACTOR_INSIGHTS.md M1-W3 第 136 行
 * "Chat/Coding/Inbox 子树加 boundary"
 *
 * 与 RouteErrorBoundary 的区别：PageBoundary 多包了一层 ChunkErrorBoundary，
 * 对 chunk-load 失败给出更精准的提示文案；运行时错误仍走 RouteErrorBoundary 的
 * reload/goBack UI。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithProviders } from "@/test/common_setup";
import { PageBoundary } from "../PageBoundary";
import type { ReactNode } from "react";

/** 在 render 阶段抛错的组件，用于触发 RouteErrorBoundary 降级 UI */
function ThrowingComponent({ message = "test render error" }: { message?: string }): ReactNode {
  throw new Error(message);
}

function NormalComponent() {
  return <div data-testid="normal">Normal content</div>;
}

describe("PageBoundary", () => {
  let originalError: typeof console.error;

  beforeEach(() => {
    // React ErrorBoundary 捕获错误时会向 console.error 输出堆栈，需抑制
    originalError = console.error;
    console.error = vi.fn();
  });

  afterEach(() => {
    console.error = originalError;
  });

  // ── 正常渲染 ─────────────────────────────────────────────────────────

  it("renders children when no error", () => {
    renderWithProviders(
      <PageBoundary resetKey="test">
        <NormalComponent />
      </PageBoundary>,
    );
    expect(screen.getByTestId("normal")).toBeInTheDocument();
  });

  // ── 错误捕获（RouteErrorBoundary 兜底所有渲染错误）──────────────────

  it("shows RouteErrorBoundary fallback UI when child throws", () => {
    renderWithProviders(
      <PageBoundary resetKey="test">
        <ThrowingComponent />
      </PageBoundary>,
    );
    // RouteErrorBoundary 降级 UI 文案（i18n zh.json 翻译后为 "页面出错了"）
    expect(screen.getByText("页面出错了")).toBeInTheDocument();
  });
});
