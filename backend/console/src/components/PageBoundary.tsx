import type { ReactNode } from "react";
import { ChunkErrorBoundary } from "./ChunkErrorBoundary";
import { RouteErrorBoundary } from "./RouteErrorBoundary";

interface PageBoundaryProps {
  /** ChunkErrorBoundary 用，标识路由名（用于 chunk-load 失败时显示精准提示） */
  resetKey: string;
  children: ReactNode;
}

/**
 * 页面级统一边界（M1-W3）。
 *
 * - 外层 {@link RouteErrorBoundary}：捕获运行时渲染错误，提供 reload / goBack
 *   降级 UI；路由切换时自动 reset 错误状态。
 * - 内层 {@link ChunkErrorBoundary}：捕获懒加载 chunk 网络失败（缓存过期 /
 *   部署竞态 / 断网），提供"刷新"按钮与 chunk 专属文案。
 *
 * 用法：
 *
 * ```tsx
 * <Route
 *   path="/chat/*"
 *   element={
 *     <PageBoundary resetKey="chat">
 *       <Chat />
 *     </PageBoundary>
 *   }
 * />
 * ```
 *
 * 规范来源：REFACTOR_INSIGHTS.md M1-W3 第 136 行
 * "Chat/Coding/Inbox 子树加 boundary"
 */
export function PageBoundary({ resetKey, children }: PageBoundaryProps) {
  return (
    <RouteErrorBoundary>
      <ChunkErrorBoundary resetKey={resetKey}>{children}</ChunkErrorBoundary>
    </RouteErrorBoundary>
  );
}
