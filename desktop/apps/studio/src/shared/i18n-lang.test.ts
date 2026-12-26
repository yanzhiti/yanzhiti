import { afterEach, describe, expect, test } from "bun:test";

import {
  DEFAULT_LANG,
  UI_LANG_SETTINGS,
  detectSystemLang,
  resolveUILang,
  uiLangSettingLabel,
} from "./i18n";

/**
 * 「界面语言默认跟随系统」的行为钉住（shared/i18n.ts）：
 *   - detectSystemLang：中文环境 → zh，其余 → en；拿不到 navigator.language
 *     （CLI / 主进程，含 Bun 那种「有 navigator 无 language」）→ DEFAULT_LANG；
 *   - resolveUILang：显式 zh / en 优先，system / 空 / 历史脏值 → 跟随系统；
 *   - 选项展示名：zh / en 用语言自称（切到任何界面语言都认得），system 随当前界面语言。
 *
 * 这三个函数是「新装用户看到中文」的唯一入口，改坏了不会报错、只会静默变全英文，
 * 所以每个分支都显式断言。navigator.language 必须 stub：happy-dom 的 getter 恒返回
 * "en-US"，不遮掉就永远测不到中文分支。
 */
const savedNavigator = globalThis.navigator;

/**
 * 把整个 globalThis.navigator 换掉（不能 delete：预装载的 happy-dom 把 getter 留在了
 * 原型链上，删掉自有属性后会打到那个抛错的 getter）。null = 值为 undefined，
 * `typeof navigator` 即 "undefined"，覆盖 CLI / 主进程没有 navigator 的分支。
 */
function setSystemLang(lang: string | null) {
  Object.defineProperty(globalThis, "navigator", {
    value: lang === null ? undefined : { language: lang },
    configurable: true,
    writable: true,
  });
}

afterEach(() => {
  // 还原给同进程里的其他测试文件：放回原 navigator 对象。
  Object.defineProperty(globalThis, "navigator", {
    value: savedNavigator,
    configurable: true,
    writable: true,
  });
});

describe("detectSystemLang", () => {
  test("中文环境（含各地区变体）→ zh", () => {
    for (const lang of ["zh", "zh-CN", "zh-TW", "zh-HK", "ZH-cn"]) {
      setSystemLang(lang);
      expect(detectSystemLang()).toBe("zh");
    }
  });

  test("非中文环境 → en", () => {
    for (const lang of ["en", "en-US", "ja-JP", "fr-FR", ""]) {
      setSystemLang(lang);
      expect(detectSystemLang()).toBe("en");
    }
  });

  test("没有 navigator（CLI / 主进程）→ DEFAULT_LANG", () => {
    setSystemLang(null);
    expect(detectSystemLang()).toBe(DEFAULT_LANG);
  });

  test("有 navigator 但没有 language（Bun 主进程）→ DEFAULT_LANG", () => {
    Object.defineProperty(globalThis, "navigator", {
      value: {},
      configurable: true,
      writable: true,
    });
    expect(detectSystemLang()).toBe(DEFAULT_LANG);
  });
});

describe("resolveUILang", () => {
  test("显式选择优先，不再跟随系统", () => {
    setSystemLang("en-US");
    expect(resolveUILang("zh")).toBe("zh");
    setSystemLang("zh-CN");
    expect(resolveUILang("en")).toBe("en");
  });

  test("system / 空 / 历史脏值 → 跟随系统", () => {
    setSystemLang("zh-CN");
    expect(resolveUILang("system")).toBe("zh");
    expect(resolveUILang(undefined)).toBe("zh");
    expect(resolveUILang(null)).toBe("zh");
    expect(resolveUILang("")).toBe("zh");
    expect(resolveUILang("fr")).toBe("zh"); // 老库里可能存在的脏值
    setSystemLang("en-US");
    expect(resolveUILang("system")).toBe("en");
    expect(resolveUILang(undefined)).toBe("en");
  });
});

describe("语言选项", () => {
  test("依次是 跟随系统 / 中文 / English", () => {
    expect(UI_LANG_SETTINGS.map((o) => o.value)).toEqual(["system", "zh", "en"]);
  });

  test("zh / en 用语言自称；system 的展示名随当前界面语言", () => {
    expect(uiLangSettingLabel("zh", "en")).toBe("中文");
    expect(uiLangSettingLabel("en", "zh")).toBe("English");
    expect(uiLangSettingLabel("system", "zh")).toBe("跟随系统");
    expect(uiLangSettingLabel("system", "en")).toBe("Follow system");
  });
});
