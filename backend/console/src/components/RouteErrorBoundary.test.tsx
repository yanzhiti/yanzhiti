/**
 * 行为规范（M1-W3）：RouteErrorBoundary 组件
 *
 * RouteErrorBoundary 是路由级错误边界，包裹在 App.tsx 路由元素外层，
 * 捕获子树渲染错误并显示降级 UI（antd Result + 刷新/返回按钮）。
 *
 * 与 ChunkErrorBoundary 的区别：
 * - ChunkErrorBoundary 专注于 chunk-load 错误（缓存过期/网络/部署竞态）
 * - RouteErrorBoundary 捕获所有渲染错误，提供"返回上一页"导航
 * - RouteErrorBoundary 自动使用当前路由路径作为 resetKey，导航即重置
 *
 * 规范来源：REFACTOR_INSIGHTS.md 第 89/136 行
 * "在 App.tsx 路由层包裹 <RouteErrorBoundary>"
 * "Chat/Coding/Inbox 子树加 boundary"
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithProviders } from "@/test/common_setup";
import { RouteErrorBoundary } from "./RouteErrorBoundary";

/** 在 render 阶段抛错的组件，用于触发 ErrorBoundary */
function ThrowingComponent({ message = "test render error" }: { message?: string }): never {
  throw new Error(message);
}

function NormalComponent() {
  return <div data-testid="normal">Normal content</div>;
}

describe("RouteErrorBoundary", () => {
  let originalError: typeof console.error;

  beforeEach(() => {
    // React 在 ErrorBoundary 捕获错误时会向 console.error 输出堆栈，
    // 测试中需要抑制以免污染输出
    originalError = console.error;
    console.error = vi.fn();
  });

  afterEach(() => {
    console.error = originalError;
  });

  // ── 正常渲染 ─────────────────────────────────────────────────────────

  it("renders children when no error", () => {
    renderWithProviders(
      <RouteErrorBoundary>
        <NormalComponent />
      </RouteErrorBoundary>,
    );
    expect(screen.getByTestId("normal")).toBeInTheDocument();
  });

  // ── 错误捕获 ─────────────────────────────────────────────────────────

  it("shows fallback UI when child throws", () => {
    renderWithProviders(
      <RouteErrorBoundary>
        <ThrowingComponent />
      </RouteErrorBoundary>,
    );
    expect(screen.getByText("页面出错了")).toBeInTheDocument();
  });

  it("shows fallback subtitle when child throws", () => {
    renderWithProviders(
      <RouteErrorBoundary>
        <ThrowingComponent />
      </RouteErrorBoundary>,
    );
    expect(screen.getByText("抱歉，页面发生了错误")).toBeInTheDocument();
  });

  // ── 降级 UI 按钮 ─────────────────────────────────────────────────────

  it("has reload button in fallback UI", () => {
    renderWithProviders(
      <RouteErrorBoundary>
        <ThrowingComponent />
      </RouteErrorBoundary>,
    );
    expect(screen.getByText("刷新页面")).toBeInTheDocument();
  });

  it("has go back button in fallback UI", () => {
    renderWithProviders(
      <RouteErrorBoundary>
        <ThrowingComponent />
      </RouteErrorBoundary>,
    );
    expect(screen.getByText(/返\s*回/)).toBeInTheDocument();
  });

  // ── 错误日志 ─────────────────────────────────────────────────────────

  it("logs error to console via componentDidCatch", () => {
    const spy = vi.fn();
    console.error = spy;
    renderWithProviders(
      <RouteErrorBoundary>
        <ThrowingComponent message="custom crash" />
      </RouteErrorBoundary>,
    );
    expect(spy).toHaveBeenCalled();
  });
});
