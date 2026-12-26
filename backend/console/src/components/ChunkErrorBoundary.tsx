import { Component } from "react";
import type { ReactNode, ErrorInfo } from "react";
import { Button, Result } from "@/components/ui";
import i18n from "../i18n";

interface Props {
  children: ReactNode;
  /** When this key changes the error state is automatically cleared. */
  resetKey?: string;
}

interface State {
  hasError: boolean;
  isChunkError: boolean;
}

/** Heuristic: does this look like a failed dynamic import? */
function isChunkLoadError(error: unknown): boolean {
  if (!(error instanceof Error)) return false;
  const msg = error.message.toLowerCase();
  return (
    msg.includes("loading chunk") ||
    msg.includes("loading css chunk") ||
    msg.includes("dynamically imported module") ||
    msg.includes("failed to fetch") ||
    error.name === "ChunkLoadError"
  );
}

/**
 * Error boundary that wraps lazily-loaded route chunks.
 *
 * - **Chunk-load errors** (stale cache, network, deploy race) get a targeted
 *   message suggesting the user reload.
 * - **Other render errors** (runtime bugs) are re-thrown so the outer
 *   `RouteErrorBoundary` (e.g. via `PageBoundary`) can catch them and
 *   provide reload / goBack fallback UI.
 *
 * Pass a `resetKey` derived from the current route so the boundary
 * automatically recovers when the user navigates to a different page.
 */
export class ChunkErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false, isChunkError: false };

  static getDerivedStateFromError(error: unknown): State {
    // ChunkErrorBoundary 专注 chunk-load 错误（缓存/网络/部署竞态）；
    // 非 chunk 错误（运行时 bug）重新 throw，让外层 RouteErrorBoundary 捕获
    // 并提供 reload / goBack 降级 UI（M1-W3 PageBoundary 设计）
    if (!isChunkLoadError(error)) {
      throw error;
    }
    return { hasError: true, isChunkError: true };
  }

  componentDidUpdate(prevProps: Readonly<Props>) {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false, isChunkError: false });
    }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    const label = isChunkLoadError(error) ? "Chunk load error" : "Render error";
    console.error(`${label}:`, error, info);
  }

  render() {
    if (this.state.hasError) {
      const titleKey = this.state.isChunkError
        ? "chunkError.title"
        : "chunkError.genericTitle";
      const subTitleKey = this.state.isChunkError
        ? "chunkError.subTitle"
        : "chunkError.genericSubTitle";

      return (
        <Result
          status="error"
          title={i18n.t(titleKey)}
          subTitle={i18n.t(subTitleKey)}
          extra={
            <Button type="primary" onClick={() => window.location.reload()}>
              {i18n.t("chunkError.reload")}
            </Button>
          }
          style={{ marginTop: "10vh" }}
        />
      );
    }
    return this.props.children;
  }
}
