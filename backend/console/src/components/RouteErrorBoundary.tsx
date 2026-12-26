import { Component } from "react";
import type { ReactNode, ErrorInfo } from "react";
import { Button, Result } from "@/components/ui";
import { useLocation, useNavigate } from "react-router-dom";
import i18n from "../i18n";

interface InnerProps {
  children: ReactNode;
  /** 当此 key 变化时清空错误状态（用于路由切换自动恢复） */
  resetKey: string;
  /** 点击"返回"按钮时调用，由外层 functional wrapper 注入 useNavigate(-1) */
  onGoBack: () => void;
}

interface State {
  hasError: boolean;
}

/**
 * 内层 class 组件：实现 ErrorBoundary 生命周期。
 *
 * 不直接使用 useNavigate/useLocation — 这些是 hooks，不能在 class 组件里用。
 * 由外层 functional wrapper (`RouteErrorBoundary`) 注入路由相关 props。
 */
class ErrorBoundaryInner extends Component<InnerProps, State> {
  state: State = { hasError: false };

  static getDerivedStateFromError(): State {
    return { hasError: true };
  }

  componentDidUpdate(prevProps: Readonly<InnerProps>) {
    // 路由切换 → resetKey 变化 → 自动清空错误，重新渲染子树
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false });
    }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("RouteErrorBoundary caught:", error, info);
  }

  render() {
    if (this.state.hasError) {
      return (
        <Result
          status="error"
          title={i18n.t("routeError.title")}
          subTitle={i18n.t("routeError.subTitle")}
          extra={[
            <Button
              key="reload"
              type="primary"
              onClick={() => window.location.reload()}
            >
              {i18n.t("routeError.reload")}
            </Button>,
            <Button key="goBack" onClick={this.props.onGoBack}>
              {i18n.t("routeError.goBack")}
            </Button>,
          ]}
          style={{ marginTop: "10vh" }}
        />
      );
    }
    return this.props.children;
  }
}

/**
 * 路由级错误边界（M1-W3）。
 *
 * 用法：在 `App.tsx` 路由元素外层包裹，捕获子树渲染错误并显示降级 UI。
 *
 * - 自动用 `useLocation().pathname` 作 resetKey，导航即重置错误状态
 * - "返回"按钮调用 `useNavigate(-1)` 回到上一页
 * - "刷新"按钮调用 `window.location.reload()` 强制重载
 *
 * 与 `ChunkErrorBoundary` 的区别：后者专注 chunk-load 错误（缓存/网络/部署竞态），
 * 本组件捕获所有渲染错误并提供导航回退能力。
 */
export function RouteErrorBoundary({ children }: { children: ReactNode }) {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <ErrorBoundaryInner
      resetKey={location.pathname}
      onGoBack={() => navigate(-1)}
    >
      {children}
    </ErrorBoundaryInner>
  );
}
