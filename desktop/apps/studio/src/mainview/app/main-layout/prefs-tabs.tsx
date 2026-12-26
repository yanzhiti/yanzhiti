import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CheckIcon, LanguagesIcon, PaletteIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@ui/select";
import { Spinner } from "@ui/spinner";
import { ThemeSkinPicker } from "@components/theme-skin-picker";
import { useT, useUILang } from "@stores/ui-lang";
import { resolveUILang, UI_LANG_SETTINGS, uiLangSettingLabel } from "@/shared/i18n";
import {
  THEME_MODES,
  THEME_PACKS,
  THEME_SURFACES,
  THEME_STYLES,
  THEME_PRESET_IDS,
  resolveThemePreset,
  themePresetIdFromSettings,
  safeThemeMode,
  applyThemeAttrs,
  type ThemeMode,
  type ThemePresetId,
} from "@/shared/theme";
import { PageHeader, SettingsSection, SettingRow } from "./setting-ui";

export const THEME_OPTIONS = THEME_MODES;
export type ThemeOption = ThemeMode;

/** 头像浮层主题菜单用的预设列表（与设置页外观共用同一组）。 */
export const THEME_PRESET_OPTIONS = THEME_PRESET_IDS;
export type ThemePresetOption = ThemePresetId;

/** 界面缩放档位：1 = 原始尺寸，2 = 放大一倍。 */
export const UI_SCALE_OPTIONS = ["1", "1.25", "1.5", "1.75", "2"] as const;

/**
 * 把主题设置落到 <html>：.dark 类 + 三轴 data-* 属性。
 * 五个取值都做白名单校验，坏数据不会把界面卡成不可读。
 */
export function applyThemeSettings(opts: {
  mode?: string;
  pack?: string;
  surface?: string;
  style?: string;
}) {
  applyThemeAttrs({
    mode: safeThemeMode(opts.mode),
    pack: (THEME_PACKS as readonly string[]).includes(opts.pack ?? "")
      ? (opts.pack as (typeof THEME_PACKS)[number])
      : "azure",
    surface: (THEME_SURFACES as readonly string[]).includes(opts.surface ?? "")
      ? (opts.surface as (typeof THEME_SURFACES)[number])
      : "default",
    style: (THEME_STYLES as readonly string[]).includes(opts.style ?? "")
      ? (opts.style as (typeof THEME_STYLES)[number])
      : "standard",
  });
}

/** 兼容旧调用：只切明暗，其余轴保持当前 DOM 上的值不动（头像浮层用）。 */
export function applyTheme(theme: string) {
  const root = document.documentElement;
  applyThemeSettings({
    mode: theme,
    pack: root.getAttribute("data-pack") ?? undefined,
    surface: root.getAttribute("data-surface") ?? undefined,
    style: root.getAttribute("data-style") ?? undefined,
  });
}

/** 按主题预设应用整套外观（明暗 + 配色 + 底色 + 风格）。 */
export function applyThemePreset(id: string) {
  applyThemeAttrs({ ...resolveThemePreset(id) });
}

/**
 * 把界面缩放倍数写到 <html> 的 --ui-scale。
 *
 * Tailwind 的字号 / 间距 / 控件尺寸几乎全是 rem 基准，根字号 = 16px × --ui-scale，
 * 所以改这一个变量就是整界面等比放大（图标由 index.css 里的 svg.lucide 规则同步放大）。
 * 非法值回退 1，避免一个坏数据把界面放大成不可用。
 */
export function applyUIScale(scale: string | undefined) {
  const value = Number(scale);
  document.documentElement.style.setProperty(
    "--ui-scale",
    Number.isFinite(value) && value > 0 ? String(value) : "1",
  );
}

