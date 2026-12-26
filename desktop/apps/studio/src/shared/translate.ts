/**
 * 翻译功能共享常量（主进程与 webview 共用）。
 *
 * 翻译走当前对话模型（本地推理服务器 / OpenAI 兼容 API），语言目录在此维护：
 * code 用于前后端传递，label 为英文名（写入翻译提示语），nativeLabel 为本地语言名（界面展示）。
 */

export type TranslationLanguage = {
  code: string;
  /** 英文名（用于翻译提示语）。 */
  label: string;
  /** 本地语言名（用于界面展示）。 */
  nativeLabel: string;
};

/** 源语言支持「自动检测」。 */
export const TRANSLATION_SOURCE_AUTO = "auto";

export const TRANSLATION_LANGUAGES: readonly TranslationLanguage[] = [
  { code: "zh-CN", label: "Simplified Chinese", nativeLabel: "简体中文" },
  { code: "zh-TW", label: "Traditional Chinese", nativeLabel: "繁體中文" },
  { code: "en", label: "English", nativeLabel: "English" },
  { code: "ja", label: "Japanese", nativeLabel: "日本語" },
  { code: "ko", label: "Korean", nativeLabel: "한국어" },
  { code: "fr", label: "French", nativeLabel: "Français" },
  { code: "de", label: "German", nativeLabel: "Deutsch" },
  { code: "es", label: "Spanish", nativeLabel: "Español" },
  { code: "pt", label: "Portuguese", nativeLabel: "Português" },
  { code: "it", label: "Italian", nativeLabel: "Italiano" },
  { code: "ru", label: "Russian", nativeLabel: "Русский" },
  { code: "ar", label: "Arabic", nativeLabel: "العربية" },
  { code: "hi", label: "Hindi", nativeLabel: "हिन्दी" },
  { code: "vi", label: "Vietnamese", nativeLabel: "Tiếng Việt" },
  { code: "th", label: "Thai", nativeLabel: "ไทย" },
  { code: "id", label: "Indonesian", nativeLabel: "Bahasa Indonesia" },
  { code: "nl", label: "Dutch", nativeLabel: "Nederlands" },
  { code: "tr", label: "Turkish", nativeLabel: "Türkçe" },
  { code: "pl", label: "Polish", nativeLabel: "Polski" },
  { code: "uk", label: "Ukrainian", nativeLabel: "Українська" },
  { code: "cs", label: "Czech", nativeLabel: "Čeština" },
  { code: "el", label: "Greek", nativeLabel: "Ελληνικά" },
];

export function translationLangLabel(code: string): string {
  const lang = TRANSLATION_LANGUAGES.find((l) => l.code === code);
  return lang ? `${lang.label} (${lang.nativeLabel})` : code;
}

/** 语言代码缩写（用于历史记录列表的语言对徽标）：zh-CN → ZH、auto → AUTO。 */
export function translationLangShort(code: string): string {
  if (code === TRANSLATION_SOURCE_AUTO) return "AUTO";
  const base = code.split("-")[0] ?? code;
  return base.toUpperCase();
}
/**
 * 翻译页推荐模型：腾讯混元翻译专用 7B（WMT25 通用翻译评测开源权重赛道全场第一，
 * 英→中 88.2 / 英→俄 80.2，均超人类译文基线），中文↔英/俄等 33 种语言互译。
 *
 * 走 GGUF（llama.cpp）：ModelScope 官方仓 Tencent-Hunyuan/Hunyuan-MT-7B 只有
 * safetensors（vLLM 用，Windows 跑不了），GGUF 只有 HF 社区转换版 —— 下载源固定
 * huggingface（下载内核 hf-mirror.com 优先、huggingface.co 回退）。
 */
export const HUNYUAN_MT_PRESET = {
  repo: "mradermacher/Hunyuan-MT-7B-GGUF",
  fileName: "Hunyuan-MT-7B.Q4_K_M.gguf",
  /** HF 文件列表接口返回的精确字节数（4,624,950,272）：用于排队与体积展示。 */
  sizeBytes: 4_624_950_272,
} as const;
