/**
 * 主题系统端到端测试。
 *
 * 跑的是真链路，不是重新实现一遍逻辑：
 *   1. 直接读取三个 HTML 入口里内联的防闪白脚本，用 happy-dom 提供真实 document /
 *      localStorage / matchMedia，执行脚本后断言 <html> 上的 .dark + 三轴 data-*。
 *   2. 运行时 applyThemeAttrs 应用四轴并写 localStorage 缓存 → 新窗口冷启动读回，
 *      验证「上次运行写缓存 → 这次冷启动还原」的闭环。
 *   3. themeChanged 广播的 payload 应用到三个独立窗口后属性一致（三窗口同步契约）。
 *   4. 坏数据（手改 localStorage / 旧版本残留）一律回落默认，不把界面卡成不可读。
 *   5. CSS 层：theme.css 覆盖 6×4×3 全部取值、9 个 brand 槽位，构建产物保留选择器。
 *   6. 可读性：所有彩色包在明暗两档的按钮文字对比度 ≥ 4.5:1（WCAG AA）。
 */
import { describe, test, expect } from "bun:test";
import { Window } from "happy-dom";
import { resolve } from "node:path";
import {
  THEME_PACKS,
  THEME_SURFACES,
  THEME_STYLES,
  THEME_MODES,
  THEME_DEFAULTS,
  THEME_CACHE_KEYS,
  THEME_SETTING_KEYS,
  THEME_PACK_SPECS,
  THEME_PRESETS,
  THEME_PRESET_IDS,
  resolveThemePreset,
  themePresetIdFromSettings,
  safeThemePack,
  safeThemeSurface,
  safeThemeStyle,
  safeThemeMode,
  applyThemeAttrs,
  type ThemeMode,
  type ThemePackId,
  type ThemeSurfaceId,
  type ThemeStyleId,
} from "./theme";

const ROOT = resolve(import.meta.dir, "..");
const MAINVIEW = resolve(ROOT, "mainview");
type Win = InstanceType<typeof Window>;

/** 造一个带可控 matchMedia 的 window（happy-dom 的 matchMedia 不可写，需覆盖）。 */
function makeWindow(prefersDark = false): Win {
  const win = new Window({ url: "http://localhost/" });
  (win as unknown as { matchMedia: unknown }).matchMedia = (query: string) => ({
    matches: query.includes("prefers-color-scheme: dark") ? prefersDark : false,
    media: query,
    onchange: null,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent: () => false,
  });
  return win;
}

/** 从入口 HTML 抽出第一段内联 <script>（即防闪白 IIFE，不带 type/src 属性）。 */
function inlineScript(html: string): string {
  const m = html.match(/<script>([\s\S]*?)<\/script>/);
  if (!m?.[1]) throw new Error("入口 HTML 未找到内联防闪白脚本");
  return m[1];
}

/** 以显式注入依赖的方式执行内联脚本（不依赖 happy-dom 的 eval 上下文）。 */
function runInline(win: Win, script: string): void {
  const fn = new Function("document", "localStorage", "matchMedia", script);
  fn(win.document, win.localStorage, (win as unknown as { matchMedia: unknown }).matchMedia);
}

function attrs(win: Win) {
  const root = win.document.documentElement;
  return {
    dark: root.classList.contains("dark"),
    pack: root.getAttribute("data-pack"),
    surface: root.getAttribute("data-surface"),
    style: root.getAttribute("data-style"),
  };
}

/** 临时把 window 的全局挂到 globalThis，供直接引用全局的 applyThemeAttrs 使用，用完恢复。 */
function withGlobals<T>(win: Win, fn: () => T): T {
  const g = globalThis as unknown as Record<string, unknown>;
  const keys = ["document", "window", "localStorage"] as const;
  const prev: Record<string, unknown> = {};
  for (const k of keys) prev[k] = g[k];
  g.document = win.document;
  g.window = win;
  g.localStorage = win.localStorage;
  try {
    return fn();
  } finally {
    for (const k of keys) {
      if (prev[k] === undefined) delete g[k];
      else g[k] = prev[k];
    }
  }
}

