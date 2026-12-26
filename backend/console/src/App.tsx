// ── 衍智体内部 UI 库 (Phase 1 shim → antd)
import { injectGlobalStyle } from "@/components/ui/style";
import { ConfigProvider, bailianTheme, bailianDarkTheme, theme as antdTheme } from "@/components/ui";
import { App as AntdApp } from "@/components/ui";
import { zhCN, enUS, ruRU } from "@/components/ui/locale";
import type { Locale } from "@/components/ui/types";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import dayjs from "dayjs";
import relativeTime from "dayjs/plugin/relativeTime";
import "dayjs/locale/zh-cn";
import "dayjs/locale/ru";
dayjs.extend(relativeTime);
import MainLayout from "./layouts/MainLayout";
import { RouteErrorBoundary } from "./components/RouteErrorBoundary";
import BackendOfflineBanner from "./components/BackendOfflineBanner";
import { useBackendHealthStore } from "./api/backendHealth";
import { ThemeProvider, useTheme } from "./contexts/ThemeContext";
import { PluginProvider, usePlugins } from "./plugins/PluginContext";
import { ApprovalProvider } from "./contexts/ApprovalContext";
import { Suspense } from "react";
import { lazyWithRetry } from "./utils/lazyWithRetry";

// AdminLayout 仅服务 /admin/* 路由，与主应用首屏（MainLayout）互斥，
// 改为懒加载：把它自身 ~25KB 代码及独占依赖移出首屏 entry chunk，
// 只在访问管理后台时才按需下载。其用到的 ui 组件（Layout/Menu/Modal/Form 等）
// 本就被首屏其它组件引入，不会因这次改动而重复。
const AdminLayout = lazyWithRetry(() => import("./layouts/AdminLayout"));

const LoginPage = lazyWithRetry(() => import("./pages/Login/index"), "./pages/Login/index");
import { authApi } from "./api/modules/auth";
import { languageApi } from "./api/modules/language";
import { useUploadLimitStore } from "./stores/uploadLimitStore";
import { ensureLocale } from "./i18n";
import { getApiUrl, getApiToken, clearAuthToken } from "./api/config";
import "./styles/tokens.css";
import "./styles/layout.css";
import "./styles/form-override.css";

const antdLocaleMap: Record<string, Locale> = {
  zh: zhCN,
  en: enUS,
  ru: ruRU,
};

const dayjsLocaleMap: Record<string, string> = {
  zh: "zh-cn",
  en: "en",
  ru: "ru",
};

const GLOBAL_STYLE_CSS = `
* {
  margin: 0;
  box-sizing: border-box;
}

/* ---- Premium polish: smooth, refined, consistent across all pages ---- */

/* Smooth in-page scrolling for every long list / page body. */
html {
  scroll-behavior: smooth;
}

body {
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
  text-rendering: optimizeLegibility;
}

/* Refined scrollbars (WebKit + Firefox) — thin, theme-aware, no jump.
   Colors come from design tokens so they follow dark mode automatically. */
::-webkit-scrollbar {
  width: 8px;
  height: 8px;
}
::-webkit-scrollbar-track {
  background: transparent;
}
::-webkit-scrollbar-thumb {
  background: var(--yz-color-text-tertiary);
  border-radius: var(--yz-radius-pill);
  border: 2px solid transparent;
  background-clip: padding-box;
  transition: background var(--yz-duration-base) var(--yz-ease);
}
::-webkit-scrollbar-thumb:hover {
  background: var(--yz-color-text-secondary);
  background-clip: padding-box;
}
* {
  scrollbar-width: thin;
  scrollbar-color: var(--yz-color-text-tertiary) transparent;
}

/* Tasteful text selection — uses primary brand tint from tokens. */
::selection {
  background: var(--yz-color-primary-border);
  color: inherit;
}

/* Subtle, consistent elevation + entrance for cards and panels. */
.ant-card,
.yanzhiti-spark-card-wrapper,
.yanzhiti-card-wrapper {
  border-radius: var(--yz-radius-lg) !important;
  transition: box-shadow var(--yz-duration-base) var(--yz-ease),
    transform var(--yz-duration-base) var(--yz-ease),
    border-color var(--yz-duration-base) var(--yz-ease);
}

/* Accessible, visible focus ring everywhere — brand-tinted, token-driven. */
:focus-visible {
  outline: 2px solid var(--yz-color-primary-hover);
  outline-offset: 2px;
  border-radius: var(--yz-radius-sm);
}

/* Polished interactive affordances. */
button,
.ant-btn,
.ant-menu-item,
.yanzhiti-clickable {
  transition: background-color var(--yz-duration-fast) var(--yz-ease),
    border-color var(--yz-duration-fast) var(--yz-ease),
    color var(--yz-duration-fast) var(--yz-ease),
    box-shadow var(--yz-duration-fast) var(--yz-ease),
    transform var(--yz-duration-fast) var(--yz-ease);
}
button:active,
.ant-btn:active {
  transform: scale(0.97);
}

/* Smooth theme switch. */
* {
  transition: background-color var(--yz-duration-base) var(--yz-ease),
    border-color var(--yz-duration-base) var(--yz-ease),
    color var(--yz-duration-base) var(--yz-ease);
}
`;

// 在 App 渲染前挂载全局样式（替代 antd-style createGlobalStyle）
injectGlobalStyle(GLOBAL_STYLE_CSS);

