/**
 * 衍智体 ConfigProvider（自研，替代 antd ConfigProvider）
 *
 * 包裹子树，提供：locale、prefixCls、theme（algorithm + token）。
 * 业务 App.tsx 使用 @/components/ui 的 bailian 主题作为输入，
 * 这里消费其 theme 配置并暴露给子组件。
 */
import React, { useEffect } from "react";
import {
  ThemeContext,
  ThemeConfig,
  computeTokenExport,
  _setThemeContextValue,
} from "./theme";
import type { Locale } from "./locale";

export interface ConfigProviderProps {
  children?: React.ReactNode;
  locale?: Locale;
  prefixCls?: string;
  prefix?: string;
  theme?: ThemeConfig;
  /** 兼容 antd：componentSize */
  componentSize?: "small" | "middle" | "large";
}

export const ConfigProvider: React.FC<ConfigProviderProps> = ({
  children,
  theme: themeConfig,
  prefixCls = "yanzhiti",
}) => {
  const isDark =
    Array.isArray(themeConfig?.algorithm)
      ? themeConfig.algorithm.includes("dark")
      : themeConfig?.algorithm === "dark";

  const token = computeTokenExport(themeConfig?.token ?? {}, isDark);

  useEffect(() => {
    _setThemeContextValue({ token, theme: themeConfig ?? {} });
    // 同步 prefixCls 到 document（供全局 CSS 使用）
    if (prefixCls) {
      document.documentElement.setAttribute("data-prefix-cls", prefixCls);
    }
  }, [token, themeConfig, prefixCls]);

  return (
    <ThemeContext.Provider value={{ token, theme: themeConfig ?? {} }}>
      {children}
    </ThemeContext.Provider>
  );
};
