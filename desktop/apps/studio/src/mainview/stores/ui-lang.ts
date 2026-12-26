import { useCallback, useMemo } from "react";
import { create } from "zustand";
import { detectSystemLang, translate, type UILang } from "../../shared/i18n";

type UILangState = {
  lang: UILang;
  setLang: (lang: UILang) => void;
};

/**
 * 初始语言跟随系统（中文系统 → zh，其余 → en）。
 * 设置里显式选过语言时，由 MainLayout / SetupScreen 用 settings.UI_LANG 覆盖，
 * 所以这里只决定「读到设置之前」的第一帧，避免英文系统用户先闪一屏中文。
 */
export const useUILang = create<UILangState>((set) => ({
  lang: detectSystemLang(),
  setLang: (lang) => set({ lang }),
}));

export function t(key: string, params?: Record<string, string>): string {
  return translate(useUILang.getState().lang, key, params);
}

export function useT() {
  const lang = useUILang((s) => s.lang);
  return useMemo(
    () =>
      (key: string, params?: Record<string, string>): string =>
        translate(lang, key, params),
    [lang],
  );
}

export function useIsZh() {
  const lang = useUILang((s) => s.lang);
  return useCallback(() => lang === "zh", [lang]);
}
