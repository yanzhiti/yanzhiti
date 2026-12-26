/**
 * useMobileSidebar — 监听 (max-width: 768px) 媒体查询。
 * 移动端自动 collapsed=true；暴露 setCollapsed 供手动切换。
 */
import { useState, useEffect, type Dispatch, type SetStateAction } from "react";

const MOBILE_SIDEBAR_QUERY = "(max-width: 768px)";

function isMobileSidebarViewport() {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia(MOBILE_SIDEBAR_QUERY).matches
  );
}

export interface UseMobileSidebarResult {
  isMobile: boolean;
  collapsed: boolean;
  setCollapsed: Dispatch<SetStateAction<boolean>>;
}

export function useMobileSidebar(): UseMobileSidebarResult {
  const [isMobile, setIsMobile] = useState(isMobileSidebarViewport);
  const [collapsed, setCollapsed] = useState(false);

  useEffect(() => {
    if (
      typeof window === "undefined" ||
      typeof window.matchMedia !== "function"
    ) {
      return;
    }

    const mediaQuery = window.matchMedia(MOBILE_SIDEBAR_QUERY);
    const syncMobileSidebar = () => {
      setIsMobile(mediaQuery.matches);
      if (mediaQuery.matches) {
        setCollapsed(true);
      }
    };

    syncMobileSidebar();
    mediaQuery.addEventListener("change", syncMobileSidebar);

    return () => {
      mediaQuery.removeEventListener("change", syncMobileSidebar);
    };
  }, []);

  return { isMobile, collapsed, setCollapsed };
}
