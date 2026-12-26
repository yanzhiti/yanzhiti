import type { DetailedHTMLProps, HTMLAttributes } from "react";

// Electrobun 的自定义元素（运行时由 preload 的 initWebviewTag 注册）。
// 右侧「浏览器」面板用它把页面托管到主进程的原生子视图，而不是 iframe。
declare module "react" {
  namespace JSX {
    interface IntrinsicElements {
      "electrobun-webview": DetailedHTMLProps<HTMLAttributes<HTMLElement>, HTMLElement> & {
        partition?: string;
        src?: string;
        sandbox?: boolean | "";
        "navigation-rules"?: string;
        renderer?: string;
        transparent?: boolean;
        passthrough?: boolean;
        spellcheck?: string;
      };
    }
  }
}
