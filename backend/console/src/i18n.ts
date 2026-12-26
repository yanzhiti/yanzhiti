import i18n from "i18next";
import { initReactI18next } from "react-i18next";
// 只把默认语言（zh）的**首屏必需**文案静态打进首屏。
//
// 演进过程：
//   ① 原写法三语全量静态引入 —— locales 三件套 423KB，占首屏 index chunk 的 55.8%，
//      而一次会话只会用到其中一种语言。
//   ② 改为 zh 静态 + en/ru 按需 —— 首屏降到 ~1.12MB，但 zh.json 仍有 94KB(min)/50.7KB(gzip)，
//      是首屏 gzip 最大单项。
//   ③ 现在连 zh 也拆片：zh.core.json（17 个首屏命名空间，17.8KB gzip）静态打进首屏，
//      zh.rest.json（44 个页面命名空间，34.5KB gzip）随页面 chunk 按需装载。
//
// 切分由 scripts/split-locales.mjs 生成，CORE_NS 清单由
// src/__i18n_budget__/i18n_core_ns.test.ts 守门。
import zhCore from "./locales/zh.core.json";

export const SUPPORTED_LNGS = ["en", "ru", "zh"];
const DEFAULT_LNG = "zh";

type LocaleModule = { default: Record<string, unknown> };

/** 首屏必需分片：zh 静态在包里，en/ru 切换时补载。 */
const coreLoaders: Record<string, () => Promise<LocaleModule>> = {
  // zh 已静态打包，同步兑现 —— 首屏零额外请求、零闪烁
  zh: () => Promise.resolve({ default: zhCore }),
  en: () => import("./locales/en.core.json"),
  ru: () => import("./locales/ru.core.json"),
};

/** 其余文案：任何语言都不进首屏，随页面 chunk 或空闲时补载。 */
const restLoaders: Record<string, () => Promise<LocaleModule>> = {
  zh: () => import("./locales/zh.rest.json"),
  en: () => import("./locales/en.rest.json"),
  ru: () => import("./locales/ru.rest.json"),
};

/** 归一化语言标签："ru-RU" → "ru"；不支持的一律回落到默认语言。 */
function normalize(lng?: string | null): string {
  const base = (lng || "").split("-")[0];
  return SUPPORTED_LNGS.includes(base) ? base : DEFAULT_LNG;
}

// 同步初始化（仅默认语言的首屏分片）。
// 这是刻意的：任何 import 本模块的地方都必须立刻拿到可用实例 ——
// ChunkErrorBoundary / RouteErrorBoundary 在渲染期直接调用 i18n.t()，
// 测试也依赖此行为。非默认语言由 bootstrapI18n 补载后再切换。
i18n.use(initReactI18next).init({
  resources: { zh: { translation: zhCore } },
  lng: DEFAULT_LNG,
  fallbackLng: DEFAULT_LNG,
  supportedLngs: SUPPORTED_LNGS,
  nonExplicitSupportedLngs: true,
  interpolation: {
    escapeValue: false,
  },
});

let booted: Promise<void> | null = null;

/**
 * 把语言对齐到用户偏好（幂等）。首屏渲染前 await 它，非默认语言用户就不会先闪一下中文；
 * 默认语言（zh）直接兑现，零额外请求。
 * 关键取舍：zh 永远作为兜底装载（它静态在包里，零成本），
 * 这样任何语言下缺键都能回落到中文，而不是显示原始 key。
 *
 * 只装载 core 分片；rest 由 ensureFullTranslations 在空闲时补齐，不阻塞首屏。
 */
export function bootstrapI18n(): Promise<void> {
  if (booted) return booted;
  const initialLng = normalize(localStorage.getItem("language"));
  booted = ensureLocale(initialLng)
    .then(() => {
      if (initialLng !== i18n.language) return i18n.changeLanguage(initialLng);
    })
    .then(() => {
      // 首屏已经画出来了，剩下 44 个页面命名空间趁空闲补上，
      // 这样用户点进任何页面都不会看到原始 key。
      scheduleIdle(() => {
        void ensureFullTranslations(initialLng);
      });
    })
    // 文案拉取失败也要能起来：ChunkErrorBoundary 会兜住后续问题，不能白屏
    .catch(() => undefined);
  return booted;
}

/** 空闲时执行；环境不支持 requestIdleCallback 时退化为下一个宏任务。 */
function scheduleIdle(fn: () => void): void {
  const ric = (globalThis as any).requestIdleCallback as
    | ((cb: () => void, opts?: { timeout: number }) => number)
    | undefined;
  if (typeof ric === "function") ric(fn, { timeout: 2000 });
  else setTimeout(fn, 0);
}

const inflight = new Map<string, Promise<void>>();

/** 确保某语言的**首屏分片**已装载；未装载则动态拉取。可重复调用、并发安全。 */
export function ensureLocale(lng: string): Promise<void> {
  const base = normalize(lng);
  // zh 恒在包里，无需装载
  if (base === DEFAULT_LNG) return Promise.resolve();
  if (i18n.hasResourceBundle(base, "translation")) return Promise.resolve();
  let p = inflight.get(base);
  if (!p) {
    p = coreLoaders[base]()
      .then((mod) => {
        i18n.addResourceBundle(base, "translation", mod.default, true, true);
      })
      .catch(() => undefined)
      .finally(() => {
        inflight.delete(base);
      });
    inflight.set(base, p);
  }
  return p;
}

const restInflight = new Map<string, Promise<void>>();
const fullLoaded = new Set<string>();

/**
 * 确保某语言的**完整**文案已装载（core + rest），并发安全、可重复调用。
 *
 * 两个调用方：
 *   ① lazyWithRetry —— 每个懒加载路由在渲染前 await 它，因此任何页面都拿得到完整文案，
 *      绝不会出现「页面打开了但显示原始 key」。
 *   ② bootstrapI18n —— 空闲补载，让首次导航几乎不用等。
 *
 * 失败时也不会卡住页面：catch 后照样放行，最坏情况是部分文案回落中文。
 */
export function ensureFullTranslations(lng?: string): Promise<void> {
  const base = normalize(lng ?? i18n.language);
  if (fullLoaded.has(base)) return Promise.resolve();
  let p = restInflight.get(base);
  if (!p) {
    p = ensureLocale(base)
      .then(() => restLoaders[base]())
      .then((mod) => {
        i18n.addResourceBundle(base, "translation", mod.default, true, true);
      })
      .catch(() => undefined)
      .then(() => {
        fullLoaded.add(base);
      })
      .finally(() => {
        restInflight.delete(base);
      });
    restInflight.set(base, p);
  }
  return p;
}

export default i18n;
