// ── URLs ──────────────────────────────────────────────────────────────────

export const GITHUB_URL = "https://github.com/agentscope-ai/衍智体" as const;

// ── Navigation ────────────────────────────────────────────────────────────

export const DEFAULT_OPEN_KEYS = [
  "chat-group",
  "control-group",
  "agent-group",
  "settings-group",
];

// KEY_TO_PATH / KEY_TO_LABEL 统一从 nav-config（单一事实来源）派生，
// 新增页面只改 nav-config.ts，避免多份映射漂移。
import { NAV_CONFIG, NAV_KEY_TO_LABEL } from "./nav-config";

export const KEY_TO_PATH: Record<string, string> = Object.fromEntries(
  NAV_CONFIG.map((i) => [i.key, `/${i.key}`]),
);

export const KEY_TO_LABEL: Record<string, string> = NAV_KEY_TO_LABEL;

// ── URL helpers ───────────────────────────────────────────────────────────

export const getWebsiteLang = (lang: string): string =>
  lang.startsWith("zh") ? "zh" : "en";

export const getDocsUrl = (lang: string): string =>
  `https://yanzhiti.agentscope.io/docs/intro?lang=${getWebsiteLang(lang)}`;

export const getFaqUrl = (lang: string): string =>
  `https://yanzhiti.agentscope.io/docs/faq?lang=${getWebsiteLang(lang)}`;

export const getReleaseNotesUrl = (lang: string): string =>
  `https://yanzhiti.agentscope.io/release-notes?lang=${getWebsiteLang(lang)}`;

export const getFeatureDemosUrl = (lang: string): string =>
  `https://yanzhiti.agentscope.io/docs/functiondemo?lang=${getWebsiteLang(
    lang,
  )}`;