/** 设置 → 偏好 → 外观：主题、界面缩放与界面语言。 */
export function AppearanceTab({
  form,
  updateField,
}: {
  form: Record<string, string>;
  updateField: (key: string, value: string) => void;
}) {
  const t = useT();
  const lang = useUILang((s) => s.lang);
  const setLang = useUILang((s) => s.setLang);
  const queryClient = useQueryClient();

  const saveMutation = useMutation({
    mutationFn: () => {
      const settings: Record<string, string> = {};
      for (const k of [
        "UI_THEME",
        "UI_LANG",
        "UI_SCALE",
        "UI_THEME_PACK",
        "UI_THEME_SURFACE",
        "UI_THEME_STYLE",
      ]) {
        if (form[k] !== undefined) settings[k] = form[k];
      }
      return rpcClient.updateSettings({ settings });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["settings"] }),
  });

  const presetId = themePresetIdFromSettings({
    mode: form.UI_THEME,
    pack: form.UI_THEME_PACK,
    surface: form.UI_THEME_SURFACE,
    style: form.UI_THEME_STYLE,
  });
  const uiScale = form.UI_SCALE ?? "1.25";

  // 选预设：一次写入四轴 + 立即预览整套外观。
  const choosePreset = (id: ThemePresetId) => {
    const p = resolveThemePreset(id);
    updateField("UI_THEME", p.mode);
    updateField("UI_THEME_PACK", p.pack);
    updateField("UI_THEME_SURFACE", p.surface);
    updateField("UI_THEME_STYLE", p.style);
    applyThemePreset(id);
  };
  // 语言设置值本身（可能还是 system），与 store 里已解析出的 lang 分开：
  // 高亮「跟随系统」要看设置值，否则切到 system 时三个按钮都不亮。
  const langSetting = form.UI_LANG ?? "system";

  return (
    <div className="flex flex-col gap-4">
      <PageHeader title={t("settings.appearance")} description={t("settings.appearance.desc")} />

      <SettingsSection>
        <SettingRow
          stacked
          title={t("settings.appearance.theme")}
          description={t("settings.appearance.themeDesc")}
        >
          <ThemeSkinPicker
            value={presetId}
            onSelect={choosePreset}
            disabled={saveMutation.isPending}
          />
        </SettingRow>

        <SettingRow
          title={t("settings.appearance.scale")}
          description={t("settings.appearance.scaleDesc")}
        >
          <Select
            value={uiScale}
            onValueChange={(v) => {
              updateField("UI_SCALE", v);
              applyUIScale(v);
            }}
          >
            <SelectTrigger className="h-8 w-40 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {UI_SCALE_OPTIONS.map((opt) => (
                <SelectItem key={opt} value={opt}>
                  {`${Math.round(Number(opt) * 100)}%`}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </SettingRow>

        <SettingRow
          title={t("settings.interface.language")}
          description={t("settings.interface.languageDesc")}
        >
          <div className="flex gap-2">
            {UI_LANG_SETTINGS.map((l) => (
              <Button
                key={l.value}
                variant={langSetting === l.value ? "default" : "outline"}
                size="sm"
                className="h-7 min-w-[64px] text-xs"
                onClick={() => {
                  // 立即生效：system 选项按当前系统语言渲染，保存后由设置值接管。
                  setLang(resolveUILang(l.value));
                  updateField("UI_LANG", l.value);
                }}
                disabled={saveMutation.isPending && langSetting !== l.value}
              >
                {uiLangSettingLabel(l.value, lang)}
              </Button>
            ))}
          </div>
        </SettingRow>
      </SettingsSection>

      <div className="flex items-center gap-3">
        <Button size="sm" onClick={() => saveMutation.mutate()} disabled={saveMutation.isPending}>
          {saveMutation.isPending ? (
            <Spinner data-icon="inline-start" />
          ) : saveMutation.isSuccess ? (
            <CheckIcon data-icon="inline-start" />
          ) : (
            <PaletteIcon data-icon="inline-start" />
          )}
          {saveMutation.isSuccess ? t("common.saved") : t("common.save")}
        </Button>
        <p className="flex items-center gap-1 text-[11px] text-muted-foreground">
          <LanguagesIcon className="size-3" />
          {t("settings.appearance.hint")}
        </p>
      </div>
    </div>
  );
}
