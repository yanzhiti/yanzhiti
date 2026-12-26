import { createRoot } from "react-dom/client";
import App from "./App.tsx";
import { bootstrapI18n } from "./i18n";
import { installHostExternals } from "./plugins/hostExternals";

// Expose host dependencies (React, antd, etc.) on window
// so that plugin UI modules can use them without bundling their own copies.
installHostExternals();


if (typeof window !== "undefined") {
  const originalError = console.error;
  const originalWarn = console.warn;

  console.error = function (...args: unknown[]) {
    const msg = args[0]?.toString() || "";
    if (msg.includes(":first-child") || msg.includes("pseudo class")) {
      return;
    }
    originalError.apply(console, args as []);
  };

  console.warn = function (...args: unknown[]) {
    const msg = args[0]?.toString() || "";
    if (
      msg.includes(":first-child") ||
      msg.includes("pseudo class") ||
      msg.includes("potentially unsafe")
    ) {
      return;
    }
    originalWarn.apply(console, args as []);
  };
}

// 文案就绪后再挂载：非默认语言用户不会先闪一下中文。
// bootstrapI18n 本身失败也必须挂载（失败已在其内部回落为 zh），不能白屏。
bootstrapI18n()
  .catch(() => undefined)
  .then(() => {
    createRoot(document.getElementById("root")!).render(<App />);
  });
