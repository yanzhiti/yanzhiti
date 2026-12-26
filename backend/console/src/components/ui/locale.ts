/**
 * 衍智体 locale 国际化（自研，替代 antd/locale）
 *
 * 提供轻量多语言包占位。业务 App.tsx 使用 zhCN/enUS/ruRU 注入 ConfigProvider。
 * 这里用最简结构满足类型契约，真实文案由各页面 i18n 负责。
 */

export interface Locale {
  locale: string;
  [key: string]: unknown;
}

export const zhCN: Locale = { locale: "zh_CN" };
export const enUS: Locale = { locale: "en_US" };
export const ruRU: Locale = { locale: "ru_RU" };
