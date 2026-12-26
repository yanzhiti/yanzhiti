/**
 * 主题系统的数据定义（去重层，无 electrobun / React 依赖，主进程与前端共用）。
 *
 * 主题被拆成三条正交的轴：
 *   - pack（配色包）：只改强调色色相与饱和度，6 套
 *   - surface（底色）：只改背景阶明度/色度，4 套
 *   - style（风格）：只改圆角倍率/描边/密度，3 套
 * 6 × 4 × 3 = 72 种组合，但只需 13 组派生变量——色值全部在 styles/theme.css
 * 里从 Appica 单一色源派生，本文件只放"参数"和"合法性校验"，不放色值。
 *
 * 设计依据见 docs/theme-system-plan.md（含 WorkBuddy 外观主题调研）。
 */

/** 明暗模式：沿用既有 UI_THEME，本文件不重复定义。 */
export const THEME_MODES = ["system", "light", "dark"] as const;
export type ThemeMode = (typeof THEME_MODES)[number];

/** 配色包：hueShift 是色相旋转角（度），chromaScale 是饱和度倍率。 */
export const THEME_PACKS = ["azure", "violet", "teal", "rose", "amber", "graphite"] as const;
export type ThemePackId = (typeof THEME_PACKS)[number];

export type ThemePack = {
  id: ThemePackId;
  hueShift: number;
  chromaScale: number;
  /**
   * 主题携带的静态素材覆盖（借鉴 WorkBuddy 皮肤包）。
   * P0/P1 不实现素材切换，仅留接口供 P2 的岛/宠物换肤使用，避免以后改数据结构。
   */
  assets?: {
    islandBg?: string;
    petTint?: string;
  };
};

/**
 * 各配色包的派生参数。
 *
 * azure 刻意设为近中性（chromaScale 极低），使默认视觉与"墨色强调"现状一致，
 * 老用户零感知；其余包用高饱和色相旋转，换包后一眼可见。
 * graphite 靠降饱和得到"石墨灰"，不靠色相。
 *
 * hueShift 以 Appica --secondary-emphasis 的色相 259.815° 为基准旋转，目标色相：
 *   violet ≈ 300°（紫）· teal ≈ 185°（青绿）· rose ≈ 15°（玫红）· amber ≈ 75°（橙）。
 * 四色在色环上两两至少隔 60°，避免换包后看起来一样。改值时务必同步 theme.css
 * 的 --brand-h / --swatch-h，并跑 theme.e2e.test.ts 的「配色区分度」用例。
 */
export const THEME_PACK_SPECS: Record<ThemePackId, ThemePack> = {
  azure: { id: "azure", hueShift: 0, chromaScale: 0.18 },
  violet: { id: "violet", hueShift: 40, chromaScale: 1 },
  teal: { id: "teal", hueShift: -75, chromaScale: 0.95 },
  rose: { id: "rose", hueShift: -245, chromaScale: 1 },
  amber: { id: "amber", hueShift: -185, chromaScale: 0.9 },
  graphite: { id: "graphite", hueShift: 0, chromaScale: 0.08 },
};

/** 底色变体。 */
export const THEME_SURFACES = ["default", "ink", "slate", "linen"] as const;
export type ThemeSurfaceId = (typeof THEME_SURFACES)[number];

/** 风格变体：radiusScale / density 的倍率由 theme.css 消费。 */
export const THEME_STYLES = ["standard", "compact", "soft"] as const;
export type ThemeStyleId = (typeof THEME_STYLES)[number];

/** 三条轴的默认值——老用户（库里没有这些键）拿到的就是这一组，零回归。 */
export const THEME_DEFAULTS = {
  pack: "azure",
  surface: "default",
  style: "standard",
} as const;

/** 设置键：三个轴各占一个 account 作用域的设置键。 */
export const THEME_SETTING_KEYS = {
  pack: "UI_THEME_PACK",
  surface: "UI_THEME_SURFACE",
  style: "UI_THEME_STYLE",
} as const;

/** localStorage 缓存键（防闪白脚本在 React 挂载前读取）。 */
export const THEME_CACHE_KEYS = {
  mode: "yz-theme-mode",
  pack: "yz-theme-pack",
  surface: "yz-theme-surface",
  style: "yz-theme-style",
} as const;

/** 白名单校验：坏数据（手改 localStorage / 旧版本残留）一律回落到默认，绝不把界面卡成不可读。 */
export function safeThemePack(v: unknown): ThemePackId {
  return typeof v === "string" && (THEME_PACKS as readonly string[]).includes(v)
    ? (v as ThemePackId)
    : THEME_DEFAULTS.pack;
}

export function safeThemeSurface(v: unknown): ThemeSurfaceId {
  return typeof v === "string" && (THEME_SURFACES as readonly string[]).includes(v)
    ? (v as ThemeSurfaceId)
    : THEME_DEFAULTS.surface;
}

export function safeThemeStyle(v: unknown): ThemeStyleId {
  return typeof v === "string" && (THEME_STYLES as readonly string[]).includes(v)
    ? (v as ThemeStyleId)
    : THEME_DEFAULTS.style;
}

export function safeThemeMode(v: unknown): ThemeMode {
  return typeof v === "string" && (THEME_MODES as readonly string[]).includes(v)
    ? (v as ThemeMode)
    : "system";
}

