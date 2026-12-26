import { CheckIcon } from "lucide-react";

import { cn } from "@lib/utils";
import { useT } from "@stores/ui-lang";
import { THEME_PRESETS, type ThemePresetId } from "@/shared/theme";

/**
 * WorkBuddy 式主题选择卡：每张卡用与主内容区相同的 CSS 渐变配方渲染缩略图，
 * 点选即整套应用。缩略图里叠一个迷你聊天骨架，让"换皮肤"所见即所得 ——
 * 不再是设置页里几个改变文字颜色的小圆点。
 *
 * 预览色由 [data-skin-preview=pack] 决定（见 styles/theme.css 第 6 节），
 * 与当前激活主题解耦：无论现在用哪套皮肤，每张卡都能预览自己的样子。
 */
export function ThemeSkinPicker({
  value,
  onSelect,
  disabled,
  compact = false,
}: {
  value: ThemePresetId;
  onSelect: (id: ThemePresetId) => void;
  disabled?: boolean;
  /** 头像浮层用的紧凑排布（2 列小卡），设置页用宽松 3～4 列。 */
  compact?: boolean;
}) {
  const t = useT();
  return (
    <div
      role="radiogroup"
      aria-label={t("settings.appearance.theme")}
      className={cn(
        "grid gap-2",
        compact ? "grid-cols-2" : "grid-cols-2 sm:grid-cols-3 lg:grid-cols-4",
      )}
    >
      {THEME_PRESETS.map((preset) => {
        const selected = preset.id === value;
        return (
          <button
            key={preset.id}
            type="button"
            role="radio"
            aria-checked={selected}
            disabled={disabled}
            onClick={() => onSelect(preset.id)}
            title={t(`settings.appearance.themePreset.${preset.id}`)}
            className={cn(
              "group relative flex min-w-0 flex-col overflow-hidden rounded-lg border text-left transition-all",
              "hover:-translate-y-0.5 hover:shadow-md focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
              "disabled:cursor-not-allowed disabled:opacity-60",
              selected
                ? "border-primary ring-2 ring-primary/60"
                : "border-border hover:border-foreground/30",
            )}
          >
            {/* 缩略图：与主画布同一段渐变配方，叠一个迷你界面骨架示意效果。
             * data-preview-mode 决定缩略图自己的明暗，不继承当前激活主题——
             * 否则「深色」卡在浅色界面下也是白底，8 张卡看起来几乎一样。 */}
            <span
              data-skin-preview={preset.pack}
              data-preview-mode={preset.preview}
              className={cn(
                "relative block w-full overflow-hidden bg-background",
                compact ? "h-10" : "h-16",
              )}
            >
              <span className="absolute inset-y-1.5 left-1.5 flex w-[22%] flex-col gap-1 rounded-sm bg-foreground/25 p-1">
                <span className="block h-0.5 w-full rounded-full bg-foreground/40" />
                <span className="block h-0.5 w-3/4 rounded-full bg-foreground/25" />
                <span className="block h-0.5 w-5/6 rounded-full bg-foreground/25" />
              </span>
              <span className="absolute top-2 right-2 left-[30%] flex flex-col gap-1">
                <span className="block h-1 w-2/3 rounded-full bg-foreground/20" />
                <span className="block h-1 w-1/2 rounded-full bg-foreground/15" />
              </span>
              {/* 强调色小条：直观展示该皮肤的按钮/主色 */}
              <span
                data-swatch={preset.pack}
                className="absolute right-1.5 bottom-1.5 block h-1.5 w-7 rounded-full"
                style={{ backgroundColor: "var(--swatch)" }}
              />
            </span>
            {/* 名称行 */}
            <span
              className={cn(
                "flex items-center gap-1 truncate px-2 text-foreground",
                compact ? "py-1 text-[10px]" : "py-1.5 text-xs",
              )}
            >
              <span className="min-w-0 flex-1 truncate">
                {t(`settings.appearance.themePreset.${preset.id}`)}
              </span>
              {selected ? <CheckIcon className="size-3 shrink-0 text-primary" /> : null}
            </span>
          </button>
        );
      })}
    </div>
  );
}