function AuthGuard({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<"loading" | "auth-required" | "ok">(
    "loading",
  );

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await authApi.getStatus();
        if (cancelled) return;
        if (!res.enabled) {
          setStatus("ok");
          return;
        }
        const token = getApiToken();
        if (!token) {
          setStatus("auth-required");
          return;
        }
        try {
          const r = await fetch(getApiUrl("/auth/verify"), {
            headers: { Authorization: `Bearer ${token}` },
          });
          if (cancelled) return;
          if (r.ok) {
            setStatus("ok");
          } else {
            clearAuthToken();
            setStatus("auth-required");
          }
        } catch {
          if (!cancelled) {
            clearAuthToken();
            setStatus("auth-required");
          }
        }
      } catch {
        if (!cancelled) setStatus("ok");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  if (status === "loading") return null;
  if (status === "auth-required")
    return (
      <Navigate
        to={`/login?redirect=${encodeURIComponent(window.location.pathname)}`}
        replace
      />
    );
  return <>{children}</>;
}

function getRouterBasename(pathname: string): string | undefined {
  return /^\/console(?:\/|$)/.test(pathname) ? "/console" : undefined;
}

function AppInner() {
  const basename = getRouterBasename(window.location.pathname);
  const { i18n } = useTranslation();
  const { isDark } = useTheme();
  const { loading: pluginsLoading } = usePlugins();
  const selectedTheme = isDark ? bailianDarkTheme : bailianTheme;
  const lang = i18n.resolvedLanguage || i18n.language || "zh";
  const [antdLocale, setAntdLocale] = useState<Locale>(
    antdLocaleMap[lang] ?? enUS,
  );

  // 启动后端健康轮询：在线时低频探活，离线时指数退避重试。
  // 后端恢复后状态自动回到 online，告警条随之消失，无需刷新页面。
  const startHealthPolling = useBackendHealthStore((s) => s.startPolling);
  useEffect(() => startHealthPolling(), [startHealthPolling]);

  useEffect(() => {
    if (!localStorage.getItem("language")) {
      languageApi
        .getLanguage()
        .then(({ language }) => {
          // 重新判空：用户可能在请求返回前已手动切语言（同步写入 localStorage）。
          // 若此时已有用户选择，不要再拿后端默认值覆盖，否则慢后端会把用户选择冲掉。
          if (!localStorage.getItem("language") && language && language !== i18n.language) {
            localStorage.setItem("language", language);
            // 文案按需装载：先补载目标语言，再切换，避免短暂显示原始 key
            void ensureLocale(language).then(() => i18n.changeLanguage(language));
          }
        })
        .catch((err: any) =>
          console.error("Failed to fetch language preference:", err),
        );
    }
    useUploadLimitStore.getState().fetch();
  }, []);

  useEffect(() => {
    const handleLanguageChanged = (lng: string) => {
      const shortLng = lng.split("-")[0];
      setAntdLocale(antdLocaleMap[shortLng] ?? enUS);
      dayjs.locale(dayjsLocaleMap[shortLng] ?? "en");
    };

    // Set initial dayjs locale
    dayjs.locale(dayjsLocaleMap[lang.split("-")[0]] ?? "en");

    i18n.on("languageChanged", handleLanguageChanged);
    return () => {
      i18n.off("languageChanged", handleLanguageChanged);
    };
  }, [i18n]);

  // Wait for plugins to load before rendering routes that might be patched
  if (pluginsLoading) {
    return null;
  }

  return (
    <BrowserRouter basename={basename}>
      <ConfigProvider
        {...selectedTheme}
        prefix="yanzhiti"
        prefixCls="yanzhiti"
        locale={antdLocale}
        theme={{
          ...(selectedTheme as any)?.theme,
          algorithm: isDark
            ? antdTheme.darkAlgorithm
            : antdTheme.defaultAlgorithm,
          token: {
            colorPrimary: "#0064FD",
          },
        }}
      >
        <AntdApp>
          <BackendOfflineBanner />
          <ApprovalProvider>
            <Routes>
              <Route
                path="/login"
                element={
                  <Suspense fallback={null}>
                    <LoginPage />
                  </Suspense>
                }
              />
              <Route
                path="/admin/*"
                element={
                  <AuthGuard>
                    <RouteErrorBoundary>
                      <Suspense fallback={null}>
                        <AdminLayout />
                      </Suspense>
                    </RouteErrorBoundary>
                  </AuthGuard>
                }
              />
              {/* 兼容旧书签：/experience 无前缀重定向到 /admin/experience。
                  其余管理页已统一走 /admin/* 前缀（侧栏直接生成 /admin/xxx），
                  不再保留无前缀桥接，避免 MainLayout 空白页。 */}
              <Route
                path="/experience"
                element={<Navigate to="/admin/experience" replace />}
              />
              <Route
                path="/*"
                element={
                  <AuthGuard>
                    <RouteErrorBoundary>
                      <MainLayout />
                    </RouteErrorBoundary>
                  </AuthGuard>
                }
              />
            </Routes>
          </ApprovalProvider>
        </AntdApp>
      </ConfigProvider>
    </BrowserRouter>
  );
}

function App() {
  return (
    <ThemeProvider>
      <PluginProvider>
        <AppInner />
      </PluginProvider>
    </ThemeProvider>
  );
}

export default App;