/* ------------------------------------------------------------------ */
/* 主题预设：用户只在「主题」下拉里选一个，就得到一整套外观             */
/* ------------------------------------------------------------------ */
/**
 * 三轴正交对开发者友好，但用户要的是"选一个主题，整体界面就变"。
 * 预设把 {mode, pack, surface, style} 打成一个包：基础三项保持零回归，
 * 彩色项 mode=system 跟随系统明暗、只换 pack，明暗深浅都自动适配。
 */
export const THEME_PRESET_IDS = [
  "system",
  "light",
  "dark",
  "violet",
  "teal",
  "rose",
  "amber",
  "graphite",
] as const;
export type ThemePresetId = (typeof THEME_PRESET_IDS)[number];

export type ThemePreset = {
  id: ThemePresetId;
  mode: ThemeMode;
  pack: ThemePackId;
  surface: ThemeSurfaceId;
  style: ThemeStyleId;
  /**
   * 主题卡缩略图的预览明暗：`auto` 跟随当前系统明暗，`light`/`dark` 固定展示。
   * 关键：缩略图不能一律继承当前激活主题的背景色，否则「深色」卡在浅色界面下
   * 也是白底、8 张卡几乎一样（真浏览器截图实证），违背「所见即所得」。
   * 彩色包固定用深底，让半透明彩色光晕在小尺寸缩略图里也能辨认。
   */
  preview: "auto" | "light" | "dark";
};

export const THEME_PRESETS: readonly ThemePreset[] = [
  {
    id: "system",
    mode: "system",
    pack: "azure",
    surface: "default",
    style: "standard",
    preview: "auto",
  },
  {
    id: "light",
    mode: "light",
    pack: "azure",
    surface: "default",
    style: "standard",
    preview: "light",
  },
  {
    id: "dark",
    mode: "dark",
    pack: "azure",
    surface: "default",
    style: "standard",
    preview: "dark",
  },
  {
    id: "violet",
    mode: "system",
    pack: "violet",
    surface: "default",
    style: "standard",
    preview: "dark",
  },
  {
    id: "teal",
    mode: "system",
    pack: "teal",
    surface: "default",
    style: "standard",
    preview: "dark",
  },
  {
    id: "rose",
    mode: "system",
    pack: "rose",
    surface: "default",
    style: "standard",
    preview: "dark",
  },
  {
    id: "amber",
    mode: "system",
    pack: "amber",
    surface: "default",
    style: "standard",
    preview: "dark",
  },
  {
    id: "graphite",
    mode: "system",
    pack: "graphite",
    surface: "default",
    style: "standard",
    preview: "dark",
  },
];

export function safeThemePreset(v: unknown): ThemePresetId {
  return typeof v === "string" && (THEME_PRESET_IDS as readonly string[]).includes(v)
    ? (v as ThemePresetId)
    : "system";
}

export function resolveThemePreset(id: unknown): ThemePreset {
  const safe = safeThemePreset(id);
  return THEME_PRESETS.find((p) => p.id === safe) ?? THEME_PRESETS[0]!;
}

/**
 * 由当前四轴反查主题预设 id，供「主题」下拉回显。
 * 彩色预设只看 pack（surface/style 都是默认），基础三项看 mode。
 * 反查不到（旧数据 / 手动改过底层设置）→ 回落 system，绝不出现空白选中态。
 */
export function themePresetIdFromSettings(s: {
  mode?: string;
  pack?: string;
  surface?: string;
  style?: string;
  /** 同时兼容直接传入 getSettings 的长键名设置对象。 */
  UI_THEME?: string;
  UI_THEME_PACK?: string;
  UI_THEME_SURFACE?: string;
  UI_THEME_STYLE?: string;
}): ThemePresetId {
  const pack = safeThemePack(s.pack ?? s.UI_THEME_PACK);
  if (pack !== "azure") return pack; // 彩色预设 id 与 pack id 一一对应
  const mode = safeThemeMode(s.mode ?? s.UI_THEME);
  if (mode === "light" || mode === "dark") return mode;
  return "system";
}

/**
 * 把一组主题设置写到 <html> 上：.dark 类 + 三个 data-* 属性。
 * 前端与三入口共用同一套属性名，CSS 选择器只认 data-*，不认 React 状态。
 */
export function applyThemeAttrs(opts: {
  mode: ThemeMode;
  pack: ThemePackId;
  surface: ThemeSurfaceId;
  style: ThemeStyleId;
}): void {
  const root = document.documentElement;
  const dark =
    opts.mode === "dark" ||
    (opts.mode !== "light" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  root.classList.toggle("dark", dark);
  const pack = safeThemePack(opts.pack);
  const surface = safeThemeSurface(opts.surface);
  const style = safeThemeStyle(opts.style);
  root.setAttribute("data-pack", pack);
  root.setAttribute("data-surface", surface);
  root.setAttribute("data-style", style);

  // 写缓存供下次冷启动的入口脚本同步应用（防闪白）。各窗口各有自己的 localStorage。
  try {
    localStorage.setItem(THEME_CACHE_KEYS.mode, opts.mode);
    localStorage.setItem(THEME_CACHE_KEYS.pack, pack);
    localStorage.setItem(THEME_CACHE_KEYS.surface, surface);
    localStorage.setItem(THEME_CACHE_KEYS.style, style);
  } catch {
    // localStorage 不可用（隐私模式等）时静默降级：仅本次不防闪白，功能不受影响。
  }
}
