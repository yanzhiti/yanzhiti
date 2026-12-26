import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/index.css";
import "katex/dist/katex.min.css";

import { App } from "./app";
import { BootGate } from "./components/boot-gate";
import { ErrorBoundary } from "./components/error-boundary";
import { queryClient } from "./components/providers";
import { Providers } from "./components/providers";
import { installClientErrorReporting } from "./lib/app-log";
import { installQuotaFocusRefresh } from "./lib/quota-refresh";
import { installRpcDiag } from "./lib/rpc-diag";
import { rpcClient } from "./lib/rpc";

// 全局错误也进统一日志（主进程 logs/app.log，source=client）：
// 渲染边界之外的未捕获错误、未处理的 Promise rejection 原本无处可查。
installClientErrorReporting();

// release-preflight 靠 [rpc-diag] 输出判定 webview RPC 通道就绪；不挂就会 90s 超时误报。
installRpcDiag();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {/* 最外层兜底：路由级 ErrorBoundary 只包住页面内容，侧栏 / AppRail / Provider
        里抛一个错就会把整棵树卸载 → 整个窗口白屏（知识库「新建」弹窗踩过一次）。
        套一层最外层边界，任何位置崩了都至少能看到错误信息和「重新加载」。 */}
    <ErrorBoundary>
      {/* RPC 就绪门控：等主进程通道通了再挂载业务界面，避免首屏查询
          （设置 / 模型列表…）撞上启动窗口期落成误导性的空态。 */}
      <BootGate>
        <Providers>
          <App />
        </Providers>
      </BootGate>
    </ErrorBoundary>
  </StrictMode>,
);

// 窗口重新可见时立即穿透主进程缓存重拉积分：失焦期间 60s 轮询停摆，
// 用户在别处改了站点余额，回来不该继续显示旧快照。
installQuotaFocusRefresh(queryClient);

/**
 * 首帧上报：主窗口是 hidden 创建的（启动防闪白，见 bun/index.ts 与 bun/window.ts），
 * 主进程等这个信号才 show——用户看到的第一帧就是真实内容而不是 WebView2 默认白底。
 * 双 rAF 确保浏览器至少提交过一个合成帧。通道未就绪时按 100ms 退避重试；即便一直
 * 失败，主进程 800ms 兜底定时器也会让窗口出现（fail-closed，最坏情况是深色空底）。
 * rAF 独立于 React：即使渲染树崩进 ErrorBoundary，上报照常发出，错误 UI 也能露出。
 */
(function reportFirstPaint(attempt = 0) {
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      rpcClient.notifyUiFirstPaint().catch(() => {
        if (attempt < 30) setTimeout(() => reportFirstPaint(attempt + 1), 100);
      });
    });
  });
})();
