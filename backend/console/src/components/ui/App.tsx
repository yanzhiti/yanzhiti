/**
 * 衍智体 App 根组件（自研，替代 antd App）
 *
 * 提供：
 *  - <App> 包裹组件（提供 message/modal/notification 上下文）
 *  - App.useApp() 静态方法（返回 { message, modal, notification }）
 *
 * 行为对齐 antd App.useApp()：在 <App> 上下文内调用可获取实例，
 * 上下文外调用则回退到静态实现。
 */
import React, { createContext, useContext } from "react";
import { message as staticMessage, MessageInstance } from "./message";
import { ModalInstance, modal as staticModal } from "./Modal";

export interface AppContextValue {
  message: MessageInstance;
  modal: ModalInstance;
  notification: unknown;
}

const AppContext = createContext<AppContextValue | null>(null);

export interface AppProps {
  children?: React.ReactNode;
  /** 兼容 antd：message 配置 */
  message?: unknown;
  className?: string;
  style?: React.CSSProperties;
}

/**
 * App 根组件：包裹子树并提供 message/modal 上下文。
 * 业务代码通过 App.useApp() 获取实例。
 */
export const App: React.FC<AppProps> & {
  useApp: () => AppContextValue;
} = ({ children, className, style }: AppProps) => {
  // 在 App 内部，使用静态实例（单例）作为上下文值，
  // 这样无论是否嵌套，useApp() 都能返回有效实例。
  const value: AppContextValue = {
    message: staticMessage,
    modal: staticModal,
    notification: undefined,
  };

  return (
    <AppContext.Provider value={value}>
      <div className={className} style={style}>
        {children}
      </div>
    </AppContext.Provider>
  );
};

App.useApp = function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (ctx) return ctx;
  // 上下文外回退到静态实例（对齐 antd 行为）
  return {
    message: staticMessage,
    modal: staticModal,
    notification: undefined,
  };
};

/** 独立导出，供 `import { useApp } from '@/components/ui'` 使用。 */
export const useApp = function (): AppContextValue {
  const ctx = useContext(AppContext);
  if (ctx) return ctx;
  return {
    message: staticMessage,
    modal: staticModal,
    notification: undefined,
  };
};

// useApp 已在 App 组件上作为静态方法导出（App.useApp）