const ENTRY_FILES = ["index.html", "island.html", "pet.html"] as const;
const ALL_ATTRS = { pack: "violet", surface: "ink", style: "compact" } as const;

describe("主题系统 · 端到端", () => {
  test("冷启动：三入口内联脚本从 localStorage 缓存还原四轴", async () => {
    for (const file of ENTRY_FILES) {
      const html = await Bun.file(resolve(MAINVIEW, file)).text();
      const script = inlineScript(html);
      const win = makeWindow(true);
      win.localStorage.setItem(THEME_CACHE_KEYS.mode, "dark");
      win.localStorage.setItem(THEME_CACHE_KEYS.pack, ALL_ATTRS.pack);
      win.localStorage.setItem(THEME_CACHE_KEYS.surface, ALL_ATTRS.surface);
      win.localStorage.setItem(THEME_CACHE_KEYS.style, ALL_ATTRS.style);
      runInline(win, script);

      const a = attrs(win);
      // 三入口都必须挂三轴；只有主窗口铺背景，所以也只有主窗口判断明暗。
      expect(a.pack).toBe(ALL_ATTRS.pack);
      expect(a.surface).toBe(ALL_ATTRS.surface);
      expect(a.style).toBe(ALL_ATTRS.style);
      expect(a.dark).toBe(file === "index.html");
    }
  });

  test("冷启动：坏 localStorage 数据回落默认，不把界面卡成不可读", async () => {
    for (const file of ENTRY_FILES) {
      const html = await Bun.file(resolve(MAINVIEW, file)).text();
      const script = inlineScript(html);
      const win = makeWindow(false);
      win.localStorage.setItem(THEME_CACHE_KEYS.mode, "hacked-mode");
      win.localStorage.setItem(THEME_CACHE_KEYS.pack, "<script>alert(1)</script>");
      win.localStorage.setItem(THEME_CACHE_KEYS.surface, "evil");
      win.localStorage.setItem(THEME_CACHE_KEYS.style, "???");
      runInline(win, script);

      const a = attrs(win);
      expect(a.pack).toBe(THEME_DEFAULTS.pack);
      expect(a.surface).toBe(THEME_DEFAULTS.surface);
      expect(a.style).toBe(THEME_DEFAULTS.style);
      if (file === "index.html") expect(a.dark).toBe(false);
    }
  });

  test("运行期 → 冷启动闭环：applyThemeAttrs 写缓存后，新窗口脚本读回一致", async () => {
    const html = await Bun.file(resolve(MAINVIEW, "index.html")).text();
    const script = inlineScript(html);
    const cases: Array<{ mode: ThemeMode; prefersDark: boolean; dark: boolean }> = [
      { mode: "light", prefersDark: true, dark: false },
      { mode: "dark", prefersDark: false, dark: true },
      { mode: "system", prefersDark: true, dark: true },
      { mode: "system", prefersDark: false, dark: false },
    ];
    for (const c of cases) {
      const win = makeWindow(c.prefersDark);
      const input = {
        mode: c.mode,
        pack: "rose" as ThemePackId,
        surface: "linen" as ThemeSurfaceId,
        style: "soft" as ThemeStyleId,
      };
      withGlobals(win, () => applyThemeAttrs(input));
      const applied = attrs(win);
      expect(applied.dark).toBe(c.dark);
      expect(applied.pack).toBe("rose");

      // 缓存闭环：新窗口只拿缓存，不拿内存状态，重放脚本后应与应用时完全一致。
      const cold = makeWindow(c.prefersDark);
      for (const key of Object.values(THEME_CACHE_KEYS)) {
        const val = win.localStorage.getItem(key);
        expect(val).not.toBeNull();
        cold.localStorage.setItem(key, val!);
      }
      runInline(cold, script);
      expect(attrs(cold)).toEqual(applied);
    }
  });

  test("三窗口同步：themeChanged payload 应用到主窗/岛/宠物后属性完全一致", async () => {
    const payload = {
      mode: "dark" as ThemeMode,
      pack: "teal" as ThemePackId,
      surface: "slate" as ThemeSurfaceId,
      style: "compact" as ThemeStyleId,
    };
    const main = makeWindow(false);
    withGlobals(main, () => applyThemeAttrs(payload));

    // 岛/宠物各自有独立 window + localStorage，收到广播后调用同一个 applyThemeAttrs。
    const island = makeWindow(false);
    const pet = makeWindow(false);
    withGlobals(island, () => applyThemeAttrs(payload));
    withGlobals(pet, () => applyThemeAttrs(payload));

    expect(attrs(island)).toEqual(attrs(main));
    expect(attrs(pet)).toEqual(attrs(main));
    // 岛/宠物各自写自己的缓存（各 webview 独立 localStorage）。
    expect(island.localStorage.getItem(THEME_CACHE_KEYS.pack)).toBe("teal");
    expect(pet.localStorage.getItem(THEME_CACHE_KEYS.pack)).toBe("teal");

    // 广播链路的存在性：主进程必须在命中主题键时发 themeChanged，且提供 getTheme 冷启动拉取。
    const rpc = await Bun.file(resolve(ROOT, "bun/rpc/index.ts")).text();
    expect(rpc).toContain("themeChanged(");
    expect(rpc).toContain("getTheme:");
    expect(rpc).toContain(THEME_SETTING_KEYS.pack);
  });

  test("数据层：三轴全枚举合法值原样通过，任意坏值回落默认", () => {
    for (const p of THEME_PACKS) expect(safeThemePack(p)).toBe(p);
    for (const s of THEME_SURFACES) expect(safeThemeSurface(s)).toBe(s);
    for (const s of THEME_STYLES) expect(safeThemeStyle(s)).toBe(s);
    for (const m of THEME_MODES) expect(safeThemeMode(m)).toBe(m);

    for (const bad of ["", "azure ", "AZURE", "<script>", 42, null, undefined, {}, []])
      expect(safeThemePack(bad)).toBe(THEME_DEFAULTS.pack);
    expect(safeThemeSurface("ink2")).toBe(THEME_DEFAULTS.surface);
    expect(safeThemeStyle("round")).toBe(THEME_DEFAULTS.style);
    expect(safeThemeMode("auto")).toBe("system");
  });

  test("样式层：theme.css 覆盖 6×4×3 全部取值与 9 槽位，构建产物保留选择器", async () => {
    const css = await Bun.file(resolve(MAINVIEW, "styles/theme.css")).text();
    // 6 个配色包都有显式锚点规则。
    for (const p of THEME_PACKS) expect(css).toContain(`data-pack="${p}"`);
    // 底色/风格轴的 default/standard 刻意"不覆盖任何变量"（沿用 Appica/tokens.css 原值）实现零回归，
    // 因此没有显式选择器；其余档位必须有规则。这条断言同时锁住这个零回归设计意图。
    expect(css).not.toContain('data-surface="default"');
    for (const s of THEME_SURFACES.filter((v) => v !== "default"))
      expect(css).toContain(`data-surface="${s}"`);
    expect(css).not.toContain('data-style="standard"');
    for (const s of THEME_STYLES.filter((v) => v !== "standard"))
      expect(css).toContain(`data-style="${s}"`);
    for (const slot of [
      "solid",
      "text",
      "soft",
      "muted",
      "active",
      "border",
      "skeleton",
      "tint",
      "on-color",
    ])
      expect(css).toContain(`--brand-${slot}`);
    expect(css).toContain("oklch(from");

    // 构建产物（存在才验）：vite 压缩后属性选择器去掉了引号，但三轴与相对颜色语法必须仍在。
    const distDir = resolve(ROOT, "dist/assets");
    const entries = (await Bun.file(distDir)
      .exists()
      .catch(() => false))
      ? (await Array.fromAsync(new Bun.Glob("*.css").scan(distDir))).filter((f: string) =>
          f.endsWith(".css"),
        )
      : [];
    if (entries.length > 0) {
      const built = await Bun.file(resolve(distDir, entries[0]!)).text();
      expect(built).toContain("data-pack=");
      expect(built).toContain("data-surface=");
      expect(built).toContain("data-style=");
      expect(built).toContain("oklch(from");
    }
  });

  // oklch -> linear sRGB -> 相对亮度（对比度与色差共用同一坐标系）。
  const lum = (L: number, C: number, hDeg: number) => {
    const h = (hDeg * Math.PI) / 180;
    const a = C * Math.cos(h);
    const b = C * Math.sin(h);
    const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
    const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
    const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
    const lin = [
      4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
      -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
      -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
    ].map((v) => Math.max(0, Math.min(1, v)));
    return 0.2126 * lin[0]! + 0.7152 * lin[1]! + 0.0722 * lin[2]!;
  };
  test("配色区分度：六档派生色的色相彼此拉开，不会看起来都一样", () => {
    // 参数直接取自数据层唯一色源——若有人改 THEME_PACK_SPECS 的 hueShift，本用例自动跟着验。
    // 判据用 OKLCH 色相角本身：CSS 的 oklch(from anchor L C calc(h + shift)) 就是在这一坐标系旋转，
    // 不能转成 sRGB 色相比（暖色区会被色域映射压缩，60° 的 OKLCH 差只剩约 19° sRGB 差）。
    const colorful = THEME_PACKS.filter((id) => !["azure", "graphite"].includes(id));
    const hues = colorful.map(
      (id) => (((259.815 + THEME_PACK_SPECS[id].hueShift) % 360) + 360) % 360,
    );
    for (let i = 0; i < hues.length; i++) {
      for (let j = i + 1; j < hues.length; j++) {
        const d = Math.abs(hues[i]! - hues[j]!);
        expect(Math.min(d, 360 - d), `${colorful[i]} 与 ${colorful[j]} 色相间隔`).toBeGreaterThan(
          40,
        );
      }
    }
    // graphite 与 azure 同为中性色：chromaScale 必须极低，避免它其实是个"灰蓝色"。
    expect(THEME_PACK_SPECS.graphite.chromaScale).toBeLessThan(0.1);
  });

  test("跨层一致性：CSS 的 --brand-h / --swatch-h 必须与数据层 hueShift 相等", async () => {
    // 这是防漂移门禁：曾出现 theme.ts 改了参数、theme.css 忘改，导致色块预览与实际换色不一致。
    const css = await Bun.file(resolve(MAINVIEW, "styles/theme.css")).text();
    for (const id of THEME_PACKS) {
      const shift = THEME_PACK_SPECS[id].hueShift;
      // 限定在声明块内（[^{}] 不跨 }），否则 azure 块无 --brand-h 时会误匹配到下一个包。
      // 色相偏移必须是【无单位数值】：oklch(from ...) 的 h 关键字是 number，
      // calc(h + 40deg) 会因 number+angle 类型错误让整条颜色失效（曾致色块全透明）。
      const brand = css.match(
        new RegExp(`\\[data-pack="${id}"\\]\\s*\\{[^{}]*?--brand-h:\\s*(-?\\d+(?:\\.\\d+)?)\\s*;`),
      );
      const swatch = css.match(
        new RegExp(
          `\\[data-swatch="${id}"\\]\\s*\\{[^{}]*?--swatch-h:\\s*(-?\\d+(?:\\.\\d+)?)\\s*;`,
        ),
      );
      // azure 特殊：锚点用前景色本身，不做色相旋转，块内不写 --brand-h（继承 html{} 默认 0）。
      // graphite 等其他包即便 hueShift=0 也显式写出，以便将来调值时一眼可见。
      if (id === "azure") {
        expect(brand, "azure 不应覆盖 --brand-h（应为默认 0）").toBeNull();
      } else {
        expect(brand, `${id} 的 --brand-h 必须存在`).not.toBeNull();
        expect(Number(brand![1]), `${id} brand 色相与数据层一致`).toBe(shift);
      }
      expect(swatch, `${id} 的 --swatch-h 必须存在`).not.toBeNull();
      expect(Number(swatch![1]), `${id} 色块预览色相与数据层一致`).toBe(shift);
    }
  });

  test("派生语法门禁：所有 calc(h + var(--xxx-h)) 的偏移变量都不得带 deg 单位", async () => {
    // 防复发：相对颜色里 h 是 number，写 40deg 会让整条 oklch() 计算无效、颜色透明。
    // 这条门禁覆盖主窗 / 岛 / 宠物三份独立 CSS 入口。
    const files = ["styles/theme.css", "island/island.css", "pet/pet.css"];
    for (const rel of files) {
      const css = await Bun.file(resolve(MAINVIEW, rel)).text();
      const bad = css.match(/--(?:brand|swatch|accent)-h:\s*-?\d+(?:\.\d+)?deg/g);
      expect(bad, `${rel} 中色相偏移不得带 deg（会导致 oklch 失效）`).toBeNull();
      // 反向确认：确实使用了相对颜色派生（防止有人整段删掉导致本门禁假阳性通过）。
      if (css.includes("calc(h + var(")) {
        expect(css).toMatch(/--(?:brand|swatch|accent)-h:\s*-?\d+(?:\.\d+)?\s*;/);
      }
    }
    // 岛/宠物的色相偏移必须与数据层同步（曾残留旧参数 65/155/-140/-215）。
    for (const rel of ["island/island.css", "pet/pet.css"]) {
      const css = await Bun.file(resolve(MAINVIEW, rel)).text();
      for (const id of THEME_PACKS) {
        // azure 无独立 data-pack 块，取 :root 默认 --accent-h；其余包取各自块。
        const re =
          id === "azure"
            ? /:root\s*\{[^}]*?--accent-h:\s*(-?\d+(?:\.\d+)?)\s*;/
            : new RegExp(
                `\\[data-pack="${id}"\\]\\s*\\{[^}]*?--accent-h:\\s*(-?\\d+(?:\\.\\d+)?)\\s*;`,
              );
        const m = css.match(re);
        expect(m, `${rel} 的 ${id} 缺 --accent-h`).not.toBeNull();
        expect(Number(m![1]), `${rel} 的 ${id} 色相与数据层一致`).toBe(
          THEME_PACK_SPECS[id].hueShift,
        );
      }
    }
  });

  test("可读性：所有彩色包明暗两档的按钮文字对比度 ≥ 4.5:1", () => {
    const ratio = (a: number, b: number) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    const white = lum(1, 0, 0);
    const ink = lum(0.21, 0.034, 264.665);
    for (const id of THEME_PACKS) {
      if (id === "azure") continue; // azure 锚点 = 前景色本身，对比度天然最高，无需派生校验。
      const { hueShift: hs, chromaScale: cs } = THEME_PACK_SPECS[id];
      const light = ratio(lum(0.42, 0.214 * cs, 259.815 + hs), white);
      const dark = ratio(lum(0.72, 0.214 * cs, 259.815 + hs), ink);
      expect(light, `${id} 浅色档白字对比度`).toBeGreaterThanOrEqual(4.5);
      expect(dark, `${id} 深色档深墨字对比度`).toBeGreaterThanOrEqual(4.5);
    }
  });

  test("主题预设：8 个预设覆盖三基础档 + 五彩色包，id/pack 对应且展开→反查闭环", () => {
    expect(THEME_PRESETS.length).toBe(THEME_PRESET_IDS.length);
    expect(THEME_PRESETS.length).toBe(8);
    const ids = new Set(THEME_PRESETS.map((p) => p.id));
    expect(ids.size, "预设 id 不得重复").toBe(THEME_PRESET_IDS.length);
    for (const p of THEME_PRESETS) {
      // resolve 必须是白名单安全的
      expect(resolveThemePreset(p.id).id).toBe(p.id);
      // 展开四轴后反查必须得回同一个 id（下拉回显契约）
      expect(themePresetIdFromSettings(p), `${p.id} 展开→反查闭环`).toBe(p.id);
    }
    // 彩色预设 id 与 pack 一一对应，mode 跟随系统明暗
    for (const id of ["violet", "teal", "rose", "amber", "graphite"] as const) {
      const p = resolveThemePreset(id);
      expect(p.pack).toBe(id);
      expect(p.mode).toBe("system");
    }
    // 基础三档用 azure + 显式明暗
    expect(resolveThemePreset("light").mode).toBe("light");
    expect(resolveThemePreset("dark").mode).toBe("dark");
    expect(resolveThemePreset("system").mode).toBe("system");
    // 坏数据回落 system，绝不空白
    expect(resolveThemePreset("bogus").id).toBe("system");
    expect(themePresetIdFromSettings({ pack: "bogus", mode: "bogus" })).toBe("system");
  });

  test("主色接入门禁：配色包必须重绑 Appica --primary，且锚点快照不得循环引用", async () => {
    // 用户诉求"选主题整体变色"的技术关键：--brand-* 必须接回 --primary*，
    // 否则主按钮/选中态/链接仍用 Appica 中性色，界面几乎不变。
    const css = await Bun.file(resolve(MAINVIEW, "styles/theme.css")).text();
    expect(css).toContain("--primary: var(--brand-solid)");
    expect(css).toContain("--primary-foreground: var(--brand-on-color)");
    expect(css).toMatch(/html\[data-pack\]:not\(\[data-pack="azure"\]\)/);
    // 循环依赖防护：brand-anchor-base 必须是字面 oklch，不能是 var(--secondary-emphasis)，
    // 后者会被重绑为 brand-solid 而形成环 → 整条 oklch 失效变透明（已用真浏览器实证）。
    const base = css.match(/--brand-anchor-base:\s*([^;]+);/);
    expect(base, "必须定义 --brand-anchor-base").not.toBeNull();
    const baseValue = base?.[1]?.trim() ?? "";
    expect(baseValue, "锚点必须是字面 oklch 快照，不得引用会被重绑的变量").toMatch(/^oklch\(/);
    expect(baseValue).not.toContain("var(--secondary-emphasis)");
  });

  test("视觉皮肤：每套预设都有 --skin-image 壁纸配方，主内容区铺渐变而非只改字色", async () => {
    // 用户核心诉求："不是字变颜色"。皮肤差异必须来自主内容区整块背景渐变，
    // 由 data-pack 驱动；每张预览卡用 data-skin-preview 独立取色。
    const css = await Bun.file(resolve(MAINVIEW, "styles/theme.css")).text();
    expect(css, "必须定义皮肤渐变配方 --skin-image").toContain("--skin-image");
    // prettier 会把多行 oklch( 拆行，锚点断言用正则容忍空白。
    expect(css, "渐变必须从单一锚点派生，不得写死颜色").toMatch(
      /oklch\(\s*from\s+var\(--brand-anchor-base\)/,
    );
    // 主内容区（agent 画布 + sidebar-inset）必须真正铺上壁纸；azure 保持零回归。
    expect(css).toContain('html[data-pack]:not([data-pack="azure"]) .pi-main');
    expect(css).toContain("background-image: var(--skin-image)");
    expect(css).toContain("background-attachment: fixed");
    // 每套配色包（含 azure 的零回归中性配方）都要有 html + 预览卡双层选择器。
    for (const p of THEME_PACKS) {
      expect(css, `${p} 必须驱动真实画布 --skin-h`).toContain(`html[data-pack="${p}"]`);
      expect(css, `${p} 必须能独立预览 --skin-h`).toContain(`[data-skin-preview="${p}"]`);
    }
  });

  test("皮肤预览卡：设置页与头像浮层共用同一组件，8 个预设都可点选", async () => {
    const picker = await Bun.file(resolve(MAINVIEW, "components/theme-skin-picker.tsx")).text();
    expect(picker, "卡片必须遍历全部预设").toContain("THEME_PRESETS.map");
    expect(picker, "缩略图必须用 data-skin-preview 取色").toContain(
      "data-skin-preview={preset.pack}",
    );
    expect(picker, "必须是可访问的单选组").toContain('role="radiogroup"');
    expect(picker, "每张卡必须可点选").toContain("onSelect(preset.id)");

    const prefs = await Bun.file(resolve(MAINVIEW, "app/main-layout/prefs-tabs.tsx")).text();
    expect(prefs, "设置页必须用皮肤卡替换下拉").toContain("<ThemeSkinPicker");
    const pop = await Bun.file(resolve(MAINVIEW, "components/auth/account-popover.tsx")).text();
    expect(pop, "头像浮层必须用同一套紧凑皮肤卡").toContain("<ThemeSkinPicker");
    expect(pop, "头像浮层用紧凑模式").toContain("compact");
  });
});
