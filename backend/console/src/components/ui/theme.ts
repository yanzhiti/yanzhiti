/**
 * 衍智体主题系统（自研，替代 antd theme）
 *
 * 提供：
 *  - theme.defaultAlgorithm / theme.darkAlgorithm：算法标识
 *  - theme.useToken()：在 ConfigProvider 上下文内获取当前 token
 *  - theme.getDesignToken(config)：计算最终 token
 *
 * 注意：业务 App.tsx 仍使用 @/components/ui 的 bailian 主题作为
 * ConfigProvider 的输入；这里的 theme 仅提供算法与 token 读取 API。
 */

import React from "react";

export type ThemeAlgorithm = "default" | "dark";

export interface SeedToken {
  colorPrimary: string;
  colorBgBase: string;
  colorTextBase: string;
  borderRadius: number;
  fontSize: number;
}

export interface AliasToken extends SeedToken {
  colorBgContainer: string;
  colorBgElevated: string;
  colorBorder: string;
  colorText: string;
  colorTextSecondary: string;
  colorTextTertiary: string;
  boxShadow: string;
  controlHeight: number;
}

export interface ThemeConfig {
  algorithm?: ThemeAlgorithm | ThemeAlgorithm[];
  token?: Partial<SeedToken>;
  components?: Record<string, Partial<SeedToken>>;
}

export const theme = {
  defaultAlgorithm: "default" as ThemeAlgorithm,
  darkAlgorithm: "dark" as ThemeAlgorithm,

  /** 在 ConfigProvider 上下文内获取当前 token。 */
  useToken(): { token: AliasToken; theme: ThemeConfig } {
    const ctx = ThemeContextValue;
    return ctx;
  },

  /** 根据配置计算最终 token（供 ConfigProvider 使用）。 */
  getDesignToken(config?: ThemeConfig): AliasToken {
    const isDark = resolveAlgorithm(config?.algorithm) === "dark";
    return computeToken(config?.token ?? {}, isDark);
  },
};

// ── 内部：算法解析 ──────────────────────────────────────────────────────────
function resolveAlgorithm(
  algorithm?: ThemeAlgorithm | ThemeAlgorithm[],
): ThemeAlgorithm {
  if (Array.isArray(algorithm)) {
    return algorithm.includes("dark") ? "dark" : "default";
  }
  return algorithm ?? "default";
}

// ── 内部：token 计算 ────────────────────────────────────────────────────────
/** 导出给 ConfigProvider 使用的 token 计算函数。 */
export function computeTokenExport(
  seed: Partial<SeedToken>,
  isDark: boolean,
): AliasToken {
  return computeToken(seed, isDark);
}

const LIGHT_BASE: SeedToken = {
  colorPrimary: "#0064FD",
  colorBgBase: "#ffffff",
  colorTextBase: "#1f2329",
  borderRadius: 6,
  fontSize: 14,
};

const DARK_BASE: SeedToken = {
  colorPrimary: "#0064FD",
  colorBgBase: "#141414",
  colorTextBase: "#e6e6e6",
  borderRadius: 6,
  fontSize: 14,
};

function computeToken(seed: Partial<SeedToken>, isDark: boolean): AliasToken {
  const base = isDark ? DARK_BASE : LIGHT_BASE;
  const merged = { ...base, ...seed };
  return {
    ...merged,
    colorBgContainer: isDark ? "#1f1f1f" : "#ffffff",
    colorBgElevated: isDark ? "#262626" : "#ffffff",
    colorBorder: isDark ? "#303030" : "#e5e6eb",
    colorText: merged.colorTextBase,
    colorTextSecondary: isDark
      ? "rgba(230,230,230,0.65)"
      : "rgba(31,35,41,0.65)",
    colorTextTertiary: isDark
      ? "rgba(230,230,230,0.45)"
      : "rgba(31,35,41,0.45)",
    boxShadow: isDark
      ? "0 6px 16px rgba(0,0,0,0.32)"
      : "0 6px 16px rgba(0,0,0,0.08)",
    controlHeight: 32,
  };
}

// ── 内部 context（供 useToken 读取）─────────────────────────────────────────
export const ThemeContext = React.createContext<{
  token: AliasToken;
  theme: ThemeConfig;
}>({
  token: computeToken({}, false),
  theme: {},
});

// 全局最新 token（供 useToken 在非 provider 场景回退）
let ThemeContextValue: { token: AliasToken; theme: ThemeConfig } = {
  token: computeToken({}, false),
  theme: {},
};

export function _setThemeContextValue(v: {
  token: AliasToken;
  theme: ThemeConfig;
}): void {
  ThemeContextValue = v;
}

// ── 自研 bailian 风格主题（替代 @agentscope-ai/design 的 bailianTheme）──
// 设计目标：蓝色系主调（阿里百炼风格），兼容 ConfigProvider theme 配置。
export const bailianTheme: ThemeConfig = {
  token: {
    colorPrimary: "#0064FD",
    colorBgBase: "#ffffff",
    colorTextBase: "#1f2329",
    borderRadius: 8,
    fontSize: 14,
  },
  algorithm: "default",
};

export const bailianDarkTheme: ThemeConfig = {
  token: {
    colorPrimary: "#0064FD",
    colorBgBase: "#0f1115",
    colorTextBase: "#e6e6e6",
    borderRadius: 8,
    fontSize: 14,
  },
  algorithm: "dark",
};

// 兼容别名
export const purpleTheme = bailianTheme;
export const purpleDarkTheme = bailianDarkTheme;
